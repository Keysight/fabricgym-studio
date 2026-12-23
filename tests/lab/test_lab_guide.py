"""The Lab Setup Guide on the lab page: the map of what each pipeline needs and its step list,
drawn from core's ``lab status``.

Core's output is canned (tests/fixtures/lab/guide, real core output) and answered by the fake
``fabricgym``; the lab's own files are only what the page's chart needs."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from fabricgym_studio.lab.description import Description, load_description
from fabricgym_studio.lab.guide import guide_view
from fabricgym_studio.lab.labs import Lab, add_lab, list_labs
from fabricgym_studio.lab_routes import lab_runner
from fabricgym_studio.security import CHANGE_LAB, EDIT_FILES, MANAGE_LABS, Access
from tests.a11y import Node, ancestors, parse
from tests.lab.conftest import FIXTURES, install_description, make_lab

FAKE = (sys.executable, str(FIXTURES / "fake_fabricgym.py"))
GUIDE = FIXTURES / "guide"


def status_of(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((GUIDE / f"{name}.json").read_text())
    return data


def two_pipelines() -> dict[str, Any]:
    """The smoke-passed containerlab pipeline and the l2 one moved on to Details."""
    status = status_of("status-smoke-passed")
    l2 = status_of("status-l2-missing-credentials")
    pipeline = copy.deepcopy(l2["pipelines"][0])
    for step in pipeline["steps"]:
        if step["id"] == "first-test":
            step.update(state="done", reason=None)
        elif step["id"] == "details":
            step.update(state="next", blocked_by=None)
    status["pipelines"].append(pipeline)
    status["edges"] += l2["edges"]
    return status


@pytest.fixture
def desc(workspace) -> Description:
    return load_description(workspace)


def new_lab(workspace: Path, desc: Description, files: dict[str, str], name: str = "demo"):
    root = workspace.parent / "labs" / name
    add_lab(workspace, desc, str(root))
    make_lab(root.parent, desc, name, files)
    labs, _ = list_labs(workspace, desc)
    return next(lab for lab in labs if lab.name == name)


L2_FILES = {"fabric-spec:fabric=l2": "fabric: l2\n", "site:site=l2": "name: l2\n"}
CLAB_FILES = {
    "fabric-spec:fabric=clab1": "fabric: clab1\n",
    "site:site=clab1": "name: clab1\n",
    "bound-topology:fabric=clab1,site=clab1": (
        "name: clab1\ntemplate: t\nparams: {}\nplatform: p\nnodes: []\nlinks: []\n"
    ),
}


@pytest.fixture
def answer(monkeypatch):
    """Make the fake ``fabricgym`` print ``status`` (a dict, or text as is)."""

    def set_to(
        status: dict[str, Any] | str, exit_code: int = 0, choices: str | None = None
    ) -> None:
        """``choices`` is a fixture file name of ``lab choices`` (or raw text, not JSON, for a
        failing one); the status is then answered for ``status`` and this for ``choices``."""
        monkeypatch.setenv("FAKE_MODE", "json")
        text = status if isinstance(status, str) else json.dumps(status)
        if choices is not None:
            body = (GUIDE / choices).read_text() if choices.endswith(".json") else choices
            monkeypatch.setenv("FAKE_STDOUT_BY", json.dumps({"status": text, "choices": body}))
        monkeypatch.setenv("FAKE_STDOUT", text)
        monkeypatch.setenv("FAKE_EXIT", str(exit_code))

    return set_to


@pytest.fixture
def client(make_client, workspace):
    return make_client(lab_command=FAKE)


def guide(client, lab: Lab) -> Node:
    response = client.get(f"/partials/labs/{lab.id}/guide")
    assert response.status_code == 200, response.text
    return parse(response.text)


def step_lists(doc: Node) -> list[Node]:
    return [n for n in doc.iter() if n.tag == "ol" and "guide-steps" in n.attrs.get("class", "")]


def need_node(doc: Node, label: str) -> Node:
    found = [n for n in doc.iter() if n.attrs.get("data-need") == label]
    assert found, f"no need {label!r} drawn"
    return found[0]


def test_missing_need_is_dashed_with_create(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of("status-l2-missing-credentials"))
    doc = guide(client, lab)
    node = need_node(doc, "credentials/l2.yaml")
    assert node.attrs.get("data-state") == "missing"
    assert "need-missing" in node.attrs.get("class", "")  # the dashed edge (app.css)
    assert "`credentials` names credentials `l2`, which does not exist" in doc.text
    forms = [
        n for n in doc.iter() if n.tag == "form" and n.attrs.get("hx-post") == f"/labs/{lab.id}/run"
    ]
    values = [
        {i.attrs["name"]: i.attrs.get("value", "") for i in f.iter() if i.tag == "input"}
        for f in forms
    ]
    assert {"action": "scaffold", "kind": "credentials", "name": "l2"} in values
    create = next(f for f, v in zip(forms, values, strict=True) if v.get("kind") == "credentials")
    assert any(b.name.startswith("Create") for b in create.find_all(role="button"))


def test_broken_need_shows_core_reason(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    status = status_of("status-l2-missing-credentials")
    need = next(n for n in status["pipelines"][0]["needs"] if n["kind"] == "platform")
    need.update(state="broken", reason="platform `physical-l2` does not parse: line 3")
    answer(status)
    doc = guide(client, lab)
    node = need_node(doc, "platforms/physical-l2.yaml")
    assert node.attrs.get("data-state") == "broken"
    row = next(a for a in ancestors(node) if "need-row" in a.attrs.get("class", ""))
    assert "platform `physical-l2` does not parse: line 3" in row.text
    assert "Broken" in row.text  # words, not colour alone


def test_edges_labelled_by_field(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    status = status_of("status-l2-missing-credentials")
    status["edges"].append(
        {
            "from_path": "specs/l2.yaml",
            "field": "roles/leaf/profile",
            "to_path": "profiles/sonic-leaf-ib.yaml",
            "to_entry": None,
            "resolved": True,
        }
    )
    answer(status)
    doc = guide(client, lab)
    labels = [n.text for n in doc.iter() if "edge-field" in n.attrs.get("class", "")]
    assert "credentials" in labels
    assert "roles.leaf.profile" in labels
    assert "inventory.chassis.credentials" in labels
    assert not any("/" in label for label in labels)
    edge = next(
        n
        for n in doc.iter()
        if "guide-edge" in n.attrs.get("class", "") and "roles.leaf.profile" in n.text
    )
    assert "profiles/sonic-leaf-ib.yaml" in edge.text


def test_one_step_list_per_pipeline(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, {**CLAB_FILES, **L2_FILES})
    answer(two_pipelines())
    doc = guide(client, lab)
    lists = step_lists(doc)
    assert len(lists) == 2
    l2 = next(ol for ol in lists if "l2@l2" in ol.attrs.get("aria-label", ""))
    names = [li.attrs["data-step"] for li in l2.iter() if "data-step" in li.attrs]
    assert names == ["shape", "first-test", "details", "discover", "build", "deploy", "smoke"]
    clab = next(ol for ol in lists if "clab1@clab1" in ol.attrs.get("aria-label", ""))
    # On containerlab core marks Discover and Deploy not needed: the list drops them.
    clab_steps = [li.attrs["data-step"] for li in clab.iter() if "data-step" in li.attrs]
    assert clab_steps == ["shape", "first-test", "details", "build", "smoke"]


def test_rollup_counts(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, {**CLAB_FILES, **L2_FILES})
    answer(two_pipelines())
    doc = guide(client, lab)
    rollup = doc.by_id("lab-rollup")
    assert rollup is not None and rollup.attrs.get("hx-swap-oob") == "true"
    assert rollup.text == "2 pipelines: 1 smoke passed, 1 at Details"


def test_rollup_one_pipeline(desc, tmp_path):
    lab = Lab("abc", "demo", tmp_path, tmp_path / "fabric", False, None)
    view = guide_view(status_of("status-l2-missing-credentials"), desc, lab)
    assert view.rollup == "1 pipeline: 1 at First Test"


def test_next_step_highlighted_with_its_button(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, {**CLAB_FILES, **L2_FILES})
    status = status_of("status-clab")
    for step in status["pipelines"][0]["steps"]:
        if step["id"] == "build":
            step.update(state="next", reason="no bound file yet")
        elif step["id"] == "smoke":
            step.update(state="blocked", blocked_by="build")
    answer(status)
    doc = guide(client, lab)
    (current,) = [n for n in doc.iter() if n.attrs.get("aria-current") == "step"]
    assert current.attrs.get("data-step") == "build"
    assert "Build" in current.text
    assert "no bound file yet" in current.text
    buttons = [b for b in current.find_all(role="button") if b.attrs.get("data-action") == "build"]
    assert len(buttons) == 1
    assert json.loads(buttons[0].attrs["hx-vals"]) == {
        "action": "build",
        "fabric": "clab1",
        "site": "clab1",
        "label": "clab1@clab1",
    }
    # The charted pipeline's guide goes into its own card, out of band.
    slot = next(a for a in ancestors(current) if a.attrs.get("hx-swap-oob"))
    assert slot.attrs["id"].startswith("guide-")


def test_details_next_offers_the_first_create(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(two_pipelines())
    doc = guide(client, lab)
    current = next(
        n
        for n in doc.iter()
        if n.attrs.get("aria-current") == "step" and n.attrs.get("data-step") == "details"
    )
    names = [i.attrs.get("value") for i in current.iter() if i.attrs.get("name") == "kind"]
    assert names == ["credentials"]


def test_collapsed_after_smoke_passed(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, CLAB_FILES)
    answer(status_of("status-smoke-passed"))
    doc = guide(client, lab)
    (details,) = [n for n in doc.iter() if n.tag == "details"]
    assert "open" not in details.attrs
    summary = next(n for n in details.iter() if n.tag == "summary")
    assert summary.text == "Set up: smoke passed on 2026-11-24"
    assert step_lists(details)  # the list is kept, folded away


def test_status_failure_shows_old_chart_and_warning(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, CLAB_FILES)
    answer("Traceback (most recent call last):\n  boom\n", exit_code=1)
    doc = guide(client, lab)
    banners = [n for n in doc.iter() if "banner-warning" in n.attrs.get("class", "")]
    assert len(banners) == 1
    assert "lab status" in banners[0].text
    assert not step_lists(doc)
    rollup = doc.by_id("lab-rollup")
    assert rollup is not None and rollup.text == ""
    page = parse(client.get(f"/labs/{lab.id}").text)
    assert [n for n in page.iter() if n.tag == "ol" and "stages" in n.attrs.get("class", "")]


def test_core_warnings_are_drawn(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    status = status_of("status-l2-missing-credentials")
    status["warnings"] = ["plugin fabricgym-otg failed to load: ImportError"]
    answer(status)
    doc = guide(client, lab)
    banners = [n for n in doc.iter() if "banner-warning" in n.attrs.get("class", "")]
    assert [b.text for b in banners] == ["plugin fabricgym-otg failed to load: ImportError"]


def test_create_hidden_without_run_commands(make_client, workspace, desc, answer):
    client = make_client(
        lab_command=FAKE,
        access_policy=lambda request: Access(
            frozenset({EDIT_FILES, CHANGE_LAB, MANAGE_LABS}), "read-only"
        ),
    )
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of("status-l2-missing-credentials"))
    doc = guide(client, lab)
    assert need_node(doc, "credentials/l2.yaml").attrs.get("data-state") == "missing"
    assert not [n for n in doc.iter() if n.tag == "form"]


def test_page_loads_the_guide_after_the_page(client, workspace, desc):
    lab = new_lab(workspace, desc, CLAB_FILES)
    page = parse(client.get(f"/labs/{lab.id}").text)
    loader = page.by_id("lab-guide")
    assert loader is not None
    assert loader.attrs.get("hx-get") == f"/partials/labs/{lab.id}/guide"
    assert loader.attrs.get("hx-trigger") == "load"
    body = page.by_id("lab-body")
    assert body is not None and loader in list(body.iter())  # redrawn on lab-changed
    assert page.by_id("lab-rollup") is not None
    slots = [n for n in page.iter() if n.attrs.get("id", "").startswith("guide-")]
    assert len(slots) == 1


@pytest.mark.parametrize(
    "name", ["status-clab", "status-l2-missing-credentials", "status-smoke-passed"]
)
def test_every_fixture_renders(client, workspace, desc, answer, name):
    lab = new_lab(workspace, desc, {**CLAB_FILES, **L2_FILES})
    answer(status_of(name))
    doc = guide(client, lab)
    assert step_lists(doc)


# --- fix round 1 ---


def apply_oob(page: Node, partial: Node) -> Node:
    """``page`` as htmx leaves it once the guide partial has loaded: each out-of-band element
    replaces the page's element of its id, and the rest fills #lab-guide."""
    rest = []
    for child in partial.children:
        if isinstance(child, Node) and child.attrs.get("hx-swap-oob") == "true":
            old = page.by_id(child.attrs["id"])
            assert old is not None and old.parent is not None, child.attrs["id"]
            siblings = old.parent.children
            siblings[siblings.index(old)] = child
            child.parent = old.parent
        else:
            rest.append(child)
    target = page.by_id("lab-guide")
    assert target is not None
    target.children = rest
    for child in rest:
        if isinstance(child, Node):
            child.parent = target
    return page


def test_workspace_file_links_to_workspace_lab(client, workspace, desc, answer):
    """Core reads a referenced file from the lab, then the Workspace; so does the link."""
    lab = new_lab(workspace, desc, L2_FILES)
    shipped = workspace / desc.lab_dir_subdir / "platforms" / "physical-l2.yaml"
    shipped.parent.mkdir(parents=True, exist_ok=True)
    shipped.write_text("name: physical-l2\n")
    answer(status_of("status-l2-missing-credentials"))
    doc = guide(client, lab)
    node = need_node(doc, "platforms/physical-l2.yaml")
    (link,) = node.find_all(role="link")
    assert link.attrs["href"] == "/labs/workspace/file?path=platforms/physical-l2.yaml"
    assert client.get(link.attrs["href"]).status_code == 200
    spec = need_node(doc, "specs/l2.yaml").find_all(role="link")[0]
    assert spec.attrs["href"] == f"/labs/{lab.id}/file?path=specs/l2.yaml"


def test_fresh_lab_has_one_next_step(client, workspace, desc, answer):
    """A spec and a site with no bound file: the guide's card is the pipeline, counted in
    the heading, and the empty state's other next step is gone."""
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of("status-l2-missing-credentials"))
    page = parse(client.get(f"/labs/{lab.id}").text)
    page = apply_oob(page, guide(client, lab))
    body = page.by_id("lab-body")
    assert body is not None
    assert "No pipelines yet" not in body.text
    heading = page.by_id("pipelines-header")
    assert heading is not None and "(1)" in heading.text
    # The guide updates the count only: the header keeps its Create link.
    assert heading.find(role="link", name="Create").attrs["href"] == "#create-heading"
    current = [n for n in body.iter() if n.attrs.get("aria-current") == "step"]
    assert len(current) == 1
    # The lab's one pipeline is the guide's card: drawn open.
    (details,) = [
        n
        for n in body.iter()
        if n.tag == "details" and "pipeline-details" in n.attrs.get("class", "")
    ]
    assert "open" in details.attrs


def test_guide_cards_have_stable_ids(client, workspace, desc, answer):
    """lab.js puts focus back in a pipeline by its section's id, after the guide reloads."""
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of("status-l2-missing-credentials"))

    def card_ids() -> list[str]:
        doc = guide(client, lab)
        return [
            n.attrs.get("id", "")
            for n in doc.iter()
            if n.tag == "section" and "pipeline" in n.attrs.get("class", "").split()
        ]

    first = card_ids()
    assert len(first) == 1 and first[0]
    assert card_ids() == first


def test_create_drawn_once_when_details_next(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(two_pipelines())
    doc = guide(client, lab)
    forms = [
        n
        for n in doc.iter()
        if n.tag == "form"
        and any(i.attrs.get("value") == "credentials" for i in n.iter() if i.tag == "input")
    ]
    assert len(forms) == 1
    assert any(a.attrs.get("aria-current") == "step" for a in ancestors(forms[0]))
    # The node still says what is wrong.
    node = need_node(doc, "credentials/l2.yaml")
    row = next(a for a in ancestors(node) if "need-row" in a.attrs.get("class", ""))
    assert "Missing" in row.text and "does not exist" in row.text


def test_failure_banner_says_what_to_do(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, CLAB_FILES)
    answer("not json", exit_code=1)
    doc = guide(client, lab)
    (banner,) = [n for n in doc.iter() if "banner-warning" in n.attrs.get("class", "")]
    assert "Reload the page to try again" in banner.text


def test_step_list_named_by_the_pipeline_label(desc, tmp_path):
    lab = Lab("abc", "demo", tmp_path, tmp_path / "fabric", False, None)
    status = status_of("status-clab")
    status["pipelines"][0]["site"] = "local"
    (pg,) = guide_view(status, desc, lab).pipelines
    assert pg.label == "clab1" and pg.key == "clab1@local"


def test_step_list_aria_label_uses_label(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    status = status_of("status-clab")
    status["pipelines"][0]["site"] = "local"
    answer(status)
    (ol,) = step_lists(guide(client, lab))
    assert ol.attrs["aria-label"] == "Setup steps for clab1"


# --- the guide's first command on the labs Add Lab creates ---

CLAB_SPEC_ONLY = {"fabric-spec:fabric=clab1": "fabric: clab1\n"}
"""What Add Lab's containerlab shape writes: a spec, no site (core pairs it with ``local``)."""
L2_FILLED = {
    "fabric-spec:fabric=tg1": "fabric: tg1\n",
    "site:site=tg1": "site: tg1\nwhere: physical-l2\ncredentials: tg1\n",
}
"""What Add Lab's physical-l2 shape writes, its site filled in: a spec and a site."""


@pytest.fixture
def status_only(monkeypatch):
    """Make the fake answer ``lab status`` with ``status``; any other command prints its
    argv and exits 0."""

    def set_to(status: dict[str, Any]) -> None:
        monkeypatch.setenv("FAKE_MODE", "json")
        monkeypatch.setenv("FAKE_STDOUT_BY", json.dumps({"status": json.dumps(status)}))
        monkeypatch.setenv("FAKE_OTHERWISE", "exit")

    return set_to


def guide_button(doc: Node, action: str) -> Node:
    (current,) = [n for n in doc.iter() if n.attrs.get("aria-current") == "step"]
    (button,) = [n for n in current.iter() if n.attrs.get("data-action") == action]
    return button


def test_guide_build_runs_on_a_spec_only_containerlab_lab(client, workspace, desc, status_only):
    lab = new_lab(workspace, desc, CLAB_SPEC_ONLY)
    status_only(status_of("status-clab-spec-only"))
    button = guide_button(guide(client, lab), "build")
    assert button.attrs.get("hx-post") == f"/labs/{lab.id}/run"
    response = client.post(f"/labs/{lab.id}/run", data=json.loads(button.attrs["hx-vals"]))
    assert response.status_code == 200, response.text
    run = lab_runner(client.app).get(lab.id)
    assert run is not None and run.wait(20) == 0
    argv = json.loads(run.output().splitlines()[0])
    assert argv == ["fabric", "build", "clab1", "--site", "local", "--lab-dir", str(lab.root)]
    assert run.label == "clab1"


def test_guide_discover_confirms_on_a_physical_l2_lab(client, workspace, desc, status_only):
    lab = new_lab(workspace, desc, L2_FILLED)
    status_only(status_of("status-l2-discover-next"))
    button = guide_button(guide(client, lab), "discover")
    assert button.attrs.get("hx-post") == f"/labs/{lab.id}/confirm"
    dialog = client.post(f"/labs/{lab.id}/confirm", data=json.loads(button.attrs["hx-vals"]))
    assert dialog.status_code == 200, dialog.text
    (box,) = parse(dialog.text).find_all(role="dialog")
    assert "Discover tg1@tg1" in box.text
    assert "sites/tg1.yaml" in box.text
    # The site file's own field still fills the command (its credential store).
    assert "fabric discover tg1 --site tg1 --apply" in box.text
    assert "--credentials tg1" in box.text


@pytest.mark.parametrize(
    ("files", "name", "form"),
    [
        (CLAB_SPEC_ONLY, "status-clab-spec-only", {"fabric": "clab1", "site": "elsewhere"}),
        (CLAB_SPEC_ONLY, "status-clab-spec-only", {"fabric": "other", "site": "local"}),
        (L2_FILLED, "status-l2-discover-next", {"fabric": "tg1", "site": "local"}),
    ],
)
def test_a_pair_core_does_not_report_is_refused(
    client, workspace, desc, status_only, files, name, form
):
    lab = new_lab(workspace, desc, files)
    status_only(status_of(name))
    for action, route in (("build", "run"), ("discover", "confirm")):
        response = client.post(f"/labs/{lab.id}/{route}", data={"action": action, **form})
        assert response.status_code == 400, (action, form)
        assert lab_runner(client.app).get(lab.id) is None


def test_discover_core_says_is_not_needed_is_refused(client, workspace, desc, status_only):
    lab = new_lab(workspace, desc, CLAB_SPEC_ONLY)
    status_only(status_of("status-clab-spec-only"))  # containerlab: discover not-needed
    form = {"action": "discover", "fabric": "clab1", "site": "local"}
    assert client.post(f"/labs/{lab.id}/confirm", data=form).status_code == 400


def test_unknown_pair_refused_with_the_reason_when_lab_status_fails(
    client, workspace, desc, answer
):
    lab = new_lab(workspace, desc, CLAB_SPEC_ONLY)
    answer("not json", exit_code=1)
    form = {"action": "build", "fabric": "clab1", "site": "local"}
    response = client.post(f"/labs/{lab.id}/run", data=form)
    assert response.status_code == 400
    assert "lab status" in response.text
    assert lab_runner(client.app).get(lab.id) is None


@pytest.mark.parametrize(
    "headers", [{"sec-fetch-site": "cross-site"}, {"origin": "http://evil.example"}]
)
def test_guide_refuses_a_foreign_origin(client, workspace, desc, monkeypatch, tmp_path, headers):
    """The guide partial runs ``lab status``: a foreign page may not start it."""
    lab = new_lab(workspace, desc, CLAB_SPEC_ONLY)
    log = tmp_path / "argv.log"
    monkeypatch.setenv("FAKE_LOG", str(log))
    response = client.get(f"/partials/labs/{lab.id}/guide", headers=headers)
    assert response.status_code == 403
    assert not log.exists()  # no child process was started


BARE = {
    "format": 2,
    "lab_dir": "/labs/demo",
    "pipelines": [],
    "edges": [],
    "unpaired": [],
    "no_lab_type": {"reason": "the lab has no spec to read it from"},
    "warnings": [],
}
"""Core's real ``lab status`` of a lab added with no shape: it holds no file at all."""


def no_lab_type_client(make_client, read_only: bool = False):
    if not read_only:
        return make_client(lab_command=FAKE)
    return make_client(
        lab_command=FAKE,
        access_policy=lambda request: Access(
            frozenset({EDIT_FILES, CHANGE_LAB, MANAGE_LABS}), "read-only"
        ),
    )


def test_no_lab_type_line_names_types_and_reason(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, {})
    answer(status_of("status-no-lab-type"), choices="choices.json")
    html = client.get(f"/partials/labs/{lab.id}/guide").text
    assert (
        "No lab type yet (Try it on this machine, Real switches + Linux hosts, "
        "Real switches + keysight-aresone…): the lab has no spec to read it from." in html
    )
    doc = parse(html)
    assert "What kind of lab is this?" in doc.text
    assert "Not used in any pipeline" not in doc.text


def test_stray_file_listed_with_why_and_cards_disabled(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, {})
    answer(status_of("status-no-lab-type-stray"), choices="choices.json")
    html = client.get(f"/partials/labs/{lab.id}/guide").text
    assert "Not used in any pipeline" in html
    assert "sites/clab.yaml" in html and "containerlab labs need no site file" in html
    (blocker,) = [n for n in parse(html).iter() if "guide-init-blocker" in n.attrs.get("class", "")]
    assert blocker.text == "sites/clab.yaml is not used in any pipeline; remove it or pair it first"
    buttons = type_buttons(html)
    assert len(buttons) == 6 and all("disabled" in b.attrs for b in buttons)
    doc = parse(html)
    (row,) = [n for n in doc.iter() if n.attrs.get("data-path") == "sites/clab.yaml"]
    (opened,) = [n for n in row.iter() if n.tag == "a"]
    assert opened.attrs["href"] == f"/labs/{lab.id}/file?path=sites/clab.yaml"
    (remove,) = [n for n in row.iter() if n.tag == "button"]
    assert remove.attrs["hx-post"] == f"/labs/{lab.id}/confirm"
    assert json.loads(remove.attrs["hx-vals"]) == {"action": "remove", "path": "sites/clab.yaml"}


def test_cards_post_lab_init_with_the_type(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, {})
    answer(status_of("status-no-lab-type"), choices="choices.json")
    doc = parse(client.get(f"/partials/labs/{lab.id}/guide").text)
    forms = [n for n in doc.iter() if n.tag == "form" and "type-card" in n.attrs.get("class", "")]
    assert len(forms) == 6
    for f in forms:
        assert f.attrs["action"] == f"/labs/{lab.id}/run"
        hidden = {n.attrs["name"]: n.attrs["value"] for n in f.iter() if n.tag == "input"}
        assert hidden["action"] == "lab-init" and hidden["type"]
        (button,) = [n for n in f.iter() if n.tag == "button"]
        assert "disabled" not in button.attrs


def test_cards_follow_the_init_effect_to_the_confirmation(make_client, workspace, desc, answer):
    """A description giving lab init a non-local effect sends each card to /confirm."""

    def changes_lab(raw: dict[str, Any]) -> None:
        raw["lab_commands"]["init"]["effect"] = "changes-lab"

    install_description(workspace, changes_lab)
    client = make_client(lab_command=FAKE)
    lab = new_lab(workspace, desc, {})
    answer(status_of("status-no-lab-type"), choices="choices.json")
    doc = parse(client.get(f"/partials/labs/{lab.id}/guide").text)
    forms = [n for n in doc.iter() if n.tag == "form" and "type-card" in n.attrs.get("class", "")]
    assert len(forms) == 6
    for f in forms:
        assert f.attrs["action"] == f"/labs/{lab.id}/confirm"
        assert f.attrs["hx-post"] == f"/labs/{lab.id}/confirm"
        assert f.attrs["hx-target"] == "#command-dialog"


def test_no_lab_type_hides_create_spec_and_site_rows(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, {})
    answer(status_of("status-no-lab-type"), choices="choices.json")
    html = client.get(f"/partials/labs/{lab.id}/guide").text
    assert 'id="create-row-fabric-spec" class="create-row" hx-swap-oob' in html
    assert 'id="create-row-site" class="create-row" hx-swap-oob' in html
    page = client.get(f"/labs/{lab.id}").text
    assert 'id="create-row-fabric-spec"' in page and 'id="create-row-site"' in page


def test_typed_lab_has_no_cards(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, CLAB_FILES)
    answer(status_of("status-clab"), choices="choices.json")
    html = client.get(f"/partials/labs/{lab.id}/guide").text
    assert "What kind of lab is this?" not in html and "No lab type yet" not in html
    assert "create-row-site" not in html


def test_read_only_no_lab_type_has_no_cards_and_no_remove(make_client, workspace, desc, answer):
    client = no_lab_type_client(make_client, read_only=True)
    lab = new_lab(workspace, desc, {})
    answer(status_of("status-no-lab-type-stray"), choices="choices.json")
    doc = parse(client.get(f"/partials/labs/{lab.id}/guide").text)
    assert "No lab type yet: the lab has no spec to read it from." in doc.text
    assert "sites/clab.yaml" in doc.text
    assert [n for n in doc.iter() if n.tag == "a" and "Open" in n.text]
    assert not [n for n in doc.iter() if n.tag in ("button", "form")]
    assert "What kind of lab is this?" not in doc.text


def test_choices_failure_keeps_line_and_files_without_cards(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, {})
    answer(status_of("status-no-lab-type-stray"), choices="Traceback: boom\n")
    doc = parse(client.get(f"/partials/labs/{lab.id}/guide").text)
    assert "No lab type yet: the lab has no spec to read it from." in doc.text
    assert "sites/clab.yaml" in doc.text and "lab choices" in doc.text
    assert not [n for n in doc.iter() if n.tag == "form"]
    assert "Use this type" not in doc.text


def test_guided_empty_lab_shows_loading_until_the_guide_replaces_it(
    client, workspace, desc, answer
):
    lab = new_lab(workspace, desc, {})
    answer(status_of("status-no-lab-type"), choices="choices.json")
    page = parse(client.get(f"/labs/{lab.id}").text)
    empty = page.by_id("pipelines-empty")
    assert empty is not None and "Loading the lab's setup" in empty.text
    assert "Create a" not in empty.text
    merged = apply_oob(page, guide(client, lab))
    empty = merged.by_id("pipelines-empty")
    assert empty is not None and "What kind of lab is this?" in empty.text


def test_no_pointer_when_core_sees_files_it_cannot_pair(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    status = status_of("status-l2-missing-credentials")
    status["unpaired"] = [status["pipelines"][0]["needs"][0]]
    status["pipelines"] = []
    answer(status)
    doc = parse(client.get(f"/partials/labs/{lab.id}/guide").text)
    assert not [n for n in doc.iter() if "guide-empty" in n.attrs.get("class", "")]


def test_other_references_name_each_file_once(client, workspace, desc, answer):
    """A file outside every pipeline with two references (a starter site: its platform and an
    unresolved login) is one row, its references under it, not one row per reference."""
    lab = new_lab(workspace, desc, L2_FILES)
    status = status_of("status-l2-missing-credentials")
    status["edges"] = [
        {
            "from_path": "sites/teststudio.yaml",
            "field": "inventory/credentials",
            "to_path": None,
            "to_entry": "CHANGE-ME",
            "resolved": False,
        },
        {
            "from_path": "sites/teststudio.yaml",
            "field": "where",
            "to_path": "platforms/physical.yaml",
            "to_entry": None,
            "resolved": True,
        },
    ]
    answer(status)
    doc = guide(client, lab)
    section = next(
        n for n in doc.iter() if n.tag == "section" and "guide-other" in n.attrs.get("class", "")
    )
    files = [
        n for n in section.iter() if n.tag == "li" and "guide-file" in n.attrs.get("class", "")
    ]
    assert len(files) == 1
    assert sum("sites/teststudio.yaml" in a.text for a in files[0].iter() if a.tag == "a") == 1
    (branch,) = [
        n for n in files[0].iter() if n.tag == "ul" and "guide-branch" in n.attrs.get("class", "")
    ]
    assert len([n for n in branch.iter() if n.tag == "li" and n.parent is branch]) == 2
    # The heading counts files, as its rows are.
    assert "(1)" in section.find(role="heading").text


def test_next_step_shows_cores_does_and_after_that(client, workspace, desc, status_only):
    lab = new_lab(workspace, desc, CLAB_SPEC_ONLY)
    status_only(status_of("status-clab-spec-only"))
    (current,) = [n for n in guide(client, lab).iter() if n.attrs.get("aria-current") == "step"]
    assert "Build turns specs/" in current.text and "nothing is started yet." in current.text
    assert "After that:" in current.text and "Smoke Test starts the containers" in current.text
    # Not-needed steps are skipped; no other step carries the sentence.
    assert "After that:" not in guide(client, lab).text.replace(current.text, "")


def test_chip_names_the_lab_type(client, workspace, desc, status_only):
    lab = new_lab(workspace, desc, {**CLAB_FILES, **L2_FILES})
    status_only(status_of("status-clab"))
    assert "Lab type: Try it on this machine" in guide(client, lab).text


def test_no_chip_without_a_lab_type_title(client, workspace, desc, status_only):
    lab = new_lab(workspace, desc, {**CLAB_FILES, **L2_FILES})
    status = status_of("status-clab")
    status["pipelines"][0]["lab_type_title"] = None
    status_only(status)
    assert "Lab type:" not in guide(client, lab).text


def type_buttons(html: str) -> list[Node]:
    """The cards' Use this type buttons (ui.command_button for lab-init)."""
    return [
        n
        for n in parse(html).iter()
        if n.tag == "button" and n.attrs.get("data-action") == "lab-init"
    ]


def test_cores_init_blockers_disable_the_cards(client, workspace, desc, answer):
    """The cards follow core's init_blockers, drawn as given, not the studio's own reading
    of the unused files."""
    lab = new_lab(workspace, desc, {})
    status = status_of("status-no-lab-type")
    status["init_blockers"] = ["core says not now"]
    answer(status, choices="choices.json")
    html = client.get(f"/partials/labs/{lab.id}/guide").text
    assert "core says not now" in html
    assert len(type_buttons(html)) == 6
    assert all("disabled" in b.attrs for b in type_buttons(html))
    stray = status_of("status-no-lab-type-stray")
    stray["init_blockers"] = []
    answer(stray, choices="choices.json")
    html = client.get(f"/partials/labs/{lab.id}/guide").text
    assert "sites/clab.yaml" in html and "remove it or pair it first" not in html
    assert len(type_buttons(html)) == 6
    assert not any("disabled" in b.attrs for b in type_buttons(html))


def drop_lab_command(workspace: Path, key: str) -> None:
    install_description(workspace, lambda raw: raw["lab_commands"].pop(key))


def test_without_lab_init_the_page_has_todays_empty_state_and_no_cards(
    client, workspace, desc, answer
):
    lab = new_lab(workspace, desc, {})
    drop_lab_command(workspace, "init")
    answer(status_of("status-no-lab-type"), choices="choices.json")
    html = client.get(f"/partials/labs/{lab.id}/guide").text
    doc = parse(html)
    assert "Use this type" not in html and "What kind of lab is this?" not in html
    assert "No lab type yet" not in doc.text
    empty = doc.by_id("pipelines-empty")
    assert empty is not None
    assert empty.text.strip().startswith("No pipelines yet. Create a ")
    assert "create-row-site" not in html  # Create keeps its spec and site rows


def test_without_lab_remove_unused_files_have_no_remove(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, {})
    drop_lab_command(workspace, "remove")
    answer(status_of("status-no-lab-type-stray"), choices="choices.json")
    doc = parse(client.get(f"/partials/labs/{lab.id}/guide").text)
    (row,) = [n for n in doc.iter() if n.attrs.get("data-path") == "sites/clab.yaml"]
    assert [n for n in row.iter() if n.tag == "a"]
    assert not [n for n in row.iter() if n.tag == "button"]
    assert "What kind of lab is this?" in doc.text


def test_typed_lab_with_no_pipeline_has_todays_empty_state_and_its_unused_files(
    client, workspace, desc, answer
):
    """A spec and a site core does not pair: the lab has a lab type, no pipeline."""
    lab = new_lab(workspace, desc, L2_FILES)
    status = status_of("status-l2-missing-credentials")
    spec, site = (
        {"kind": n["kind"], "path": n["path"], "state": "present", "why": None}
        for n in status["pipelines"][0]["needs"][:2]
    )
    site["why"] = "core's reason it is unused"
    status.update(
        pipelines=[],
        edges=[],
        unpaired=[spec, site],
        init_blockers=["the lab already has a lab type"],
    )
    answer(status)
    doc = parse(client.get(f"/partials/labs/{lab.id}/guide").text)
    empty = doc.by_id("pipelines-empty")
    assert empty is not None
    assert (
        "No pipelines yet. A pipeline starts when a spec and a site are built together: "
        "use Create below." in empty.text
    )
    assert "Not used in any pipeline" in empty.text and "core's reason it is unused" in empty.text
    rows = [n for n in empty.iter() if n.attrs.get("data-path") in (spec["path"], site["path"])]
    assert len(rows) == 2
    for row in rows:
        assert [n for n in row.iter() if n.tag == "a"]
        (remove,) = [n for n in row.iter() if n.tag == "button"]
        assert json.loads(remove.attrs["hx-vals"])["action"] == "remove"
    assert "What kind of lab is this?" not in doc.text and "No lab type yet" not in doc.text
