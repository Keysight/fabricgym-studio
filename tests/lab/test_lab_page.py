"""The lab page: its pipelines drawn as a chart, and the commands run behind confirmations."""

from __future__ import annotations

import hashlib
import html
import json
import shlex
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import markupsafe
import pytest
from fabricgym.fabric import BoundTopology

from fabricgym_studio.lab.actions import prepare
from fabricgym_studio.lab.commands import ArgvError
from fabricgym_studio.lab.description import Description, load_description
from fabricgym_studio.lab.drafts import write_draft
from fabricgym_studio.lab.labs import add_lab, list_labs
from fabricgym_studio.lab.pipelines import build_view, scan
from fabricgym_studio.lab_page_routes import SHIPPED_NOTE
from fabricgym_studio.lab_routes import lab_runner
from tests.a11y import Node, ancestors, field_label, parse, table_rows
from tests.lab.conftest import FIXTURES, install_description, make_lab
from tests.test_runs_page import _matches

FAKE = (sys.executable, str(FIXTURES / "fake_fabricgym.py"))


def bound_yaml(name: str = "clos") -> str:
    return f"name: {name}\ntemplate: t\nparams: {{}}\nplatform: p\nnodes: []\nlinks: []\n"


def deployed_yaml(
    name: str = "clos", *, bound_hash: str | None = None, state: str = "deployed"
) -> str:
    h = f'bound_source_hash: "{bound_hash}"\n' if bound_hash else ""
    return f"name: {name}\nstate: {state}\nplatform: p\nnodes: []\nlinks: []\n{h}"


PIPELINE = {
    "fabric-spec:fabric=clos": "fabric: clos\n",
    "site:site=s1": "name: s1\ncredentials: c1\n",
    "site-discovered:site=s1": "x: 1\n",
    "bound-topology:fabric=clos,site=s1": bound_yaml(),
    "deployed-topology:fabric=clos,site=s1": deployed_yaml(),
    "credentials:name=c1": "credentials: {}\n",
}


@pytest.fixture
def desc(workspace) -> Description:
    return load_description(workspace)


def new_lab(workspace: Path, desc: Description, files: dict[str, str], name: str = "lab1"):
    """A listed lab holding ``files`` (keys as in ``make_lab``); returns (lab id, lab root)."""
    root = workspace.parent / "labs" / name
    add_lab(workspace, desc, str(root))
    make_lab(root.parent, desc, name, files)
    labs, _ = list_labs(workspace, desc)
    lab = next(lab for lab in labs if lab.name == name)
    return lab.id, lab.root


def rel(desc: Description, kind: str, **parts: str) -> str:
    return desc.kind(kind).patterns[0].format(**parts)


def href(lab_id: str, path: str) -> str:
    return f"/labs/{lab_id}/file?path={quote(path, safe='/')}"


@pytest.fixture
def client(make_client, workspace):
    return make_client(lab_command=FAKE)


def buttons(page: str, action: str) -> list[Node]:
    """The command buttons for ``action`` on ``page`` that are shown (lab.js finds them the
    same way; a confirm's hidden held twin is not one the user can reach)."""
    return [n for n in parse(page).find_all(role="button") if n.attrs.get("data-action") == action]


def button(page: str, action: str) -> Node:
    """The first command button for ``action`` on ``page``."""
    found = buttons(page, action)
    assert found, f"no {action} button"
    return found[0]


def finished(client, lab_id: str):
    run = lab_runner(client.app).get(lab_id)
    assert run is not None
    assert run.wait(20) is not None
    return run


def argv_of(run) -> list[str]:
    return json.loads(run.output().splitlines()[0])


def vals_of(node: Node) -> dict[str, str]:
    """The form values a button posts (its hx-vals)."""
    return json.loads(node.attrs["hx-vals"])


def dialog_of(text: str) -> Node:
    (dialog,) = parse(text).find_all(role="dialog")
    return dialog


def confirmed(client, lab_id: str, form: dict[str, str]) -> dict[str, str]:
    """Confirm ``form`` and return what the dialog's confirm button posts to /run."""
    dialog = client.post(f"/labs/{lab_id}/confirm", data=form)
    assert dialog.status_code == 200, dialog.text
    return vals_of(button(dialog.text, form["action"]))


def shown(argv: list[str]) -> str:
    return html.escape(shlex.join(argv), quote=False)


def test_pipeline_rendered_with_nodes_and_buttons(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    response = client.get(f"/labs/{lab_id}")
    assert response.status_code == 200
    page = response.text
    doc = parse(page)
    assert [h.text for h in doc.find_all(tag="h3") if h.attrs.get("class") == "card-title"] == [
        "clos@s1"
    ]
    for kind, parts in (
        ("fabric-spec", {"fabric": "clos"}),
        ("site", {"site": "s1"}),
        ("site-discovered", {"site": "s1"}),
        ("bound-topology", {"fabric": "clos", "site": "s1"}),
        ("deployed-topology", {"fabric": "clos", "site": "s1"}),
        ("credentials", {"name": "c1"}),  # a shared file, attached through the references
    ):
        assert href(lab_id, rel(desc, kind, **parts)) in page, kind
    for name in (
        "Build: writes a local file",
        "Discover: reads the lab",
        "Deploy: changes the lab",
        "Cleanup: tears down the lab",
    ):
        doc.find(role="button", name=name)
    assert '<svg class="arrow' not in page  # the rail is drawn in the stylesheet
    assert f'hx-get="/partials/labs/{lab_id}/status"' in page
    assert f'hx-get="/partials/labs/{lab_id}/run"' in page
    assert "/static/lab.js?v=" in page
    # The body refreshes itself by selecting its own element; the buttons inside must not
    # inherit that selection, or their dialogs and output would be filtered away.
    body = page[page.index('id="lab-body"') :].split(">", 1)[0]
    assert 'hx-select="#lab-body"' in body and 'hx-disinherit="*"' in body


def test_buttons_carry_effect_and_phrase(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    page = client.get(f"/labs/{lab_id}").text
    for action, label, effect, phrase in (
        ("build", "Build", "local", "writes a local file"),
        ("discover", "Discover", "reads-lab", "reads the lab"),
        ("deploy", "Deploy", "changes-lab", "changes the lab"),
        ("cleanup", "Cleanup", "tears-down", "tears down the lab"),
    ):
        b = button(page, action)
        assert b.name == f"{label}: {phrase}", action
        assert b.attrs["data-effect"] == effect, action
    # One legend line under the Pipelines heading names the effects present (the Create
    # card has its own, for its rows).
    doc = parse(page)
    create = _create_card(doc)
    (legend,) = [
        p
        for p in doc.iter()
        if p.tag == "p" and "writes a local file" in p.text and create not in _ancestors(p)
    ]
    assert legend.text == "writes a local file reads the lab changes the lab tears down the lab"


def test_discover_and_deploy_need_confirmation(client, workspace, desc):
    lab_id, root = new_lab(workspace, desc, PIPELINE)
    page = client.get(f"/labs/{lab_id}").text
    assert button(page, "discover").attrs["hx-post"] == f"/labs/{lab_id}/confirm"
    assert button(page, "deploy").attrs["hx-post"] == f"/labs/{lab_id}/confirm"
    assert button(page, "build").attrs["hx-post"] == f"/labs/{lab_id}/run"

    form = {"fabric": "clos", "site": "s1", "label": "clos@s1"}
    dialog = client.post(f"/labs/{lab_id}/confirm", data={"action": "discover", **form})
    assert dialog.status_code == 200
    discover = ["fabric", "discover", "clos", "--site", "s1", "--apply", "--lab-dir", str(root)]
    discover += ["--credentials", "c1"]  # from the site file's field
    assert shown(discover) in dialog.text
    assert dialog_of(dialog.text).name == "Discover clos@s1: this reads the lab"
    confirm = button(dialog.text, "discover")
    assert confirm.name == "Discover clos@s1: reads the lab"
    assert confirm.attrs["data-effect"] == "reads-lab"
    # Not destructive: focus starts on the dialog's first control, not on Cancel.
    assert "autofocus" not in parse(dialog.text).find(role="button", name="Cancel").attrs
    dialog = client.post(f"/labs/{lab_id}/confirm", data={"action": "deploy", **form})
    deploy = ["fabric", "deploy", "-t", "clos@s1", "-o", "clos@s1", "--lab-dir", str(root)]
    assert shown(deploy) in dialog.text
    assert dialog_of(dialog.text).name == "Deploy clos@s1: this changes the lab"
    assert button(dialog.text, "deploy").attrs["data-effect"] == "changes-lab"
    assert "autofocus" in parse(dialog.text).find(role="button", name="Cancel").attrs
    assert rel(desc, "bound-topology", fabric="clos", site="s1") in dialog.text
    assert rel(desc, "deployed-topology", fabric="clos", site="s1") in dialog.text
    assert lab_runner(client.app).get(lab_id) is None  # confirming runs nothing

    response = client.post(f"/labs/{lab_id}/run", data={"action": "build", **form})
    assert response.status_code == 200
    run = finished(client, lab_id)
    assert argv_of(run) == [
        "fabric", "build", "clos", "--site", "s1", "--lab-dir", str(root), "--name", "clos",
    ]  # fmt: skip


def test_deploy_label_comes_from_the_pipeline(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    form = {"action": "deploy", "fabric": "clos", "site": "s1", "label": "other"}
    response = client.post(f"/labs/{lab_id}/run", data=form)
    assert response.status_code == 400
    assert lab_runner(client.app).get(lab_id) is None


def test_deploy_user_value_is_checked(client, workspace, desc):
    lab_id, root = new_lab(workspace, desc, PIPELINE)
    form = {"action": "deploy", "fabric": "clos", "site": "s1"}
    bad = client.post(f"/labs/{lab_id}/run", data={**form, "ssh_host": "-oProxyCommand=x"})
    assert bad.status_code == 400
    assert lab_runner(client.app).get(lab_id) is None
    dialog = client.post(f"/labs/{lab_id}/confirm", data={**form, "ssh_host": "host1"})
    assert "--ssh-host host1" in dialog.text
    vals = confirmed(client, lab_id, {**form, "ssh_host": "host1"})
    assert client.post(f"/labs/{lab_id}/run", data=vals).status_code == 200
    assert argv_of(finished(client, lab_id))[-2:] == ["--ssh-host", "host1"]


def test_run_needs_the_confirmation_it_showed(client, workspace, desc):
    lab_id, root = new_lab(workspace, desc, PIPELINE)
    form = {"action": "discover", "fabric": "clos", "site": "s1"}
    forged = client.post(f"/labs/{lab_id}/run", data=form)
    assert forged.status_code == 400 and "confirm" in forged.text
    vals = confirmed(client, lab_id, form)
    wrong = client.post(f"/labs/{lab_id}/run", data={**vals, "confirmed": "0" * 64})
    assert wrong.status_code == 409
    # The site's credentials changed after the dialog was shown: its argv is not the one shown.
    site = root / desc.lab_dir_subdir / rel(desc, "site", site="s1")
    site.write_text("name: s1\ncredentials: c2\n")
    changed = client.post(f"/labs/{lab_id}/run", data=vals)
    assert changed.status_code == 409
    assert "the command changed since you confirmed it; confirm again" in changed.text
    assert lab_runner(client.app).get(lab_id) is None
    vals = confirmed(client, lab_id, form)
    assert client.post(f"/labs/{lab_id}/run", data=vals).status_code == 200
    assert argv_of(finished(client, lab_id))[-2:] == ["--credentials", "c2"]


PLAN = {
    "deployed": "clos@s1",
    "platform": "sonic",
    "steps": [
        {"node": "sw1", "action": "undo-ops", "summary": "undo 3 operations", "commands": ["c1"]},
        {"node": "sw2", "action": "skip", "summary": "no baseline captured", "commands": []},
        {"node": None, "action": "refuse", "summary": "recorded hostname mismatch", "commands": []},
        {"node": "sw1", "action": "roundtrip-check", "summary": "check config", "commands": []},
    ],
}


def test_cleanup_dialog_shows_plan_refusals_first(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", json.dumps(PLAN))
    form = {"action": "cleanup", "fabric": "clos", "site": "s1", "label": "clos@s1"}
    dialog = client.post(f"/labs/{lab_id}/confirm", data=form).text
    refusal = dialog.index("recorded hostname mismatch")
    assert refusal < dialog.index("undo 3 operations") < dialog.index("check config")
    assert dialog.index("undo 3 operations") < dialog.index("no baseline captured")  # by node
    alerts = [n.text for n in parse(dialog).find_all(role="alert")]
    assert alerts == ["Refuses: recorded hostname mismatch"]
    confirm = button(dialog, "cleanup")  # the destroy refuses on its own
    assert confirm.name == "Destroy clos@s1: tears down the lab"
    assert confirm.attrs["data-effect"] == "tears-down"
    assert dialog_of(dialog).name == "Cleanup clos@s1: this tears down the lab"
    assert "autofocus" in parse(dialog).find(role="button", name="Cancel").attrs


def test_cleanup_dialog_without_a_plan_has_no_confirm(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "no <deployed> file")
    monkeypatch.setenv("FAKE_EXIT", "1")
    form = {"action": "cleanup", "fabric": "clos", "site": "s1"}
    dialog = client.post(f"/labs/{lab_id}/confirm", data=form).text
    assert "no &lt;deployed&gt; file" in dialog
    (alert,) = parse(dialog).find_all(role="alert")
    assert "Could not get the cleanup plan" in alert.text and "no <deployed> file" in alert.text
    assert "Destroy" not in dialog
    assert buttons(dialog, "cleanup") == []


def _cls(node: Node) -> list[str]:
    return node.attrs.get("class", "").split()


def _of_class(node: Node, cls: str) -> list[Node]:
    return [n for n in node.iter() if cls in _cls(n)]


def test_command_dialog_takes_the_dialog_anatomy(client, workspace, desc):
    """ui-refinement.md#dialogs: the effect band as header, the subject as a key and value
    list on the form grid, the command line a well with Copy, the user's values a form
    grid with a secondary Update Command, and a footer of Cancel and the solid confirm."""
    lab_id, root = new_lab(workspace, desc, PIPELINE)
    form = {"action": "deploy", "fabric": "clos", "site": "s1", "ssh_host": "host1"}
    dialog = dialog_of(client.post(f"/labs/{lab_id}/confirm", data=form).text)
    assert "dialog-md" in _cls(dialog)  # 640 px
    (header,) = [n for n in dialog.iter() if n.tag == "header"]
    assert {"dialog-header", "is-band", "effect-changes-lab"} <= set(_cls(header))
    assert header.find(tag="h2").text == "Deploy clos@s1: this changes the lab"
    (body,) = _of_class(dialog, "dialog-body")

    (subject,) = [n for n in body.iter() if n.tag == "dl"]
    assert "kv-list" in _cls(subject) and "form-grid" in _cls(subject.parent)
    assert [n.text for n in subject.find_all(tag="dt")] == ["Lab", "Bound file", "Deployed file"]

    (argv,) = _of_class(body, "argv")
    deploy = ["fabric", "deploy", "-t", "clos@s1", "-o", "clos@s1", "--lab-dir", str(root)]
    assert argv.raw_text == "fabricgym " + shlex.join([*deploy, "--ssh-host", "host1"])
    assert "data-copy-source" in argv.attrs  # app.js copies the well's text, all of it
    well = argv.parent
    assert "well" in _cls(well) and "data-copy-host" in well.attrs
    (toolbar,) = _of_class(well, "well-toolbar")
    copy = toolbar.find(role="button", name="Copy Command")
    assert "data-copy" in copy.attrs and "btn-quiet" in _cls(copy)
    # "Runs" leads the well's own header, not a line of its own above it.
    (lead,) = _of_class(toolbar, "well-toolbar-lead")
    assert lead.text == "Runs" and toolbar.children[0] is lead
    assert not [n for n in body.iter() if n.tag == "p" and n.text.startswith("Runs")]

    values = next(n for n in body.iter() if _matches(n, "form.user-values"))
    (grid,) = _of_class(values, "form-grid")
    (field,) = [n for n in grid.iter() if n.tag == "input" and n.attrs.get("type") == "text"]
    assert field.attrs["name"] == "ssh_host" and field.attrs["value"] == "host1"
    (label,) = [n for n in grid.iter() if n.tag == "label"]
    assert label.attrs["for"] == field.attrs["id"]
    assert label.text == "SSH host (platforms deployed to one host) (optional)"
    update = grid.find(role="button", name="Update Command")
    assert "btn-secondary" in _cls(update) and update.attrs["type"] == "submit"
    assert "form-action" in _cls(update.parent)
    # The order is kept: subject, command line, the user's values.
    flat = list(body.iter())
    assert flat.index(subject) < flat.index(argv) < flat.index(values)

    (footer,) = _of_class(dialog, "dialog-footer")
    assert "dialog-actions" in _cls(footer)
    assert [b.name for b in footer.find_all(role="button")] == [
        "Cancel",
        "Deploy clos@s1: changes the lab",
    ]


def test_a_confirm_held_for_an_update_says_why_in_a_tip(client, workspace, desc):
    """While a typed value is not yet in the command, lab.js shows the confirm's held twin:
    the same command, disabled, its reason a tip tied by aria-describedby to a host that
    takes focus (a disabled button cannot). Server-drawn and hidden; never a title."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    form = {"action": "deploy", "fabric": "clos", "site": "s1", "ssh_host": "host1"}
    dialog = dialog_of(client.post(f"/labs/{lab_id}/confirm", data=form).text)
    (footer,) = _of_class(dialog, "dialog-footer")
    (ready,) = [n for n in footer.iter() if n.attrs.get("data-confirm") == "ready"]
    (held,) = [n for n in footer.iter() if n.attrs.get("data-confirm") == "held"]
    assert not ready.hidden and held.hidden
    send = ready.find(role="button", name="Deploy clos@s1: changes the lab")
    assert "disabled" not in send.attrs and "hx-post" in send.attrs
    (off,) = held.find_all(role="button")  # searched from the hidden element itself
    assert "disabled" in off.attrs and "hx-post" not in off.attrs
    assert off.attrs["data-action"] == "deploy" and off.attrs["data-effect"] == "changes-lab"
    host = off.parent
    assert host.attrs.get("tabindex") == "0"
    tip = host.by_id(host.attrs["aria-describedby"])
    assert tip.attrs["role"] == "tooltip"
    assert tip.raw_text == "Deploy clos@s1: changes the lab. Update the command first."
    # The focused host is named by the control alone and described by its tip: the reason
    # is read once, not as part of the name and again as the description.
    assert host.name.startswith("Deploy clos@s1")  # from content: the control's words only
    assert "Update the command first" not in host.name
    assert host.description == "Deploy clos@s1: changes the lab. Update the command first."
    assert not [n for n in dialog.iter() if "title" in n.attrs]
    # A command with no values to type has nothing to hold.
    plain = dialog_of(
        client.post(f"/labs/{lab_id}/confirm", data={**form, "action": "discover"}).text
    )
    assert not [n for n in plain.iter() if n.attrs.get("data-confirm") == "held"]
    lab_js = (Path(__file__).parents[2] / "fabricgym_studio/static/lab.js").read_text()
    assert ".title =" not in lab_js and "data-confirm" in lab_js


def test_cleanup_dialog_is_wide_and_its_plan_is_lists_with_tags(
    client, workspace, desc, monkeypatch
):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", json.dumps(PLAN))
    form = {"action": "cleanup", "fabric": "clos", "site": "s1", "label": "clos@s1"}
    dialog = dialog_of(client.post(f"/labs/{lab_id}/confirm", data=form).text)
    assert "dialog-lg" in _cls(dialog)  # 880 px
    (body,) = _of_class(dialog, "dialog-body")
    flat = list(body.iter())
    title = body.find(role="heading", name="What Cleanup Will Do (sonic)")
    (refusal,) = body.find_all(role="alert")
    assert "banner-danger" in _cls(refusal)
    nodes = _of_class(body, "plan-node")
    heads = [next(n for n in node.iter() if n.tag == "h4") for node in nodes]
    assert [h.text for h in heads] == ["sw1", "sw2"]
    assert all("block-title" in _cls(h) for h in heads)  # sized as a block's title
    assert flat.index(title) < flat.index(refusal) < flat.index(nodes[0])  # refusals first
    steps = [[li for li in node.iter() if li.tag == "li"] for node in nodes]
    assert [[li.find(tag="span").text for li in node] for node in steps] == [
        ["undo-ops", "roundtrip-check"],
        ["skip"],
    ]
    assert all("tag" in _cls(li.find(tag="span")) for node in steps for li in node)
    (undo, check), (skip,) = steps
    assert undo.text.startswith("undo-ops undo 3 operations")
    assert [w.raw_text for w in _of_class(undo, "well-body")] == ["c1"]
    assert _of_class(check, "well") == [] and _of_class(skip, "well") == []
    # Container primitives space the plan: no margins of its own on a node's parts.
    css = (Path(__file__).parents[2] / "fabricgym_studio/static/app.css").read_text()
    assert ".plan-node h4" not in css and ".plan-node li" not in css


def test_run_conflict_is_409(client, workspace, desc, monkeypatch, tmp_path):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("FAKE_GATE", str(gate))
    form = {"fabric": "clos", "site": "s1"}
    assert client.post(f"/labs/{lab_id}/run", data={"action": "build", **form}).status_code == 200
    try:
        busy = client.post(f"/labs/{lab_id}/run", data={"action": "build", **form})
        assert busy.status_code == 409
        assert "running build" in busy.text
        # The reply fills #command-output (innerHTML), so it never nests the target.
        assert 'id="command-output"' not in busy.text
        # The refusal answers the user's own click, so it is announced assertively.
        (alert,) = parse(busy.text).find_all(role="alert")
        assert "running build" in alert.text
        page = client.get(f"/labs/{lab_id}").text
        cleanup = button(page, "cleanup")
        assert "disabled" in cleanup.attrs
        # A disabled button cannot take focus: its host does, and says why.
        assert cleanup.parent.attrs["tabindex"] == "0"
        # P7: the phrase is the Cleanup's, never read as the running Build's.
        off = "Cleanup: tears down the lab. Off while Build runs in this lab."
        assert cleanup.parent.description == off
        # The task panel replaces the "This lab is running ..." banner: the buttons say why.
        assert "This lab is running" not in page and "commands are disabled" not in page
        # A confirmation opened meanwhile says so, and runs no plan.
        dialog = client.post(f"/labs/{lab_id}/confirm", data={"action": "cleanup", **form})
        assert "running build" in dialog.text and "Destroy" not in dialog.text
        polling = client.get(f"/partials/labs/{lab_id}/run")
        assert "HX-Trigger" not in polling.headers
        assert "hx-trigger" not in polling.text  # task.js updates it in place, never re-swaps
        assert 'id="command-output"' not in polling.text
    finally:
        gate.write_text("")
    finished(client, lab_id)


def test_output_is_escaped_and_a_finished_run_is_a_summary_row(
    client, workspace, desc, monkeypatch
):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "<b>built</b>")
    form = {"action": "build", "fabric": "clos", "site": "s1"}
    started = client.post(f"/labs/{lab_id}/run", data=form)
    assert started.headers["HX-Trigger"] == "lab-changed"  # its buttons disable
    finished(client, lab_id)
    ended = client.get(f"/partials/labs/{lab_id}/run")
    assert "&lt;b&gt;built&lt;/b&gt;" in ended.text and "<b>built" not in ended.text
    # A page load shows the last output without refreshing again (no reload loop).
    assert "HX-Trigger" not in ended.headers
    (panel,) = parse(ended.text).find_all(role="region")
    assert panel.name == "Build clos@s1"
    assert panel.find_all(text="Finished")
    assert "data-progress-url" not in panel.attrs and "data-done-event" not in panel.attrs
    # One summary row: the output is folded behind Show Output.
    toggle = panel.find(role="button", name="Show Output")
    assert toggle.attrs["aria-expanded"] == "false"


def test_acceptance_dialog_after_exit_3(client, workspace, desc, monkeypatch):
    lab_id, root = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_EXIT", "3")
    form = {"action": "deploy", "fabric": "clos", "site": "s1"}
    first = confirmed(client, lab_id, form)
    client.post(f"/labs/{lab_id}/run", data=first)
    finished(client, lab_id)
    body = client.get(f"/partials/labs/{lab_id}/run").text
    accept = button(body, "deploy")
    assert accept.name == "Deploy clos@s1 Anyway: changes the lab"  # R-F2-3: its target
    assert accept.attrs["data-effect"] == "changes-lab"
    assert "changes the lab" in accept.text  # solid: the phrase is shown, not only named
    assert accept.attrs["hx-target"] == "#command-output"
    assert accept.attrs["hx-swap"] == "innerHTML"
    (panel,) = parse(body).find_all(role="region")
    assert panel.name == "Deploy clos@s1"
    assert [n.name for n in panel.iter() if n.attrs.get("data-action") == "deploy"] == [
        accept.name  # the panel's footer
    ]
    # R-F2-3: the banner's title is the warning's own last output line.
    (title,) = [n for n in panel.iter() if "banner-title" in n.attrs.get("class", "").split()]
    assert title.raw_text == lab_runner(client.app).get(lab_id).output().splitlines()[-1]
    # The banner is no live region; task.js says this once the redraw puts it in place.
    (said,) = [n for n in panel.iter() if "data-task-announce" in n.attrs]
    assert said.attrs["data-task-announce"] == (
        "Deploy stopped on a warning; it can run again, accepting the warning."
    )
    vals = vals_of(accept)
    assert vals["accept"] == "1" and vals["confirmed"] != first["confirmed"]
    # The first confirmation does not cover the accepting argv.
    stale = client.post(f"/labs/{lab_id}/run", data={**first, "accept": "1"})
    assert stale.status_code == 409

    monkeypatch.setenv("FAKE_EXIT", "0")
    assert client.post(f"/labs/{lab_id}/run", data=vals).status_code == 200
    expected = ["fabric", "deploy", "-t", "clos@s1", "-o", "clos@s1", "--lab-dir", str(root)]
    assert argv_of(finished(client, lab_id)) == [*expected, "--yes"]
    # accept is only for a command that declares it.
    build = {"action": "build", "fabric": "clos", "site": "s1", "accept": "1"}
    refused = client.post(f"/labs/{lab_id}/run", data=build)
    assert refused.status_code == 400 and "build has no warning to accept" in refused.text


def test_no_acceptance_for_another_exit_code(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_EXIT", "5")
    vals = confirmed(client, lab_id, {"action": "deploy", "fabric": "clos", "site": "s1"})
    client.post(f"/labs/{lab_id}/run", data=vals)
    finished(client, lab_id)
    body = client.get(f"/partials/labs/{lab_id}/run").text
    doc = parse(body)
    failed = doc.find(text="Failed")
    assert "exit 5" in failed.parent.text
    assert "anyway" not in body.lower() and buttons(body, "deploy") == []
    # A failure stays open, its output in view.
    (panel,) = doc.find_all(role="region")
    assert panel.find(role="button", name="Hide Output").attrs["aria-expanded"] == "true"


def test_last_output_survives_a_restart(make_client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_EXIT", "2")
    first = make_client(lab_command=FAKE)
    first.post(f"/labs/{lab_id}/run", data={"action": "build", "fabric": "clos", "site": "s1"})
    run = finished(first, lab_id)
    restarted = make_client(lab_command=FAKE)  # a new app: its runner has no runs in memory
    assert lab_runner(restarted.app).get(lab_id) is None
    body = restarted.get(f"/partials/labs/{lab_id}/run").text
    assert str(markupsafe.escape(run.output().splitlines()[0])) in body
    (panel,) = parse(body).find_all(role="region")
    assert panel.name == "Build clos@s1"  # its target, from the run's record
    assert "Last output, from before the studio restarted." in panel.text
    failed = panel.find(text="Failed")
    assert "exit 2" in failed.parent.text
    assert "data-progress-url" not in panel.attrs  # an ended run is not polled


def test_a_restored_run_that_did_not_finish_says_why(make_client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    client = make_client(lab_command=FAKE)
    logs = lab_runner(client.app).state_dir / "lab-commands"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"{lab_id}.log").write_text("first\nhalfway there\n")
    (logs / f"{lab_id}.json").write_text(
        json.dumps({"action": "deploy", "argv": ["fabric", "deploy"], "returncode": None})
    )
    (panel,) = parse(client.get(f"/partials/labs/{lab_id}/run").text).find_all(role="region")
    assert panel.name == "Deploy"  # its form went with the studio: the action alone
    badge = panel.find(text="Did not finish")
    assert "did not finish while the studio ran" in badge.parent.text
    assert panel.find(tag="pre").text == "first halfway there"
    assert panel.find(tag="code").text == "fabricgym fabric deploy"


def test_workspace_lab_has_no_new_or_scaffolds(client, workspace, desc):
    shared = workspace / desc.lab_dir_subdir / rel(desc, "credentials", name="c1")
    shared.parent.mkdir(parents=True)
    shared.write_text("credentials: {}\n")
    page = client.get("/labs/workspace").text
    assert href("workspace", rel(desc, "credentials", name="c1")) in page
    assert buttons(page, "scaffold") == []
    assert parse(page).find_all(role="heading", name="Create") == []
    assert "Move to Workspace" not in page
    scaffold = {"action": "scaffold", "kind": "fabric-spec", "name": "n1"}
    for route in ("run", "confirm"):
        assert client.post(f"/labs/workspace/{route}", data=scaffold).status_code == 400, route
    assert lab_runner(client.app).get("workspace") is None
    assert not (workspace / desc.lab_dir_subdir / rel(desc, "fabric-spec", fabric="n1")).exists()


def _shipped_spec(desc) -> str:
    """A shipped example spec, relative to the lab directory."""
    sub = desc.lab_dir_subdir + "/"
    return next(
        p.removeprefix(sub)
        for p in sorted(desc.shipped)
        if p.startswith(sub)
        and (hit := desc.classify(p.removeprefix(sub)))
        and hit[0].kind == "fabric-spec"
    )


def test_workspace_lab_draws_no_pipelines_and_points_at_a_lab(client, workspace, desc):
    """Pipelines belong in a lab: the Workspace lab draws none, even of files built there.
    Its Pipelines section says so, and lists the files that belong in a lab: neither shared
    setup nor shipped. A live deployment among them keeps its Cleanup."""
    make_lab(workspace, desc, "", PIPELINE)
    example = _shipped_spec(desc)
    (workspace / desc.lab_dir_subdir / example).parent.mkdir(parents=True, exist_ok=True)
    (workspace / desc.lab_dir_subdir / example).write_text("fabric: x\n")
    page = client.get("/labs/workspace").text
    doc = parse(page)
    for action in ("build", "discover", "deploy", "forget", "scaffold"):
        assert buttons(page, action) == [], action
    assert "/partials/labs/workspace/status" not in page and doc.by_id("lab-summary") is None
    assert doc.by_id("lab-guide") is None
    region = doc.find(role="region", name="Pipelines")
    assert "Pipelines belong in a lab" in region.text
    assert region.find(role="link", name="Go to Labs").attrs["href"] == "/labs"
    assert region.find_all(role="button", name="Create") == []
    (table,) = region.find_all(role="table")
    rows = {r["File"].text: r for r in table_rows(table)}
    misplaced = {
        rel(desc, "fabric-spec", fabric="clos"),
        rel(desc, "site", site="s1"),
        rel(desc, "site-discovered", site="s1"),
        rel(desc, "bound-topology", fabric="clos", site="s1"),
        rel(desc, "deployed-topology", fabric="clos", site="s1"),
    }
    assert set(rows) == misplaced
    deployed = rows[rel(desc, "deployed-topology", fabric="clos", site="s1")]
    (cleanup,) = deployed["Action"].find_all(role="button")
    assert vals_of(cleanup) == {
        "action": "cleanup",
        "fabric": "clos",
        "site": "s1",
        "label": "clos@s1",
    }
    # Shared setup and shipped files are the Files section's, and only there.
    files = doc.find(role="region", name="Files")
    listed = [r["File"].text for t in files.find_all(role="table") for r in table_rows(t)]
    assert rel(desc, "credentials", name="c1") in listed and example in listed
    assert not misplaced & set(listed)


def test_workspace_lab_runs_only_cleanup_and_forget(client, workspace, desc, monkeypatch):
    make_lab(workspace, desc, "", PIPELINE)
    for action in ("build", "discover", "deploy"):
        form = {"action": action, "fabric": "clos", "site": "s1"}
        for route in ("confirm", "run"):
            response = client.post(f"/labs/workspace/{route}", data=form)
            assert response.status_code == 400 and "in a lab" in response.text, (action, route)
    assert lab_runner(client.app).get("workspace") is None
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", json.dumps(PLAN))
    form = {"action": "cleanup", "fabric": "clos", "site": "s1", "label": "clos@s1"}
    vals = confirmed(client, "workspace", form)
    monkeypatch.delenv("FAKE_MODE")  # the run echoes its argument list
    monkeypatch.delenv("FAKE_STDOUT")
    assert client.post("/labs/workspace/run", data=vals).status_code == 200
    argv = argv_of(finished(client, "workspace"))
    assert argv == ["cleanup", "fabric", "-t", "clos@s1", "--lab-dir", str(workspace)]


def test_workspace_lab_shows_core_error_text_of_a_failed_command(
    client, workspace, desc, monkeypatch
):
    make_lab(workspace, desc, "", PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", json.dumps(PLAN))
    form = {"action": "cleanup", "fabric": "clos", "site": "s1", "label": "clos@s1"}
    vals = confirmed(client, "workspace", form)
    said = "Error: the lab directory cannot be written (core's own words)"
    monkeypatch.setenv("FAKE_STDOUT", said)
    monkeypatch.setenv("FAKE_EXIT", "1")
    client.post("/labs/workspace/run", data=vals)
    finished(client, "workspace")
    (panel,) = parse(client.get("/partials/labs/workspace/run").text).find_all(role="region")
    assert panel.attrs["data-state"] == "failed"
    assert "exit 1" in panel.find(text="Failed").parent.text
    assert said in panel.text


def test_move_to_workspace_refuses_existing_name(client, workspace, desc):
    lab_id, root = new_lab(
        workspace,
        desc,
        {"credentials:name=c1": "mine\n", "credentials:name=c2": "two\n"},
    )
    taken = rel(desc, "credentials", name="c1")
    (workspace / desc.lab_dir_subdir / taken).parent.mkdir(parents=True)
    (workspace / desc.lab_dir_subdir / taken).write_text("theirs\n")
    page = client.get(f"/labs/{lab_id}").text
    assert "Move to Workspace" in page
    response = client.post(f"/labs/{lab_id}/move", data={"path": taken})
    assert response.status_code == 409
    assert (root / desc.lab_dir_subdir / taken).read_text() == "mine\n"
    assert (workspace / desc.lab_dir_subdir / taken).read_text() == "theirs\n"

    free = rel(desc, "credentials", name="c2")
    response = client.post(f"/labs/{lab_id}/move", data={"path": free}, follow_redirects=False)
    assert response.status_code == 303
    assert not (root / desc.lab_dir_subdir / free).exists()
    assert (workspace / desc.lab_dir_subdir / free).read_text() == "two\n"


def test_only_shared_setup_moves_to_workspace(client, workspace, desc):
    """Move to Workspace is for shared setup (the description's ``shared`` kinds): a lab's
    specs and sites are its pipelines' own and stay in the lab."""
    lab_id, root = new_lab(workspace, desc, {**PIPELINE, "credentials:name=c1": "c\n"})
    doc = parse(client.get(f"/labs/{lab_id}").text)
    share = doc.by_id("share-heading")
    assert share is not None
    offered = [
        r["File"].text
        for t in doc.find_all(role="table")
        for r in table_rows(t)
        if "Action" in r and r["Action"].find_all(role="button", name="Move to Workspace")
    ]
    assert offered == [rel(desc, "credentials", name="c1")]
    for kind, parts in (("site", {"site": "s1"}), ("fabric-spec", {"fabric": "clos"})):
        path = rel(desc, kind, **parts)
        assert client.post(f"/labs/{lab_id}/move", data={"path": path}).status_code == 403
        assert (root / desc.lab_dir_subdir / path).exists()


def test_move_refuses_generated_and_escaping_paths(client, workspace, desc):
    lab_id, root = new_lab(workspace, desc, PIPELINE)
    bound = rel(desc, "bound-topology", fabric="clos", site="s1")
    assert client.post(f"/labs/{lab_id}/move", data={"path": bound}).status_code == 403
    assert (root / desc.lab_dir_subdir / bound).exists()
    # The labs file is writable, but it is not a file of this lab.
    labs_file = workspace / desc.labs_file().path
    escape = f"../../../{workspace.name}/{desc.labs_file().path}"
    assert (root / desc.lab_dir_subdir / escape).resolve() == labs_file.resolve()
    before = labs_file.read_text()
    response = client.post(f"/labs/{lab_id}/move", data={"path": escape})
    assert response.status_code == 403
    assert labs_file.read_text() == before


def test_plugin_warning_shown(make_client, workspace, desc, monkeypatch):
    lab_id, root = new_lab(workspace, desc, PIPELINE)
    site = root / desc.lab_dir_subdir / rel(desc, "site", site="s1")
    site.write_text("name: s1\nplugins:\n  good: {}\n  bad: {}\n")
    extra = root / desc.lab_dir_subdir / "plugin-notes.yaml"
    extra.write_text("x: 1\n")

    def good(site_path, block):
        return {
            "format": 1,
            "files": [
                {
                    "path": str(extra),
                    "kind": "good-notes",
                    "label": "Notes",
                    "origin": "authored",
                    "schema": None,
                }
            ],
            "block_schema": None,
        }

    def bad(site_path, block):
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "fabricgym_studio.lab_page_routes.discover_hooks",
        lambda: ({"good": good, "bad": bad}, ["plugin gone: could not be loaded (x)"]),
    )
    page = make_client(lab_command=FAKE).get(f"/labs/{lab_id}").text
    assert "plugin gone: could not be loaded" in page
    assert "plugin bad for" in page and "boom" in page
    assert "Notes" in page and href(lab_id, "plugin-notes.yaml") in page


def test_new_pipeline_builds_chosen_pair(client, workspace, desc):
    lab_id, root = new_lab(
        workspace,
        desc,
        {**PIPELINE, "fabric-spec:fabric=leafspine": "fabric: leafspine\n"},
    )
    page = client.get(f"/labs/{lab_id}").text
    doc = parse(page)
    doc.find(role="heading", name="Create")
    (form,) = [
        f
        for f in doc.find_all(tag="form")
        if any(
            i.attrs.get("name") == "action" and i.attrs.get("value") == "build" for i in f.iter()
        )
    ]
    build = form.find(role="button", name="Build: writes a local file")
    assert build.attrs["type"] == "submit"
    # A quiet button, its phrase in the Create card's legend line (and its name and tip).
    assert build.find_all(text="writes a local file") == []
    in_chart = pipeline_regions(page)[0].find(role="button", name=build.name)
    assert in_chart.find_all(text="writes a local file") == []
    assert '<option value="leafspine">' in page
    form = {"action": "build", "fabric": "leafspine", "site": "s1"}
    assert client.post(f"/labs/{lab_id}/run", data=form).status_code == 200
    assert argv_of(finished(client, lab_id)) == [
        "fabric",
        "build",
        "leafspine",
        "--site",
        "s1",
        "--lab-dir",
        str(root),
    ]
    unknown = {"action": "build", "fabric": "nosuch", "site": "s1"}
    assert client.post(f"/labs/{lab_id}/run", data=unknown).status_code == 400


def test_new_spec_refuses_option_like_name(client, workspace, desc):
    lab_id, root = new_lab(workspace, desc, PIPELINE)
    page = client.get(f"/labs/{lab_id}").text
    assert 'name="kind" value="fabric-spec"' in page and 'name="kind" value="site"' in page
    for name in ("--force", "-x", "a/b", ""):
        form = {"action": "scaffold", "kind": "fabric-spec", "name": name}
        response = client.post(f"/labs/{lab_id}/run", data=form)
        assert response.status_code == 400, name
    assert lab_runner(client.app).get(lab_id) is None
    form = {"action": "scaffold", "kind": "fabric-spec", "name": "fresh"}
    assert client.post(f"/labs/{lab_id}/run", data=form).status_code == 200
    assert argv_of(finished(client, lab_id)) == ["fabric", "init", "fresh", "--lab-dir", str(root)]


def test_run_refused_on_non_loopback_bind(make_client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    client = make_client(host="0.0.0.0", lab_command=FAKE)
    form = {"action": "build", "fabric": "clos", "site": "s1"}
    for route in ("run", "confirm"):
        assert client.post(f"/labs/{lab_id}/{route}", data=form).status_code == 403
    response = client.post(f"/labs/{lab_id}/move", data={"path": "x"})
    assert response.status_code == 403
    assert lab_runner(client.app).get(lab_id) is None
    page = client.get(f"/labs/{lab_id}").text
    assert "data-action=" not in page
    assert "loopback" in page


def test_cross_origin_posts_and_status_refused(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    foreign = {"Origin": "http://evil.example"}
    form = {"action": "build", "fabric": "clos", "site": "s1"}
    assert client.post(f"/labs/{lab_id}/run", data=form, headers=foreign).status_code == 403
    assert client.get(f"/partials/labs/{lab_id}/status", headers=foreign).status_code == 403
    assert lab_runner(client.app).get(lab_id) is None


def test_status_partial_marks_out_of_date(client, workspace, desc, monkeypatch):
    lab_id, root = new_lab(
        workspace,
        desc,
        {**PIPELINE, "bound-topology:fabric=leafspine,site=s1": bound_yaml("leafspine")},
    )
    rows = [
        {"label": "clos@s1", "status": "stale", "reason": None},
        {"label": "leafspine@s1", "status": "adopted", "reason": None},
    ]
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", json.dumps(rows))
    page = parse(client.get(f"/labs/{lab_id}").text)
    body = parse(client.get(f"/partials/labs/{lab_id}/status").text)
    marks = [
        n
        for n in body.iter()
        if n.attrs.get("hx-swap-oob") == "true"
        and n.attrs["id"] not in ("lab-summary", "pipelines-note")
        and not {"stage-note", "preview-slot", "build-slot"} & set(n.attrs.get("class", "").split())
    ]
    assert len(marks) == 2
    for mark in marks:  # each lands on its pipeline's placeholder, a "Checking" badge
        assert page.by_id(mark.attrs["id"]).text == "Checking"
    assert sorted(m.text for m in marks) == ["Out of date", "adopted"]
    # And each pipeline's two stage notes land on theirs, in its Bound and Deployed stages.
    notes = [n for n in body.iter() if "stage-note" in n.attrs.get("class", "").split()]
    assert len(notes) == 4
    for note in notes:
        assert note.attrs["hx-swap-oob"] == "true"
        at = page.by_id(note.attrs["id"])
        while at is not None and at.role != "listitem":
            at = at.parent
        assert at is not None and at.name in ("Bound", "Deployed")
    summary = body.by_id("lab-summary")
    assert summary.attrs["hx-swap-oob"] == "true"
    badge = next(n for n in summary.iter() if "badge" in n.attrs.get("class", "").split())
    assert badge.text == "1 out of date" and "badge-warning" in badge.attrs["class"]


def test_status_partial_when_the_check_fails(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "no status for you")
    monkeypatch.setenv("FAKE_EXIT", "1")
    body = parse(client.get(f"/partials/labs/{lab_id}/status").text)
    note = body.by_id("lab-summary")
    assert note.attrs["hx-swap-oob"] == "true"
    assert note.find(text="Check failed") is not None
    assert note.text != "Check failed"  # the reason is visible beside it, not a title
    assert not any(n.attrs.get("title") for n in note.iter())


def test_stale_deployed_is_marked(client, workspace, desc, tmp_path):
    probe = tmp_path / "probe.yaml"
    probe.write_text(bound_yaml())
    current = BoundTopology.load_yaml(probe).content_hash()
    files = dict(PIPELINE)
    files["deployed-topology:fabric=clos,site=s1"] = deployed_yaml(bound_hash="0" * len(current))
    lab_id, _ = new_lab(workspace, desc, files)
    page = client.get(f"/labs/{lab_id}").text
    # The attention mark is drawn only (aria-hidden); the class is how CSS draws it. It is on
    # Cleanup, the next step: Deploy is off until the old deploy is cleaned up.
    assert "has-attention" in button(page, "cleanup").attrs["class"].split()
    assert "has-attention" not in button(page, "deploy").attrs["class"].split()
    assert "has-attention" not in button(page, "build").attrs["class"].split()
    (reason,) = parse(page).find_all(text="Its bound file changed since the deploy")
    assert rel(desc, "deployed-topology", fabric="clos", site="s1") in reason.parent.text


def test_unlinked_deployed_files_offer_cleanup(client, workspace, desc):
    files = {
        **PIPELINE,
        "deployed-topology:fabric=gone,site=s1": deployed_yaml("gone"),
        "deployed-topology:fabric=broken,site=s1": "state: [unclosed\n",
        "deployed-topology:fabric=old,site=s1": deployed_yaml("old").replace(
            "state: deployed", "state: destroyed"
        ),
    }
    lab_id, _ = new_lab(workspace, desc, files)
    page = client.get(f"/labs/{lab_id}").text
    cleanups = buttons(page, "cleanup")
    assert {b.name for b in cleanups} == {"Cleanup: tears down the lab"}
    fabrics = sorted(vals_of(b)["fabric"] for b in cleanups)
    assert fabrics == ["broken", "clos", "gone"]  # not the destroyed one
    gone = next(vals_of(b) for b in cleanups if vals_of(b)["fabric"] == "gone")
    assert gone == {"action": "cleanup", "fabric": "gone", "site": "s1", "label": "gone@s1"}


def test_cleanup_of_a_destroyed_file_is_refused(client, workspace, desc):
    files = dict(PIPELINE)
    files["deployed-topology:fabric=clos,site=s1"] = deployed_yaml().replace(
        "state: deployed", "state: destroyed"
    )
    lab_id, _ = new_lab(workspace, desc, files)
    form = {"action": "cleanup", "fabric": "clos", "site": "s1"}
    response = client.post(f"/labs/{lab_id}/confirm", data=form)
    assert response.status_code == 400 and "already destroyed" in response.text


def test_default_site_comes_from_the_description(client, workspace, monkeypatch):
    def home(raw):
        for kind in raw["kinds"]:
            for pattern in kind["patterns"]:
                if pattern.get("defaults"):
                    pattern["defaults"] = {"site": "home"}

    install_description(workspace, home)
    desc = load_description(workspace)
    lab_id, root = new_lab(
        workspace,
        desc,
        {
            "fabric-spec:fabric=clos": "fabric: clos\n",
            "site:site=home": "name: home\n",
            "bound-topology:fabric=clos,site=home": bound_yaml(),
        },
    )
    dialog = client.post(
        f"/labs/{lab_id}/confirm",
        data={"action": "deploy", "fabric": "clos", "site": "home", "label": "clos"},
    )
    assert dialog.status_code == 200, dialog.text
    expected = ["fabric", "deploy", "-t", "clos", "-o", "clos", "--lab-dir", str(root)]
    assert shown(expected) in dialog.text


def test_labs_list_links_each_lab_page(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, {})
    doc = parse(client.get("/labs").text)
    assert doc.find(role="link", name="lab1").attrs["href"] == f"/labs/{lab_id}"
    assert doc.find(role="link", name="Workspace").attrs["href"] == "/labs/workspace"


def test_unknown_lab_is_404(client):
    assert client.get("/labs/0123456789ab").status_code == 404
    response = client.post("/labs/0123456789ab/run", data={"action": "build"})
    assert response.status_code == 404


def test_build_with_a_non_local_effect_needs_the_confirmation(client, workspace, desc):
    def build_changes_the_lab(raw) -> None:
        for kind in raw["kinds"]:
            if kind["kind"] == "bound-topology":
                kind["producer"]["effect"] = "changes-lab"

    install_description(workspace, build_changes_the_lab)
    lab_id, root = new_lab(workspace, desc, PIPELINE)
    page = client.get(f"/labs/{lab_id}").text
    assert button(page, "build").attrs["hx-post"] == f"/labs/{lab_id}/confirm"
    form = {"action": "build", "fabric": "clos", "site": "s1"}
    refused = client.post(f"/labs/{lab_id}/run", data=form)
    assert refused.status_code == 400 and "confirm it first" in refused.text
    assert lab_runner(client.app).get(lab_id) is None
    vals = confirmed(client, lab_id, form)
    assert client.post(f"/labs/{lab_id}/run", data=vals).status_code == 200


def _hook_pages(client, workspace, desc, monkeypatch, tmp_path):
    """Each page or partial whose markup static/lab.js reads, rendered."""
    lab_id, root = new_lab(workspace, desc, PIPELINE)
    form = {"action": "deploy", "fabric": "clos", "site": "s1", "ssh_host": "host1"}
    client.post(f"/labs/{lab_id}/run", data={"action": "build", "fabric": "clos", "site": "s1"})
    finished(client, lab_id)
    site = rel(desc, "site", site="s1")
    write_draft(root / desc.lab_dir_subdir / site, "name: s2\n")
    return {
        "lab": lambda: client.get(f"/labs/{lab_id}").text,
        "dialog": lambda: client.post(f"/labs/{lab_id}/confirm", data=form).text,
        "output": lambda: client.get(f"/partials/labs/{lab_id}/run").text,
        "file": lambda: client.get(href(lab_id, site)).text,
    }


LAB_HOOKS = [
    ("lab", "div#command-dialog"),
    ("lab", "div#command-output"),
    ("lab", "div#lab-body"),
    ("output", "section.task-panel"),
    ("output", "pre[data-task-output]"),
    ("output", "button[data-task-copy]"),
    ("output", "button[data-task-wrap]"),
    ("output", "button[data-task-follow]"),
    ("dialog", "dialog.command-dialog"),
    ("dialog", "button[data-close-dialog]"),
    ("dialog", "form.user-values"),
    ("file", "button#file-save"),
    ("file", "span#file-status"),
    ("file", "div#draft-banner"),
    ("file", "button#draft-restore"),
    ("file", "button#draft-discard"),
    ("file", "div#file-conflict"),
    ("file", "button#conflict-overwrite"),
    ("file", "button#conflict-reload"),
    ("file", "pre#conflict-disk"),
    ("file", "section#file-issues"),
    ("file", "template#file-issue-kinds"),
    ("file", "template#file-status-kinds"),
    ("file", "div#file-editor"),
    ("file", "script#file-data"),
]


@pytest.mark.parametrize(("page", "selector"), LAB_HOOKS, ids=[f"{p}:{s}" for p, s in LAB_HOOKS])
def test_js_hooks_survive(client, workspace, desc, monkeypatch, tmp_path, page, selector):
    html_ = _hook_pages(client, workspace, desc, monkeypatch, tmp_path)[page]()
    assert any(_matches(n, selector) for n in parse(html_).iter()), selector


def test_dialog_hooks_nest_as_lab_js_reads_them(client, workspace, desc, monkeypatch, tmp_path):
    """lab.js opens ``#command-dialog``'s first ``dialog``, closes it on a click inside
    ``dialog .dialog-actions [data-action]``, and while a typed value is not yet in the
    command swaps the footer's ``[data-confirm="ready"]`` for its hidden ``held`` twin."""
    doc = parse(_hook_pages(client, workspace, desc, monkeypatch, tmp_path)["dialog"]())
    top = [c for c in doc.children if isinstance(c, Node)]
    assert [n.tag for n in top] == ["dialog"]  # the swap target's querySelector("dialog")
    (send,) = [n for n in doc.find_all(role="button") if "data-action" in n.attrs]
    assert send.tag == "button"
    slots = {n.attrs["data-confirm"]: n for n in doc.iter() if "data-confirm" in n.attrs}
    assert set(slots) == {"ready", "held"}
    assert send in slots["ready"].iter()
    assert all("dialog-actions" in _cls(slot.parent) for slot in slots.values())
    chain = []
    node = send.parent
    while node is not None:
        chain.append(node)
        node = node.parent
    assert any("dialog-actions" in n.attrs.get("class", "").split() for n in chain)
    assert chain[-2].tag == "dialog"
    form = next(n for n in doc.iter() if _matches(n, "form.user-values"))
    assert any(n.tag == "input" and n.attrs.get("type") == "text" for n in form.iter())


def test_scaffold_confirmation_title_says_create(client, workspace, desc):
    # A scaffold reaching the confirmation is titled by its verb, never a bare "New".
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    form = {"action": "scaffold", "kind": "fabric-spec", "name": "fresh"}
    response = client.post(f"/labs/{lab_id}/confirm", data=form)
    assert response.status_code == 200
    dialog = parse(response.text).find(role="dialog")
    assert dialog.name.startswith("Create"), dialog.name
    assert not dialog.name.startswith("New")


# The progress document of a lab's command (ui-refinement.md#command-progress, #output).


def progress(client, lab_id: str, after: object = None, run: str | None = None) -> dict:
    url = f"/partials/labs/{lab_id}/run/progress?"
    if after is not None:
        url += f"after={after}&"
    if run is not None:
        url += f"run={run}"
    response = client.get(url)
    assert response.status_code == 200, response.text
    return response.json()


def ended_run(client, lab_id: str, returncode: int, output: bytes = b"done\n"):
    """A run the lab's runner has finished with ``returncode``, without a process."""
    from fabricgym_studio.lab.commands import Run

    run = Run(lab_id, "deploy", ["fabric", "deploy"], 1000.0)
    run._append(output)
    run.returncode = returncode
    run.ended_at = 1042.0
    run._done.set()
    lab_runner(client.app)._last[lab_id] = run
    return run


def test_progress_of_a_running_command_appends_after_its_position(
    client, workspace, desc, monkeypatch, tmp_path
):
    # No bound file, so Build passes no --name and its echoed argument list fits one step line.
    unbuilt = {k: v for k, v in PIPELINE.items() if not k.startswith(("bound", "deployed"))}
    lab_id, _ = new_lab(workspace, desc, unbuilt)
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("FAKE_GATE", str(gate))
    client.post(f"/labs/{lab_id}/run", data={"action": "build", "fabric": "clos", "site": "s1"})
    run = lab_runner(client.app).get(lab_id)
    assert run is not None
    try:
        deadline = time.monotonic() + 10
        while not run.output():
            assert time.monotonic() < deadline
            time.sleep(0.01)
        doc = progress(client, lab_id, 0)
        assert doc["state"] == "running" and doc["done"] is False
        assert doc["output"] == {"text": run.output(), "next": run.end_position(), "trimmed": False}
        assert doc["activity"] == run.output().strip() == doc["display"]["step_line"]
        assert parse(doc["badge_html"]).find(text="Running") is not None
        # A second tab (or a reload) from 0 gets the same; a poll from next gets nothing new.
        assert progress(client, lab_id, 0)["output"] == doc["output"]
        assert progress(client, lab_id, doc["output"]["next"])["output"]["text"] == ""
    finally:
        gate.write_text("")
    finished(client, lab_id)
    end = progress(client, lab_id, doc["output"]["next"])
    assert end["state"] == "finished" and end["done"] is True
    assert doc["output"]["text"] + end["output"]["text"] == run.output()
    assert end["duration"] is not None and end["duration"] >= 0


@pytest.mark.parametrize(
    ("code", "state", "reason"),
    [
        (0, "finished", None),
        (5, "failed", "exit 5"),
        (-15, "failed", "killed by SIGTERM"),
        (-200, "failed", "exit -200"),
    ],
)
def test_progress_maps_each_ending_to_its_badge_and_reason(
    client, workspace, desc, code, state, reason
):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    ended_run(client, lab_id, code)
    doc = progress(client, lab_id)
    assert (doc["state"], doc["reason"], doc["done"]) == (state, reason, True)
    assert doc["duration"] == 42.0
    badge = parse(doc["badge_html"]).find(text=state.capitalize())
    assert badge is not None
    if reason:
        assert reason in parse(doc["badge_html"]).text


def test_progress_of_a_trimmed_position_starts_with_the_marker(
    client, workspace, desc, monkeypatch
):
    import fabricgym_studio.lab.commands as mod

    monkeypatch.setattr(mod, "MAX_BUFFER", 9)
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    run = ended_run(client, lab_id, 0, b"line one\nline two\n")
    assert run.output() == "line two\n"
    doc = progress(client, lab_id, 3)
    # The client's text may end inside a line: the marker starts a line of its own.
    assert doc["output"] == {
        "text": "\nEarlier output was trimmed.\nline two\n",
        "next": 18,
        "trimmed": True,
    }
    first = progress(client, lab_id, 0)["output"]
    assert first["text"] == "Earlier output was trimmed.\nline two\n" and first["trimmed"]
    # A position still in the buffer gets no marker.
    assert progress(client, lab_id, 14)["output"]["text"] == "two\n"


def test_progress_after_a_restart_reads_the_log(make_client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    client = make_client(lab_command=FAKE)
    logs = lab_runner(client.app).state_dir / "lab-commands"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"{lab_id}.log").write_text("first\nhalfway there\n")
    (logs / f"{lab_id}.json").write_text(
        json.dumps({"action": "deploy", "argv": ["x"], "returncode": None})
    )
    doc = progress(client, lab_id)
    assert doc["run"] == "logged"
    assert (doc["state"], doc["done"]) == ("unfinished", True)
    assert doc["reason"] == "did not finish while the studio ran"
    assert doc["activity"] == "halfway there"
    assert doc["output"]["text"] == "first\nhalfway there\n"
    assert progress(client, lab_id, 6)["output"] == {
        "text": "halfway there\n",
        "next": 20,
        "trimmed": False,
    }
    (logs / f"{lab_id}.json").write_text(
        json.dumps({"action": "deploy", "argv": ["x"], "returncode": 2})
    )
    doc = progress(client, lab_id)
    assert (doc["state"], doc["reason"]) == ("failed", "exit 2")


@pytest.mark.parametrize("after", ["", "abc", "-5", "1.5"])
def test_progress_reads_a_missing_or_odd_position_as_zero(client, workspace, desc, after):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    ended_run(client, lab_id, 0, b"all of it\n")
    assert progress(client, lab_id, after)["output"]["text"] == "all of it\n"


def test_progress_is_404_without_a_run_and_never_starts_one(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    assert client.get(f"/partials/labs/{lab_id}/run/progress").status_code == 404
    assert lab_runner(client.app).get(lab_id) is None
    assert client.get("/partials/labs/f00d/run/progress").status_code == 404
    assert client.get("/partials/labs/workspace/run/progress").status_code == 404


def test_a_poll_that_says_done_has_read_the_output_to_its_end(client, workspace, desc):
    """The run ends (its last output in) just after a poll has read its output: that poll
    must still say running, so the next one reads the rest; else the controller stops
    polling without it."""
    from fabricgym_studio.lab.commands import Run

    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    run = Run(lab_id, "deploy", ["fabric", "deploy"], 1000.0)
    run._append(b"early\n")
    read = run.output_since

    def then_ends(pos: int):
        got = read(pos)
        if not run.ended:
            run._append(b"late\n")
            run.returncode = 0
            run._done.set()
        return got

    run.output_since = then_ends  # type: ignore[method-assign]
    lab_runner(client.app)._last[lab_id] = run
    first = progress(client, lab_id, 6)
    assert (first["done"], first["output"]["text"]) == (False, "")
    last = progress(client, lab_id, first["output"]["next"])
    assert (last["done"], last["output"]["text"]) == (True, "late\n")


def test_a_run_that_lost_its_exit_status_has_failed(client, workspace, desc):
    from fabricgym_studio.lab.commands import Run

    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    run = Run(lab_id, "deploy", ["fabric", "deploy"], 1000.0)
    run._done.set()  # the watcher ended without an exit code
    lab_runner(client.app)._last[lab_id] = run
    doc = progress(client, lab_id)
    assert (doc["state"], doc["done"]) == ("failed", True)
    assert doc["reason"] == "the command's exit status was lost"


def test_progress_names_its_run_and_refuses_another(client, workspace, desc):
    """A tab still polling an earlier run gets 409 once another has started (task.js then
    redraws the panel from its final URL), never the new run's output read at the old
    run's position."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    first = ended_run(client, lab_id, 0, b"first run\n")
    doc = progress(client, lab_id, run=first.id)
    assert doc["run"] == first.id and doc["output"]["text"] == "first run\n"
    second = ended_run(client, lab_id, 0, b"second\n")
    stale = client.get(f"/partials/labs/{lab_id}/run/progress?run={first.id}&after=10")
    assert stale.status_code == 409
    assert progress(client, lab_id, 0, run=second.id)["output"]["text"] == "second\n"
    # No run named: the current one.
    assert progress(client, lab_id, 0)["run"] == second.id


def test_the_panel_polls_with_its_run_named(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    run = ended_run(client, lab_id, 0)
    import fabricgym_studio.lab_page_routes as routes

    ctx = SimpleNamespace(desc=desc)
    lab = SimpleNamespace(id=lab_id, name="lab1")
    view = routes.command_task(ctx, lab, run)  # type: ignore[arg-type]
    assert view.progress_url == f"/partials/labs/{lab_id}/run/progress?run={run.id}"
    assert view.final_url == f"/partials/labs/{lab_id}/run"


def test_a_command_well_is_capped_at_the_run_buffer(client, workspace, desc):
    """The live well keeps no more than a reload would show: the run buffer's size, with
    the same trimmed line the server starts a trimmed poll with."""
    from fabricgym_studio.lab.commands import MAX_BUFFER
    from fabricgym_studio.tasks import TRIMMED_LINE

    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    run = ended_run(client, lab_id, 0)
    import fabricgym_studio.lab_page_routes as routes

    ctx = SimpleNamespace(desc=desc)
    lab = SimpleNamespace(id=lab_id, name="lab1")
    view = routes.command_task(ctx, lab, run)  # type: ignore[arg-type]
    assert view.output_cap == MAX_BUFFER
    assert routes.TRIMMED == TRIMMED_LINE + "\n"


def test_task_js_redraws_a_superseded_panel_from_its_final_url():
    script = (Path(__file__).parents[2] / "fabricgym_studio" / "static" / "task.js").read_text()
    poll = script[script.index("async function poll(s)") :]
    assert "response.status === 409" in poll and "superseded(s)" in poll
    superseded = script[script.index("function superseded(s)") :]
    assert "finalPanel(s)" in superseded[: superseded.index("\n  }\n")]


# The command panel (ui-refinement.md#command-progress, #output).


def test_a_running_command_is_its_task_panel(client, workspace, desc, monkeypatch, tmp_path):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("FAKE_GATE", str(gate))
    form = {"action": "build", "fabric": "clos", "site": "s1"}
    started = client.post(f"/labs/{lab_id}/run", data=form)
    try:
        run = lab_runner(client.app).get(lab_id)
        assert run is not None
        deadline = time.monotonic() + 10
        while not run.output() and time.monotonic() < deadline:
            time.sleep(0.02)
        for body in (started.text, client.get(f"/partials/labs/{lab_id}/run").text):
            (panel,) = parse(body).find_all(role="region")
            assert panel.name == "Build clos@s1"
            assert panel.find_all(text="Running")
            bar = panel.find(role="progressbar")
            assert "aria-valuenow" not in bar.attrs  # indeterminate: no value
            assert panel.attrs["data-progress-url"] == (
                f"/partials/labs/{lab_id}/run/progress?run={run.id}"
            )
            # Its end redraws #command-output's content and refreshes the lab's buttons.
            assert panel.attrs["data-final-url"] == f"/partials/labs/{lab_id}/run"
            assert panel.attrs["data-final-target"] == "#command-output"
            assert panel.attrs["data-done-event"] == "lab-changed"
            # Hidden until its summary cannot be had; the title can take focus from script.
            note = next(n for n in panel.iter() if "data-task-note" in n.attrs)
            assert "hidden" in note.attrs
            assert note.raw_text == "Couldn't load the summary. Reload the page to see it."
            assert panel.find(role="heading").attrs["tabindex"] == "-1"
        # The output so far and the position just after it: a second tab or a reload
        # polls from there, so nothing is shown twice.
        text, position, _ = run.output_since(0)
        assert int(panel.attrs["data-position"]) == position == run.end_position()
        well = next(n for n in panel.find_all(tag="pre") if n.name == "Output")
        assert well.text == " ".join(text.split())
        # The step line is the last non-empty output line.
        assert panel.find(tag="p", text=run.activity())
    finally:
        gate.write_text("")
    finished(client, lab_id)


def test_the_command_line_sits_in_the_wells_header_with_copy(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    client.post(f"/labs/{lab_id}/run", data={"action": "build", "fabric": "clos", "site": "s1"})
    run = finished(client, lab_id)
    (panel,) = parse(client.get(f"/partials/labs/{lab_id}/run").text).find_all(role="region")
    well = next(n for n in panel.find_all(tag="pre") if n.name == "Output").parent
    header = next(c for c in well.children if isinstance(c, Node))  # before the output
    line = "fabricgym " + shlex.join(run.argv)
    assert header.find(tag="code").raw_text == line  # folded away: a finished run's summary
    copy = header.find(tag="button", name="Copy Command")
    assert copy.attrs["data-copy-text"] == line
    for name in ("Copy", "Wrap", "Follow"):  # the output's own tools beside it
        header.find(tag="button", name=name)


def test_a_failed_command_reads_failed_and_its_exit(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_EXIT", "2")
    client.post(f"/labs/{lab_id}/run", data={"action": "build", "fabric": "clos", "site": "s1"})
    finished(client, lab_id)
    (panel,) = parse(client.get(f"/partials/labs/{lab_id}/run").text).find_all(role="region")
    assert panel.attrs["data-state"] == "failed"
    failed = panel.find(text="Failed")
    assert "exit 2" in failed.parent.text


def test_no_command_yet_draws_no_panel(client, workspace, desc):
    # When nothing has run the panel is not drawn (ui-refinement.md#lab-page).
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    body = client.get(f"/partials/labs/{lab_id}/run").text
    assert body.strip() == ""
    assert "No command has run" not in client.get(f"/labs/{lab_id}").text


def test_every_run_button_fills_the_output_target(client, workspace, desc):
    # The partial is #command-output's content, so every request for it swaps innerHTML.
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    page = client.get(f"/labs/{lab_id}").text
    target = parse(page).by_id("command-output")
    assert target.attrs["hx-swap"] == "innerHTML"
    posts = [n for n in parse(page).iter() if n.attrs.get("hx-target") == "#command-output"]
    assert posts and all(n.attrs.get("hx-swap") == "innerHTML" for n in posts)
    vals = {"action": "deploy", "fabric": "clos", "site": "s1"}
    dialog = client.post(f"/labs/{lab_id}/confirm", data=vals).text
    assert button(dialog, "deploy").attrs["hx-swap"] == "innerHTML"


def _script(name: str) -> str:
    return (Path(__file__).parents[2] / "fabricgym_studio" / "static" / name).read_text()


def _function(script: str, signature: str) -> str:
    body = script[script.index(signature) :]
    return body[: body.index("\n  }\n")]


def test_task_js_fires_the_panels_done_event_once_when_it_ends():
    # A command panel refreshes the lab (its buttons) when its run ends, is replaced or is
    # lost (a restart mid-run: 404), and only once.
    script = _script("task.js")
    once = _function(script, "function done(s)")
    assert "doneEvent" in once and "s.doneFired" in once
    for fn in ("async function finish(s", "function superseded(s)", "function lost(s"):
        assert "done(s);" in _function(script, fn), fn


def test_task_js_keeps_an_ended_state_when_its_summary_cannot_be_fetched():
    # An ended task keeps the server's end state and shows the note; only a replaced one,
    # which never ended in this panel, is lost.
    final = _function(_script("task.js"), "async function finalPanel(s)")
    assert "response.ok" in final and final.count("unavailable(") == 2  # non-OK, and a throw
    unavailable = final[final.index("const unavailable") : final.index("\n    };\n")]
    assert "ENDED.has(s.state)" in unavailable and "[data-task-note]" in unavailable
    assert unavailable.index("[data-task-note]") < unavailable.index("lost(s,")
    assert "announce(" not in unavailable


def test_task_js_puts_focus_back_and_says_the_final_announcement():
    script = _script("task.js")
    # A finished panel folds its output in place before its redraw: focus inside it moves
    # to the toggle first, or it would fall to the page and the redraw could not restore it.
    fold = script[script.index('if (doc.state === "finished")') :]
    fold = fold[: fold.index("} else {")]
    assert "contains(document.activeElement)" in fold and "s.toggle.focus(" in fold
    final = _function(script, "async function finalPanel(s)")
    assert "refocus(fresh, key)" in final and "document.activeElement" in final
    assert "[data-task-announce]" in final and "announce(say.dataset.taskAnnounce)" in final


def test_task_js_copy_takes_a_buttons_own_text():
    # Copy Command copies its command line; the output's Copy, the output so far.
    assert "copyText" in _script("task.js")


def test_lab_js_no_longer_restores_the_output_scroll():
    script = _script("lab.js")
    assert "command-output" not in script and "outputAtEnd" not in script
    assert "showModal" in script and "data-close-dialog" in script


# -- the other waits (ui-refinement.md#other-waits) --------------------------------------

HX = {"HX-Request": "true"}


def _form_of(node: Node) -> Node:
    form = node.parent
    while form is not None and form.tag != "form":
        form = form.parent
    assert form is not None, "not in a form"
    return form


def test_cleanup_waits_in_a_skeleton_dialog(client, workspace, desc):
    """Past 300 ms of a cleanup's confirm, static/lab.js opens this dialog at once and the
    real one replaces it when the plan lands: the band and Cancel's focus are the real
    dialog's, the plan a skeleton."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    doc = parse(client.get(f"/labs/{lab_id}").text)
    template = doc.by_id("cleanup-skeleton")
    assert template is not None and template.tag == "template"
    (dialog,) = [n for n in template.iter() if n.tag == "dialog"]
    assert "dialog-lg" in dialog.attrs["class"].split()  # the real one's width
    assert dialog.by_id(dialog.attrs["aria-labelledby"]).raw_text == (
        "Cleanup: this tears down the lab"
    )
    assert dialog.attrs["data-effect"] == "tears-down"
    assert [n for n in dialog.iter() if n.attrs.get("aria-busy") == "true"]  # the plan
    (cancel,) = [n for n in dialog.iter() if n.tag == "button"]  # nothing to confirm yet
    assert cancel.name == "Cancel"
    assert "autofocus" in cancel.attrs and "data-close-dialog" in cancel.attrs


def test_no_cleanup_skeleton_where_no_cleanup_is_offered(make_client, client, workspace, desc):
    assert parse(client.get("/labs/workspace").text).by_id("cleanup-skeleton") is not None
    read_only = make_client(host="0.0.0.0", lab_command=FAKE)
    assert parse(read_only.get("/labs/workspace").text).by_id("cleanup-skeleton") is None


def test_move_to_workspace_posts_in_place_and_plainly(client, workspace, desc):
    lab_id, _root = new_lab(workspace, desc, {"credentials:name=c2": "two\n"})
    doc = parse(client.get(f"/labs/{lab_id}").text)
    form = _form_of(doc.find(role="button", name="Move to Workspace"))
    assert form.attrs["method"] == "post" and form.attrs["action"] == f"/labs/{lab_id}/move"
    assert form.attrs["hx-post"] == f"/labs/{lab_id}/move"
    assert form.attrs["hx-swap"] == "innerHTML"
    slot = doc.by_id(form.attrs["hx-target"].removeprefix("#"))
    assert slot is not None and slot.tag == "div" and slot.text == ""


def test_move_to_workspace_in_place_toasts_and_refreshes_the_lab(client, workspace, desc):
    lab_id, root = new_lab(workspace, desc, {"credentials:name=c2": "two\n"})
    free = rel(desc, "credentials", name="c2")
    response = client.post(f"/labs/{lab_id}/move", data={"path": free}, headers=HX)
    assert response.status_code == 200
    trigger = json.loads(response.headers["HX-Trigger"])
    assert trigger["toast"] == {"tone": "success", "text": f"Moved {free} to the Workspace lab"}
    assert "lab-changed" in trigger  # #lab-body refreshes itself on it
    assert parse(response.text).text == ""  # clears a refusal shown before
    assert not (root / desc.lab_dir_subdir / free).exists()
    assert (workspace / desc.lab_dir_subdir / free).read_text() == "two\n"


def test_move_refusal_in_place_is_a_danger_banner_not_a_toast(client, workspace, desc):
    lab_id, root = new_lab(workspace, desc, {"credentials:name=c1": "mine\n"})
    taken = rel(desc, "credentials", name="c1")
    (workspace / desc.lab_dir_subdir / taken).parent.mkdir(parents=True)
    (workspace / desc.lab_dir_subdir / taken).write_text("theirs\n")
    response = client.post(f"/labs/{lab_id}/move", data={"path": taken}, headers=HX)
    assert response.status_code == 409
    assert "HX-Trigger" not in response.headers
    doc = parse(response.text)
    assert doc.find_all(tag="main") == [] and doc.find_all(tag="html") == []  # in place
    (alert,) = doc.find_all(role="alert")
    assert f"the Workspace lab already has {taken}" in alert.text
    assert (root / desc.lab_dir_subdir / taken).read_text() == "mine\n"
    # A refusal before the file is looked at is in place too.
    response = client.post(f"/labs/{lab_id}/move", data={"path": "../x"}, headers=HX)
    assert response.status_code == 403
    doc = parse(response.text)
    assert doc.find_all(tag="main") == []
    assert "is not a file of this lab" in doc.find(role="alert").text


def test_move_for_a_lab_no_longer_listed_answers_in_place(client, workspace, desc):
    """A lab removed since the page was drawn: posted by htmx, the 404 is a danger banner
    swapped into #move-result, not the whole not-found page nested in the lab's page."""
    response = client.post("/labs/gone/move", data={"path": "x"}, headers=HX)
    assert response.status_code == 404
    doc = parse(response.text)
    assert doc.find_all(tag="main") == [] and doc.find_all(tag="html") == []
    assert "no lab 'gone' is listed" in doc.find(role="alert").text


def test_move_for_a_lab_no_longer_listed_posted_plainly_is_the_not_found_page(
    client, workspace, desc
):
    response = client.post("/labs/gone/move", data={"path": "x"})
    assert response.status_code == 404
    doc = parse(response.text)
    assert doc.find_all(tag="main")  # the whole page, as before
    assert "no lab 'gone' is listed" in doc.text


def test_after_a_move_focus_has_somewhere_to_land(client, workspace, desc):
    """A successful Move redraws the page without its row, so static/lab.js moves focus to
    the next row's Move, else the section's heading, else the page title: both headings
    take focus from the script (tabindex -1) and not from Tab."""
    lab_id, _root = new_lab(workspace, desc, {"credentials:name=c2": "two\n"})
    doc = parse(client.get(f"/labs/{lab_id}").text)
    share = doc.by_id("share-heading")  # static/lab.js finds it by this id
    assert share is not None and share.text == "Share with Other Labs (1)"
    assert share.attrs.get("tabindex") == "-1"
    (title,) = doc.find_all(tag="h1")
    assert title.attrs.get("tabindex") == "-1"


# -- the Files section (ui-refinement.md#lab-page, Files) ---------------------------------

FILES_COLUMNS = ["File", "Kind", "Note"]


def _loose_lab(workspace, desc):
    """A lab with a file in each of the four lists: an unpaired spec, an unlinked deployed
    file (and a destroyed one), a file of no kind, and written files to share."""
    lab_id, root = new_lab(
        workspace,
        desc,
        {
            **PIPELINE,
            "fabric-spec:fabric=leafspine": "fabric: leafspine\n",
            "deployed-topology:fabric=gone,site=s1": deployed_yaml("gone"),
            "deployed-topology:fabric=old,site=s1": deployed_yaml("old").replace(
                "state: deployed", "state: destroyed"
            ),
        },
    )
    (root / desc.lab_dir_subdir / "notes.txt").write_text("x\n")
    return lab_id, root


def _files_groups(page: str | Node) -> dict[str, tuple[Node, Node]]:
    """The Files section's lists: {sub-heading text: (heading, table)}, in page order. Each
    list is a region named by its sub-heading."""
    doc = parse(page) if isinstance(page, str) else page
    doc.find(role="heading", name="Files")
    out = {}
    for heading in doc.find_all(role="heading"):
        if heading.tag != "h3" or heading.parent is None:
            continue
        group = heading.parent
        while group is not None and group.attrs.get("aria-labelledby") != heading.attrs.get("id"):
            group = group.parent
        tables = group.find_all(tag="table") if group is not None else []
        if not tables:
            continue  # a pipeline card, also named by its heading
        (table,) = tables
        out[heading.text] = (heading, table)
    return out


def _headers(table: Node) -> list[str]:
    head = next(n for n in table.iter() if n.tag == "thead")
    return [c.text or c.name for c in head.iter() if c.tag == "th"]


def test_the_files_section_is_one_table_per_list_with_its_count(client, workspace, desc):
    lab_id, _ = _loose_lab(workspace, desc)
    page = client.get(f"/labs/{lab_id}").text
    doc = parse(page)
    (files,) = doc.find_all(role="heading", name="Files")
    assert files.tag == "h2"
    for old in ("Not in a Pipeline", "Deployed Files Not Linked", "Other Files"):
        assert doc.find_all(role="heading", name=old) == []  # a sub-heading now, with a count
    assert [n for n in doc.find_all(tag="ul") if "files" in n.attrs.get("class", "")] == []
    groups = _files_groups(doc)
    share_title = list(groups)[-1]
    assert list(groups) == [
        "Not in a Pipeline (1)",
        "Deployed Files Not Linked (2)",
        "Other Files (1)",
        share_title,
    ]
    assert share_title == f"Share with Other Labs ({len(table_rows(groups[share_title][1]))})"
    flat = list(doc.iter())
    assert all(flat.index(files) < flat.index(h) for h, _ in groups.values())
    for title, (_heading, table) in groups.items():
        assert "table-dense" in table.attrs["class"].split(), title
        # One set of columns in every table, so they line up: an Action column in each, as
        # some row on the page has an action (empty where its list has none).
        assert _headers(table) == [*FILES_COLUMNS, "Action"], title
        for row in table_rows(table):
            assert "actions" in row["Action"].attrs.get("class", "").split()
            if not title.startswith(("Deployed", "Share")):
                assert row["Action"].text == ""

    (unpaired,) = table_rows(groups["Not in a Pipeline (1)"][1])
    assert unpaired["File"].text == rel(desc, "fabric-spec", fabric="leafspine")
    assert unpaired["Kind"].text == "Fabric spec"

    unlinked = {r["File"].text: r for r in table_rows(groups["Deployed Files Not Linked (2)"][1])}
    gone = unlinked[rel(desc, "deployed-topology", fabric="gone", site="s1")]
    assert gone["Kind"].text == "Deployed topology"
    assert gone["Note"].text  # its reason
    assert gone["Action"].find(role="button", name="Cleanup: tears down the lab")
    old = unlinked[rel(desc, "deployed-topology", fabric="old", site="s1")]
    assert "destroyed" in old["Note"].text
    assert old["Action"].find_all(role="button") == []  # nothing to clean up

    (other,) = table_rows(groups["Other Files (1)"][1])
    assert other["File"].text == "notes.txt"
    assert other["Kind"].text == "Other"  # P5: words, as every kind is
    # A note that would say the same on every row is said once, under the list's heading.
    assert other["Note"].text == ""
    assert _list_note(groups["Other Files (1)"][0]) == (
        "These match no kind the installation describes."
    )

    heading, share = groups[share_title]
    assert heading.attrs["id"] == "share-heading" and heading.attrs.get("tabindex") == "-1"
    rows = table_rows(share)
    assert rel(desc, "credentials", name="c1") in [r["File"].text for r in rows]
    assert (
        _list_note(heading) == "Move to Workspace moves a file to the Workspace lab, for every lab."
    )
    for row in rows:
        assert row["Note"].text == ""
        move = row["Action"].find(role="button", name="Move to Workspace")
        assert "btn-sm" in move.attrs["class"].split()
        form = _form_of(move)
        assert form.attrs["hx-post"] == f"/labs/{lab_id}/move"
        assert form.attrs["hx-target"] == "#move-result"
    # The refusal's slot sits with the list, between its heading and its table.
    slot = doc.by_id("move-result")
    assert slot is not None
    assert flat.index(heading) < flat.index(slot) < flat.index(share)


def test_a_plugin_file_not_in_a_pipeline_names_its_plugin(
    make_client, workspace, desc, monkeypatch
):
    lab_id, root = new_lab(workspace, desc, {"site:site=s9": "name: s9\nplugins:\n  good: {}\n"})
    extra = root / desc.lab_dir_subdir / "plugin-notes.yaml"
    extra.write_text("a: 1\n")

    def good(site_path, block):
        files = [
            {
                "path": str(extra),
                "kind": "good-notes",
                "label": "Notes",
                "origin": "authored",
                "schema": None,
            }
        ]
        return {"format": 1, "files": files, "block_schema": None}

    monkeypatch.setattr(
        "fabricgym_studio.lab_page_routes.discover_hooks", lambda: ({"good": good}, [])
    )
    page = make_client(lab_command=FAKE).get(f"/labs/{lab_id}").text
    groups = _files_groups(page)
    title = next(k for k in groups if k.startswith("Not in a Pipeline"))
    rows = {r["File"].text: r for r in table_rows(groups[title][1])}
    assert rows["Notes"]["Note"].text == "plugin good"
    assert rows["Notes"]["Kind"].text == "Good notes"


def test_empty_lists_are_left_out_and_with_none_the_files_section_too(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    groups = _files_groups(client.get(f"/labs/{lab_id}").text)
    assert [k.split(" (")[0] for k in groups] == ["Share with Other Labs"]
    empty_id, _ = new_lab(workspace, desc, {}, name="empty")
    doc = parse(client.get(f"/labs/{empty_id}").text)
    assert doc.find_all(role="heading", name="Files") == []
    assert doc.find_all(tag="table") == []


def test_a_read_only_studio_offers_no_file_actions(make_client, workspace, desc):
    lab_id, _ = _loose_lab(workspace, desc)
    page = make_client(host="0.0.0.0", lab_command=FAKE).get(f"/labs/{lab_id}").text
    groups = _files_groups(page)
    assert [k.split(" (")[0] for k in groups] == [
        "Not in a Pipeline",
        "Deployed Files Not Linked",
        "Other Files",
    ]
    for _heading, table in groups.values():
        assert _headers(table) == FILES_COLUMNS
        assert table.find_all(role="button") == []
    assert "Move to Workspace" not in page and parse(page).by_id("move-result") is None


def _list_note(heading: Node) -> str:
    """The one muted line under a Files list's heading, said once for all its rows."""
    section = heading.parent
    while section.tag != "section":
        section = section.parent
    (note,) = [
        n for n in section.iter() if n.tag == "p" and "list-note" in n.attrs.get("class", "")
    ]
    return note.text


def test_the_workspace_lab_has_the_header_its_meta_text_and_one_files_table(
    client, workspace, desc
):
    sub = desc.lab_dir_subdir
    shipped = sorted(p for p in desc.shipped if p.startswith(sub + "/"))[-1]
    for path in (shipped, f"{sub}/{rel(desc, 'credentials', name='c1')}"):
        (workspace / path).parent.mkdir(parents=True, exist_ok=True)
        (workspace / path).write_text("a: 1\n")
    page = client.get("/labs/workspace").text
    doc = parse(page)
    header = _header(page)
    assert header.find(tag="h1").text == "Workspace"
    meta = next(n for n in header.iter() if "page-meta" in n.attrs.get("class", "").split())
    assert meta.text.startswith(
        "The Workspace lab holds what FabricGym ships and the setup labs share"
    )
    said = [p for p in doc.find_all(tag="p") if "the setup labs share" in p.text]
    assert len(said) == 1 and "page-meta" in said[0].attrs["class"]  # no paragraph besides
    assert meta.find(role="button", name="Copy Path")  # its root, last
    # The root is led in, so the path does not read as the paragraph's last word.
    assert meta.text.endswith(f"or it can be put here by hand. Root: {workspace}")
    (lead,) = [n for n in meta.iter() if n.text == "Root:"]
    (source,) = [n for n in meta.iter() if "data-copy-source" in n.attrs]
    assert source.raw_text == str(workspace)
    flat = list(meta.iter())
    assert flat.index(lead) < flat.index(source)
    (files,) = doc.find_all(role="heading", name="Files")
    (table,) = doc.find(role="region", name="Files").find_all(tag="table")
    assert _headers(table) == FILES_COLUMNS
    rows = {r["File"].text: r for r in table_rows(table)}
    shipped_row = rows[shipped.removeprefix(sub + "/")]
    assert shipped_row["Note"].find_all(text="shipped")
    # Its tip is the file page's shipped note, word for word (sentence case, the command in
    # code, no Markdown backticks).
    (host,) = [n for n in shipped_row["Note"].iter() if "aria-describedby" in n.attrs]
    assert host.description == SHIPPED_NOTE.striptags()
    tip = host.by_id(host.attrs["aria-describedby"])
    assert [c.raw_text for c in tip.iter() if c.tag == "code"] == ["fabricgym setup"]
    assert rows[rel(desc, "credentials", name="c1")]["Note"].text == ""
    assert rows[rel(desc, "credentials", name="c1")]["Kind"].text == "Credentials"
    for gone in ("Create", "Not in a Pipeline", "Share with Other Labs"):
        assert doc.find_all(role="heading", name=gone) == []
    assert table.find_all(role="button") == []


def test_the_workspace_tears_down_a_deployed_fabric_whose_file_is_gone(client, workspace, desc):
    """A deployed file belongs in a lab: it is listed under Pipelines, its Cleanup with it."""
    sub = desc.lab_dir_subdir
    gone = f"{sub}/{rel(desc, 'deployed-topology', fabric='gone', site='s1')}"
    (workspace / gone).parent.mkdir(parents=True, exist_ok=True)
    (workspace / gone).write_text(deployed_yaml("gone"))
    doc = parse(client.get("/labs/workspace").text)
    (table,) = doc.find(role="region", name="Pipelines").find_all(tag="table")
    assert _headers(table) == [*FILES_COLUMNS, "Action"]
    rows = {r["File"].text: r for r in table_rows(table)}
    row = rows[rel(desc, "deployed-topology", fabric="gone", site="s1")]
    assert row["Action"].find(role="button", name="Cleanup: tears down the lab")


# -- the page header and the task panel's place (ui-refinement.md#lab-page) ---------------


def _header(page: str) -> Node:
    (header,) = [n for n in parse(page).iter() if "page-header" in n.attrs.get("class", "").split()]
    return header


def _inside(node: Node, ancestor: Node) -> bool:
    return node in list(ancestor.iter())


def test_the_header_badge_is_a_skeleton_until_the_status_partial_fills_it(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    page = client.get(f"/labs/{lab_id}").text
    header = _header(page)
    summary = header.by_id("lab-summary")  # in the header's title row
    assert summary is not None and _inside(summary, header)
    assert [n for n in summary.iter() if n.attrs.get("aria-busy") == "true"]  # a skeleton
    # The status partial is fetched from #lab-body, so every lab-changed redraw re-checks,
    # and it swaps nothing in place: its badges go out of band.
    body = parse(page).by_id("lab-body")
    (loader,) = [
        n for n in body.iter() if n.attrs.get("hx-get") == f"/partials/labs/{lab_id}/status"
    ]
    assert loader.attrs["hx-trigger"] == "load" and loader.attrs["hx-swap"] == "none"


@pytest.mark.parametrize(
    ("rows", "exit_code", "words", "tone"),
    [
        (
            '[{"label": "clos@s1", "status": "stale", "reason": null}]',
            "0",
            "1 out of date",
            "warning",
        ),
        (
            '[{"label": "clos@s1", "status": "current", "reason": null}]',
            "0",
            "Up to date",
            "success",
        ),
        ("no status for you", "1", "Check failed", "danger"),
    ],
)
def test_the_header_badge_summarises_the_pipelines(
    client, workspace, desc, monkeypatch, rows, exit_code, words, tone
):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", rows)
    monkeypatch.setenv("FAKE_EXIT", exit_code)
    body = parse(client.get(f"/partials/labs/{lab_id}/status").text)
    summary = body.by_id("lab-summary")
    assert summary.attrs["hx-swap-oob"] == "true"
    badge = next(n for n in summary.iter() if "badge" in n.attrs.get("class", "").split())
    assert badge.text == words and f"badge-{tone}" in badge.attrs["class"]


def test_the_root_path_has_a_quiet_copy_button(client, workspace, desc):
    lab_id, root = new_lab(workspace, desc, PIPELINE)
    header = _header(client.get(f"/labs/{lab_id}").text)
    meta = next(n for n in header.iter() if "page-meta" in n.attrs.get("class", "").split())
    assert meta.find(tag="code").raw_text == str(root)
    copy = meta.find(role="button", name="Copy Path")
    assert {"btn-quiet", "btn-icon-only"} <= set(copy.attrs["class"].split())
    assert "data-copy" in copy.attrs
    host = copy.parent
    while "data-copy-host" not in host.attrs:
        host = host.parent
    source = next(n for n in host.iter() if "data-copy-source" in n.attrs)
    assert source.raw_text == str(root)
    copied = next(n for n in host.iter() if "data-copied" in n.attrs)
    assert copied.hidden and copied.raw_text == "Copied"
    assert next(n for n in host.iter() if "data-copy-failed" in n.attrs).hidden


def test_app_js_copies_a_copy_hosts_source_and_says_copied():
    script = _script("app.js")
    handler = script[script.index('closest("[data-copy]")') :]
    handler = handler[: handler.index("\n});\n")]
    assert '"[data-copy-host]"' in handler and "[data-copy-source]" in handler
    assert "[data-copied]" in handler and "[data-copy-failed]" in handler
    assert "navigator.clipboard" in handler and 'execCommand("copy")' in handler


def test_banners_sit_under_the_header_plugin_warnings_too(
    make_client, workspace, desc, monkeypatch
):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setattr(
        "fabricgym_studio.lab_page_routes.discover_hooks",
        lambda: ({}, ["plugin gone: could not be loaded (x)"]),
    )
    monkeypatch.setattr(
        "fabricgym_studio.lab_routes.version_warning", lambda d: "core is newer than studio"
    )
    page = make_client(lab_command=FAKE, host="0.0.0.0").get(f"/labs/{lab_id}").text
    header = _header(page)
    banners = [n for n in header.iter() if "banner" in n.attrs.get("class", "").split()]
    texts = [b.text for b in banners]
    assert any("core is newer than studio" in t for t in texts)
    assert any("read-only" in t for t in texts)
    assert any("plugin gone: could not be loaded" in t for t in texts)
    # Up from the page's foot: no Plugin Warnings section.
    assert not parse(page).find_all(role="heading", name="Plugin Warnings")


def test_a_lab_problem_is_a_banner_under_the_header(client, workspace, desc):
    lab_id, root = new_lab(workspace, desc, PIPELINE)
    import shutil

    shutil.rmtree(root / desc.lab_dir_subdir)
    header = _header(client.get(f"/labs/{lab_id}").text)
    (alert,) = [n for n in header.iter() if n.role == "alert"]
    assert "subdirectory" in alert.text


def test_the_task_panel_is_under_the_header_and_sticks_only_while_running(
    client, workspace, desc, monkeypatch, tmp_path
):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    doc = parse(client.get(f"/labs/{lab_id}").text)
    output = doc.by_id("command-output")
    # Its own element is the sticky one (a wrapper as tall as the panel could not stick),
    # straight under the header, before the page's body.
    assert "data-sticky-host" in output.attrs
    siblings = [c for c in output.parent.children if isinstance(c, Node)]
    at = siblings.index(output)
    assert siblings[at - 1].tag == "header" and siblings[at + 1].attrs.get("id") == "lab-body"
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("FAKE_GATE", str(gate))
    form = {"action": "build", "fabric": "clos", "site": "s1"}
    started = client.post(f"/labs/{lab_id}/run", data=form)
    try:
        for body in (started.text, client.get(f"/partials/labs/{lab_id}/run").text):
            (panel,) = parse(body).find_all(role="region")
            assert "is-sticky" in panel.attrs["class"].split()
            assert panel.attrs["data-final-target"] == "#command-output"
    finally:
        gate.write_text("")
    finished(client, lab_id)
    (panel,) = parse(client.get(f"/partials/labs/{lab_id}/run").text).find_all(role="region")
    assert "is-sticky" not in panel.attrs["class"].split()


def _css() -> str:
    return _script("app.css")


def test_the_sticky_host_sticks_under_the_top_bar_while_its_panel_runs():
    css = _css()
    rule = next(
        line
        for line in css.splitlines()
        if line.startswith('[data-sticky-host]:has(> .task-panel.is-sticky[data-state="running"])')
        and "{" in line
    )
    assert "position: sticky" in rule and "top: var(--topbar)" in rule and "z-index" in rule
    # The floating shadow is the panel's (the box the user sees), and its well is capped.
    assert '.task-panel.is-sticky[data-state="running"] { ' in css
    assert "box-shadow: var(--shadow-floating)" in css
    tokens = _script("tokens.css")
    cap = next(line for line in tokens.splitlines() if "--size-task-output-sticky:" in line)
    assert "vh" in cap  # a fraction of the window's height
    # Nothing drawn when nothing has run: the empty host takes no place in the stack.
    assert "#command-output:not(:has(*))" in css or ".command-output:not(:has(*))" in css


def test_lab_js_restores_focus_after_the_lab_body_redraw():
    script = _script("lab.js")
    before = script[script.index("// Focus across the lab-changed redraw") :]
    assert "htmx:beforeSwap" in before and "document.activeElement" in before
    assert "dataset.action" in before and 'closest("section.pipeline")' in before
    assert "htmx:afterSettle" in before and ".card-title" in before


def test_lab_js_keeps_the_page_when_the_redraw_fails():
    script = _script("lab.js")
    guard = script[script.index("// A failed redraw") :]
    guard = guard[: guard.index("\n});\n")]
    assert "shouldSwap = false" in guard and 'getElementById("lab-body")' in guard
    assert "status >= 500" in guard or "status >= 400" in guard
    after = script[script.index("// A failed redraw") :]
    assert 'setFailure("error")' in after


def test_pipeline_headings_take_focus_from_the_script(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    doc = parse(client.get(f"/labs/{lab_id}").text)
    sections = [
        n
        for n in doc.iter()
        if n.tag == "section" and "pipeline" in n.attrs.get("class", "").split()
    ]
    assert sections
    for section in sections:
        heading = section.find(tag="h3")
        assert heading.attrs.get("tabindex") == "-1"


def test_task_js_never_cuts_a_surrogate_pair():
    cap = _function(_script("task.js"), "function capOutput(s)")
    assert "0xd800" in cap.lower() and "0xdbff" in cap.lower()


def test_output_cap_is_documented_in_utf16_code_units():
    from fabricgym_studio import tasks

    doc = " ".join((tasks.TaskView.__doc__ or "").split())
    assert "UTF-16 code units, bounded by the server's byte buffer" in doc
    assert "UTF-16 code units" in _script("task.js")


# Pipelines as vertical stages (ui-refinement.md#lab-page, Pipelines).


def pipeline_regions(page: str) -> list[Node]:
    """Each pipeline: a region named after it."""
    return [
        n
        for n in parse(page).find_all(role="region")
        if "pipeline" in n.attrs.get("class", "").split()
    ]


def stages(region: Node) -> dict[str, Node]:
    """A pipeline's stages, by name: the items of its one list."""
    (ol,) = [n for n in region.find_all(role="list") if n.tag == "ol"]
    items = [c for c in ol.children if isinstance(c, Node) and c.role == "listitem"]
    return {li.name: li for li in items}


def in_stage(li: Node, action: str) -> list[Node]:
    return [n for n in li.find_all(role="button") if n.attrs.get("data-action") == action]


def test_each_pipeline_is_a_region_of_three_named_stages(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    page = client.get(f"/labs/{lab_id}").text
    (region,) = pipeline_regions(page)
    assert region.name == "clos@s1"
    assert list(stages(region)) == ["Inputs", "Bound", "Deployed"]
    for name, li in stages(region).items():
        assert li.find(role="heading").text == name
    # The header row: the name, and the badge beside it (not in the heading).
    assert region.find(role="heading", name="clos@s1").attrs["tabindex"] == "-1"
    assert '<svg class="arrow' not in page and 'class="chart' not in page


def test_each_stage_offers_the_command_that_produces_it(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    s = stages(region)
    for name, action in (("Inputs", "discover"), ("Bound", "build"), ("Deployed", "deploy")):
        assert len(in_stage(s[name], action)) == 1, (name, action)
    assert len(in_stage(s["Deployed"], "cleanup")) == 1
    assert not in_stage(s["Inputs"], "build") and not in_stage(s["Bound"], "deploy")
    # The inputs: the spec, the site and the discovered file.
    names = [a.text for a in s["Inputs"].find_all(role="link")]
    assert names == [
        rel(desc, "fabric-spec", fabric="clos"),
        rel(desc, "site", site="s1"),
        rel(desc, "site-discovered", site="s1"),
    ]
    # The files it uses, and their label, in the footer row.
    footer = region.find(tag="footer")
    assert footer.text.startswith("Uses")
    assert footer.find(role="link").text == rel(desc, "credentials", name="c1")


def test_a_long_file_name_is_cut_with_its_full_text_on_hover_and_focus(client, workspace, desc):
    long = "x" * 120
    files = {**PIPELINE, f"fabric-spec:fabric={long}": "fabric: x\n"}
    files[f"bound-topology:fabric={long},site=s1"] = bound_yaml(long)
    lab_id, _ = new_lab(workspace, desc, files)
    page = client.get(f"/labs/{lab_id}").text
    region = next(r for r in pipeline_regions(page) if r.name == f"{long}@s1")
    bound = rel(desc, "bound-topology", fabric=long, site="s1")
    link = stages(region)["Bound"].find(role="link", name=bound)
    host = link.parent
    assert "truncate-host" in host.attrs["class"].split()
    (tip,) = [c for c in host.children if isinstance(c, Node) and "tip" in c.attrs.get("class", "")]
    assert tip.raw_text == bound  # drawn on hover and on the link's focus, not read twice


def test_missing_files_say_so_and_their_commands_are_still_offered(client, workspace, desc):
    files = {
        k: v
        for k, v in PIPELINE.items()
        if not k.startswith(("site-discovered", "bound", "deployed"))
    }
    files["bound-topology:fabric=clos,site=s1"] = bound_yaml()
    lab_id, _ = new_lab(workspace, desc, files)
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    s = stages(region)
    assert "not discovered yet" in s["Inputs"].text and in_stage(s["Inputs"], "discover")
    assert "not deployed" in s["Deployed"].text and in_stage(s["Deployed"], "deploy")
    assert not in_stage(s["Deployed"], "cleanup")


def test_several_deployed_files_each_have_a_cleanup_and_deploy_is_on_the_first_line(
    client, workspace, desc, tmp_path
):
    probe = tmp_path / "probe.yaml"
    probe.write_text(bound_yaml())
    h = BoundTopology.load_yaml(probe).content_hash()
    files = dict(PIPELINE)
    for name in ("clos-b", "clos-c", "clos-d"):
        files[f"deployed-topology:fabric={name},site=s1"] = deployed_yaml(name, bound_hash=h)
    lab_id, _ = new_lab(workspace, desc, files)
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    deployed = stages(region)["Deployed"]
    lines = [n for n in deployed.iter() if "stage-line" in n.attrs.get("class", "").split()]
    assert len(lines) == 4
    for line in lines:  # one file per line, its own Cleanup on it
        assert len(line.find_all(role="link")) == 1
        assert len(in_stage(line, "cleanup")) == 1
    assert len(in_stage(lines[0], "deploy")) == 1
    assert not any(in_stage(line, "deploy") for line in lines[1:])
    cleanups = {vals_of(b)["fabric"] for b in in_stage(deployed, "cleanup")}
    assert cleanups == {"clos", "clos-b", "clos-c", "clos-d"}


def _stale_bound(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    rows = [{"label": "clos@s1", "status": "stale", "reason": None}]
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", json.dumps(rows))
    page = client.get(f"/labs/{lab_id}").text
    body = parse(client.get(f"/partials/labs/{lab_id}/status").text)
    return page, body


def oob_marks(body: Node) -> dict[str, Node]:
    return {n.attrs["id"]: n for n in body.iter() if n.attrs.get("hx-swap-oob") == "true"}


def test_a_stale_bound_file_is_out_of_date_with_its_reason_beside_it(
    client, workspace, desc, monkeypatch
):
    page, body = _stale_bound(client, workspace, desc, monkeypatch)
    (region,) = pipeline_regions(page)
    s = stages(region)
    marks = oob_marks(body)
    # The header's badge: a "Checking" placeholder, made "Out of date".
    header = [
        m
        for i, m in marks.items()
        if region.by_id(i) is not None and region.by_id(i).text == "Checking"
    ]
    assert [m.text for m in header] == ["Out of date"]
    # The Bound stage's note, beside its file: the reason in words, and marked stale (its
    # rail dot is drawn from that mark).
    in_bound = [m for i, m in marks.items() if i in {n.attrs.get("id") for n in s["Bound"].iter()}]
    notes = [m for m in in_bound if "stage-note" in m.attrs.get("class", "").split()]
    (note,) = notes
    # Beside it, the stage's Preview slot gets its button (test_status_offers_preview_...), and
    # its Build is drawn again with the check's answer.
    assert [m.attrs["class"] for m in in_bound if m is not note] == ["preview-slot", "build-slot"]
    assert note.text == "The spec changed since this was built"
    assert "data-stale" in note.attrs
    placeholder = s["Bound"].by_id(note.attrs["id"])
    assert placeholder.text == "" and "data-stale" not in placeholder.attrs
    # The Deployed stage's mark goes too, not stale.
    (deployed_note,) = [
        m for i, m in marks.items() if i in {n.attrs.get("id") for n in s["Deployed"].iter()}
    ]
    assert "data-stale" not in deployed_note.attrs
    # Build gets the attention mark from the stage's stale note (app.css).
    css = _css()
    assert '.stage:has(.stage-note[data-stale]) .command-btn[data-action="build"]' in css


def test_a_stale_deployed_file_marks_its_stage_its_cleanup_and_the_header(
    client, workspace, desc, tmp_path, monkeypatch
):
    files = dict(PIPELINE)
    files["deployed-topology:fabric=clos,site=s1"] = deployed_yaml(bound_hash="0" * 16)
    lab_id, _ = new_lab(workspace, desc, files)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", '[{"label": "clos@s1", "status": "current", "reason": null}]')
    page = client.get(f"/labs/{lab_id}").text
    (region,) = pipeline_regions(page)
    deployed = stages(region)["Deployed"]
    # Known when the page is drawn: the reason beside the file, the stage marked, Deploy's mark.
    assert "Its bound file changed since the deploy" in deployed.text
    assert [n for n in deployed.iter() if "data-stale" in n.attrs]
    assert "has-attention" in in_stage(deployed, "cleanup")[0].attrs["class"].split()
    assert "has-attention" not in button(page, "build").attrs["class"].split()
    marks = oob_marks(parse(client.get(f"/partials/labs/{lab_id}/status").text))
    header = [
        m
        for i, m in marks.items()
        if region.by_id(i) is not None and region.by_id(i).text == "Checking"
    ]
    assert [m.text for m in header] == ["Out of date"]
    ids = {n.attrs.get("id") for n in deployed.iter()}
    assert any("data-stale" in m.attrs and i in ids for i, m in marks.items())


def test_a_lab_with_no_check_ends_the_pending_badges_and_says_why(make_client, workspace):
    def strip(raw):
        for kind in raw["kinds"]:
            kind["staleness"] = None

    install_description(workspace, strip)
    desc = load_description(workspace)
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    client = make_client(lab_command=FAKE)
    page = parse(client.get(f"/labs/{lab_id}").text)
    body = parse(client.get(f"/partials/labs/{lab_id}/status").text)
    marks = oob_marks(body)
    pending = [i for i in marks if page.by_id(i) is not None and page.by_id(i).text == "Checking"]
    assert pending and all(marks[i].text == "" for i in pending)
    notes = [
        m for m in marks.values() if m.text == "The installation describes no out-of-date check."
    ]
    (note,) = notes
    # It lands under the Pipelines heading.
    placeholder = page.by_id(note.attrs["id"])
    heading = page.find(role="heading", name="Pipelines (1)")
    order = list(page.iter())
    assert order.index(heading) < order.index(placeholder)
    assert all(
        order.index(placeholder) < order.index(r)
        for r in page.find_all(role="region")
        if "pipeline" in r.attrs.get("class", "")
    )


def test_the_running_commands_button_is_busy_and_the_others_disabled(
    client, workspace, desc, monkeypatch, tmp_path
):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("FAKE_GATE", str(gate))
    form = {"action": "build", "fabric": "clos", "site": "s1", "label": "clos@s1"}
    assert client.post(f"/labs/{lab_id}/run", data=form).status_code == 200
    try:
        page = client.get(f"/labs/{lab_id}").text
        build = button(page, "build")
        assert build.attrs.get("aria-busy") == "true" and "disabled" not in build.attrs
        assert "data-busy" in build.attrs  # app.js swallows its clicks and keys
        for action in ("discover", "deploy", "cleanup"):
            b = button(page, action)
            assert "disabled" in b.attrs and b.attrs.get("aria-busy") != "true", action
            from fabricgym_studio.lab.effects import EFFECTS

            phrase = EFFECTS[b.attrs["data-effect"]][1]
            # A button off for its own reason says that one, whatever runs: Deploy is off
            # while the pipeline is deployed.
            why = DEPLOYED_OFF if action == "deploy" else "Off while Build runs in this lab"
            want = f"{action.capitalize()}: {phrase}. {why}."
            assert b.parent.description == want, action
    finally:
        gate.write_text("")
    finished(client, lab_id)


def test_running_button_rule_marks_exactly_one_or_none():
    from fabricgym_studio.lab_page_routes import running_key

    run = SimpleNamespace(action="cleanup", label="clos@s1")
    keys = [("cleanup", "clos@s1"), ("deploy", "clos@s1"), ("cleanup", "gone@s1")]
    assert running_key(run, keys) == ("cleanup", "clos@s1")
    assert running_key(None, keys) is None
    # A run whose target is not known, or matches two buttons, marks none: never the wrong one.
    assert running_key(SimpleNamespace(action="build", label=None), [("build", "")]) is None
    assert running_key(run, [*keys, ("cleanup", "clos@s1")]) is None
    assert running_key(SimpleNamespace(action="build", label="new@s1"), keys) is None


def test_the_stages_grid_shares_one_command_column_and_stacks_under_768():
    css = _css()
    tokens = _script("tokens.css")
    assert "--size-stage-commands:" in tokens and "--size-stage-label:" in tokens
    assert "--size-chart-" not in tokens and "--size-chart-" not in css
    rule = css[css.index(".stages {") :].split("}", 1)[0]
    assert (
        "grid-template-columns: var(--size-stage-label) minmax(0, 1fr) var(--size-stage-commands)"
        in rule
    )
    assert (
        "overflow-x"
        not in css[css.index("/* The lab page's pipelines") :].split("/* The command dialog")[0]
    )
    assert (
        "@media (max-width: 767px)" in css
        and ".stage" in css[css.index("@media (max-width: 767px)") :]
    )


# Task 3 review fixes (RC3).


def _stale_deployed_lab(workspace, desc, monkeypatch, status: str):
    files = dict(PIPELINE)
    files["deployed-topology:fabric=clos,site=s1"] = deployed_yaml(bound_hash="0" * 16)
    lab_id, _ = new_lab(workspace, desc, files)
    monkeypatch.setenv("FAKE_MODE", "json")
    rows = [{"label": "clos@s1", "status": status, "reason": f"{status} by core"}]
    monkeypatch.setenv("FAKE_STDOUT", json.dumps(rows))
    return lab_id


def test_an_adopted_pipeline_keeps_its_badge_when_its_deployed_file_is_stale(
    client, workspace, desc, monkeypatch
):
    lab_id = _stale_deployed_lab(workspace, desc, monkeypatch, "adopted")
    page = client.get(f"/labs/{lab_id}").text
    (region,) = pipeline_regions(page)
    marks = oob_marks(parse(client.get(f"/partials/labs/{lab_id}/status").text))
    (header,) = [m for i, m in marks.items() if i == f"{region.attrs['id'][len('pipeline-') :]}"]
    assert header.text.startswith("adopted") and "Out of date" not in header.text
    assert "adopted by core" in header.text  # its reason stays beside it
    deployed = stages(region)["Deployed"]
    assert "Its bound file changed since the deploy" in deployed.text
    ids = {n.attrs.get("id") for n in deployed.iter()}
    (note,) = [m for i, m in marks.items() if i in ids]
    assert "data-stale" in note.attrs
    assert "has-attention" in in_stage(deployed, "cleanup")[0].attrs["class"].split()


@pytest.mark.parametrize("status", ["current", "adopted"])
def test_the_lab_page_and_the_labs_list_count_the_same(
    client, workspace, desc, monkeypatch, status
):
    lab_id = _stale_deployed_lab(workspace, desc, monkeypatch, status)
    body = parse(client.get(f"/partials/labs/{lab_id}/status").text)
    page_count = body.by_id("lab-summary").text
    counts = parse(client.get("/partials/labs/counts").text)
    list_count = counts.by_id(f"lab-status-{lab_id}").text
    # Out of date when its header is stale or any deployed file is (RC3): an adopted
    # pipeline keeps its header badge, and its stale deployed file still counts.
    assert page_count == list_count == "1 out of date"


def test_the_pipelines_own_deployed_file_comes_first_then_stale_ones(
    client, workspace, desc, tmp_path
):
    probe = tmp_path / "probe.yaml"
    probe.write_text(bound_yaml())
    h = BoundTopology.load_yaml(probe).content_hash()
    files = dict(PIPELINE)
    files["deployed-topology:fabric=clos,site=s1"] = deployed_yaml(bound_hash="0" * len(h))
    for name in ("aaa", "bbb"):
        files[f"deployed-topology:fabric={name},site=s1"] = deployed_yaml(name, bound_hash=h)
    lab_id, _ = new_lab(workspace, desc, files)
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    deployed = stages(region)["Deployed"]
    lines = [n for n in deployed.iter() if "stage-line" in n.attrs.get("class", "").split()]
    first = lines[0]
    assert first.find(role="link").text == rel(desc, "deployed-topology", fabric="clos", site="s1")
    assert "Its bound file changed since the deploy" in first.text and in_stage(first, "deploy")


def test_a_busy_buttons_tip_says_what_is_running(client, workspace, desc, monkeypatch, tmp_path):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("FAKE_GATE", str(gate))
    form = {"action": "build", "fabric": "clos", "site": "s1", "label": "clos@s1"}
    assert client.post(f"/labs/{lab_id}/run", data=form).status_code == 200
    try:
        build = button(client.get(f"/labs/{lab_id}").text, "build")
        assert build.name == "Build: writes a local file"
        assert build.description == "Build: writes a local file. Running in this lab."
    finally:
        gate.write_text("")
    finished(client, lab_id)


# The Create card (ui-refinement.md#lab-page): one form grid, one form per row.


def _create_card(page: str | Node) -> Node:
    doc = parse(page) if isinstance(page, str) else page
    region = doc.find(role="region", name="Create")
    (card,) = [n for n in region.iter() if "create-card" in n.attrs.get("class", "").split()]
    return card


def _rows(card: Node) -> list[Node]:
    return card.find_all(tag="form")


def _ancestors(node: Node) -> list[Node]:
    out = []
    while node.parent is not None:
        node = node.parent
        out.append(node)
    return out


def _hidden_vals(form: Node) -> dict[str, str]:
    return {
        i.attrs["name"]: i.attrs.get("value", "")
        for i in form.iter()
        if i.tag == "input" and i.attrs.get("type") == "hidden"
    }


def _two_spec_lab(workspace, desc):
    return new_lab(
        workspace, desc, {**PIPELINE, "fabric-spec:fabric=leafspine": "fabric: leafspine\n"}
    )


def test_the_create_card_is_one_form_grid_of_separate_forms(client, workspace, desc):
    lab_id, _ = _two_spec_lab(workspace, desc)
    page = client.get(f"/labs/{lab_id}").text
    doc = parse(page)
    assert doc.find_all(role="heading", name="New Pipeline") == []
    assert doc.find_all(role="heading", name="New") == []
    card = _create_card(page)
    grids = [n for n in card.iter() if "form-grid" in n.attrs.get("class", "").split()]
    assert len(grids) == 1
    rows = _rows(card)
    # Every row is the grid's own, or sits in a display: contents wrapper the grid owns (the
    # spec and site rows, which a lab with no lab type hides).
    owner = [
        r.parent if "create-row" not in r.parent.attrs.get("class", "") else r.parent.parent
        for r in rows
    ]
    assert owner == [grids[0]] * len(rows)
    labels = [
        next(n for n in r.iter() if "form-label" in n.attrs.get("class", "").split()).text
        for r in rows
    ]
    assert labels == ["Pipeline", "Site", "Fabric Spec", "Credentials"]  # core 2: a scaffold each
    for row in rows:
        assert row.attrs["hx-post"] == f"/labs/{lab_id}/run"
        assert row.attrs["hx-target"] == "#command-output"
        assert row.attrs["hx-swap"] == "innerHTML"
        # Label, then field(s), then the button, in that order.
        order = [
            n
            for n in row.iter()
            if n.tag in ("select", "input")
            and n.attrs.get("type") != "hidden"
            or n.role == "button"
            or "form-label" in n.attrs.get("class", "").split()
        ]
        assert "form-label" in order[0].attrs["class"] and order[-1].role == "button"
        assert all(n.tag in ("select", "input") for n in order[1:-1]) and order[1:-1]
    pipeline, site, spec, creds = rows
    assert _hidden_vals(pipeline) == {"action": "build"}
    selects = pipeline.find_all(tag="select")
    assert [s.attrs["name"] for s in selects] == ["fabric", "site"]
    # Each select's one label reads "Pipeline Spec" / "Pipeline Site" (the prefix visually
    # hidden), so neither is read as the Site row's "Site".
    assert [field_label(s) for s in selects] == ["Pipeline Spec", "Pipeline Site"]
    assert all("aria-label" not in s.attrs for s in selects)  # one naming source each
    for select in selects:
        (label,) = [a for a in _ancestors(select) if a.tag == "label"]
        hidden = [n for n in label.iter() if "visually-hidden" in n.attrs.get("class", "")]
        assert [n.text for n in hidden] == ["Pipeline"]
    help_text = "Builds the chosen spec for the chosen site; a pair already built is rebuilt."
    assert [s.description for s in selects] == [help_text, help_text]
    assert pipeline.attrs["id"] == "create-pipeline"
    assert [r.attrs["id"] for r in (site, spec, creds)] == [
        "create-kind-site",
        "create-kind-fabric-spec",
        "create-kind-credentials",
    ]
    assert '<option value="leafspine">' in page
    assert "a pair already built is rebuilt" in pipeline.text
    assert _hidden_vals(site) == {"action": "scaffold", "kind": "site"}
    assert _hidden_vals(spec) == {"action": "scaffold", "kind": "fabric-spec"}
    for row, title in ((site, "Site"), (spec, "Fabric Spec"), (creds, "Credentials")):
        (name,) = [n for n in row.iter() if n.tag == "input" and n.attrs.get("type") == "text"]
        assert name.attrs["name"] == "name" and "required" in name.attrs
        assert "aria-label" not in name.attrs
        assert field_label(name) == title  # the row's label is the field's one name
    names = [b.name for r in rows for b in r.find_all(role="button")]
    assert names == ["Build: writes a local file"] + ["Create: writes a local file"] * 3
    for b in (b for r in rows for b in r.find_all(role="button")):
        assert b.attrs["type"] == "submit"
        assert "command-quiet" in b.attrs["class"].split()
        assert b.find_all(text="writes a local file") == []  # the legend says it
    legends = [n for n in card.iter() if "effect-legend" in n.attrs.get("class", "").split()]
    assert len(legends) == 1 and legends[0].text == "writes a local file"


def test_no_create_card_in_a_read_only_studio(make_client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    page = make_client(host="0.0.0.0", lab_command=FAKE).get(f"/labs/{lab_id}").text
    assert parse(page).find_all(role="heading", name="Create") == []


@pytest.mark.parametrize(
    ("name", "says"),
    [
        ("a/b", "'a/b' is not a valid name"),
        ("--force", "would be read as an option"),
        ("s1", "this lab already has a site named 's1'"),
        ("", "a name is required"),
    ],
)
def test_a_refused_name_is_told_under_its_field_and_kept(client, workspace, desc, name, says):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    form = {"action": "scaffold", "kind": "site", "name": name}
    response = client.post(f"/labs/{lab_id}/run", data=form, headers=HX)
    assert response.status_code == 400
    assert response.headers["HX-Retarget"] == "#create-kind-site"
    assert response.headers["HX-Reswap"] == "outerHTML"
    assert "HX-Trigger" not in response.headers
    doc = parse(response.text)
    (row,) = doc.find_all(tag="form")
    assert row.attrs["id"] == "create-kind-site" and row.attrs["hx-target"] == "#command-output"
    (field,) = [n for n in row.iter() if n.tag == "input" and n.attrs.get("type") == "text"]
    assert field.attrs.get("value", "") == name
    assert field.attrs["aria-invalid"] == "true"
    (alert,) = row.find_all(role="alert")
    assert says in alert.text
    assert field.description == alert.text
    flat = list(row.iter())
    assert flat.index(field) < flat.index(alert)  # under the field
    assert row.find(role="button", name="Create: writes a local file")
    assert lab_runner(client.app).get(lab_id) is None


def test_a_refused_name_says_its_kind_in_words(client, workspace, desc):
    """The refusal names the kind as words in prose, lower-case: "a fabric spec", not the
    raw "fabric-spec"."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    form = {"action": "scaffold", "kind": "fabric-spec", "name": "clos"}
    response = client.post(f"/labs/{lab_id}/run", data=form, headers=HX)
    assert response.status_code == 400
    (alert,) = parse(response.text).find_all(role="alert")
    assert alert.text == "this lab already has a fabric spec named 'clos'"


def test_a_refused_name_posted_plainly_answers_in_the_output_panel(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    form = {"action": "scaffold", "kind": "site", "name": "a/b"}
    response = client.post(f"/labs/{lab_id}/run", data=form)
    assert response.status_code == 400
    assert "HX-Retarget" not in response.headers
    assert parse(response.text).find_all(tag="form") == []
    assert "'a/b' is not a valid name" in parse(response.text).text


def test_refusals_not_about_the_name_go_to_the_output_panel(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    unknown = {"action": "scaffold", "kind": "nosuch", "name": "x"}
    response = client.post(f"/labs/{lab_id}/run", data=unknown, headers=HX)
    assert response.status_code == 400 and "HX-Retarget" not in response.headers
    pair = {"action": "build", "fabric": "nosuch", "site": "s1"}
    response = client.post(f"/labs/{lab_id}/run", data=pair, headers=HX)
    assert response.status_code == 400 and "HX-Retarget" not in response.headers
    gate = workspace.parent / "gate"
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("FAKE_GATE", str(gate))
    first = {"action": "scaffold", "kind": "site", "name": "fresh"}
    assert client.post(f"/labs/{lab_id}/run", data=first, headers=HX).status_code == 200
    try:
        again = {"action": "scaffold", "kind": "site", "name": "other"}
        busy = client.post(f"/labs/{lab_id}/run", data=again, headers=HX)
        assert busy.status_code == 409 and "HX-Retarget" not in busy.headers
    finally:
        gate.write_text("")
        finished(client, lab_id)


def test_app_js_puts_focus_back_in_a_refused_field():
    js = (
        Path(__file__).resolve().parents[2] / "fabricgym_studio" / "static" / "app.js"
    ).read_text()
    start = js.index("data-refocus-invalid")
    block = js[start : start + 1800]
    assert "loadend" in block and 'aria-invalid="true"' in block and ".focus()" in block
    # An answer not retargeted onto the row (a refusal for the output panel, a started
    # command) clears the row's stale name error, so it is never refocused later.
    assert 'getResponseHeader("HX-Retarget")' in block
    assert "clearInvalid(row)" in block
    clear = js[js.index("function clearInvalid") :][:900]
    for step in ('"is-invalid"', ".form-error", '"aria-invalid"', '"aria-describedby"'):
        assert step in clear, step


# The lab page's states after F2 (F2-review.md; constraints R-F2-3, R-F2-4, R-F2-8).


def _classes(node: Node) -> list[str]:
    return node.attrs.get("class", "").split()


def _badges(node: Node) -> list[Node]:
    return [n for n in node.iter() if "badge" in _classes(n)]


def _labs_file_href(desc: Description) -> str:
    labs = next(f for f in desc.installation_files if f.id == "labs")
    return f"/labs/installation/file?path={quote(labs.path, safe='/')}"


def _headings(doc: Node) -> list[str]:
    return [h.name for h in doc.find_all(role="heading")]


def test_a_lab_whose_directory_is_missing_draws_its_problem_and_nothing_below(
    client, workspace, desc
):
    """M5: the header's badge is the Labs list's; the banner has a title, the path and an
    action; nothing below it (no Pipelines, empty state, Create, Files or command panel)."""
    import shutil

    lab_id, root = new_lab(workspace, desc, PIPELINE)
    shutil.rmtree(root)
    page = client.get(f"/labs/{lab_id}").text
    doc, header = parse(page), _header(page)
    (badge,) = _badges(header.by_id("lab-summary"))
    assert badge.text == "Directory missing" and "badge-danger" in _classes(badge)
    assert not [n for n in header.iter() if n.attrs.get("aria-busy") == "true"]
    (alert,) = [n for n in header.iter() if n.role == "alert"]
    (title,) = [n for n in alert.iter() if "banner-title" in _classes(n)]
    assert title.text == "This lab's directory is missing"
    assert str(root) in alert.text
    action = alert.find(role="link", name="Open the Labs File")
    assert action.attrs["href"] == _labs_file_href(desc)
    below = [h for h in _headings(doc) if h.startswith(("Pipelines", "Create", "Files"))]
    assert below == []
    assert "No pipelines yet" not in page
    assert doc.by_id("command-output") is None and doc.by_id("lab-body") is None
    assert f"/labs/{lab_id}/run" not in page and f"/partials/labs/{lab_id}/status" not in page


def test_a_lab_missing_its_subdirectory_titles_its_banner_too(client, workspace, desc):
    """M5, for the other problem a listed lab can have: its own badge and title."""
    import shutil

    lab_id, root = new_lab(workspace, desc, PIPELINE)
    shutil.rmtree(root / desc.lab_dir_subdir)
    page = client.get(f"/labs/{lab_id}").text
    header = _header(page)
    (badge,) = _badges(header.by_id("lab-summary"))
    assert badge.text == "Subdirectory missing" and "badge-warning" in _classes(badge)
    (alert,) = [n for n in header.iter() if n.role == "alert"]
    (title,) = [n for n in alert.iter() if "banner-title" in _classes(n)]
    assert title.text == "This lab's subdirectory is missing"
    assert alert.find(role="link", name="Open the Labs File")
    assert parse(page).by_id("lab-body") is None


def test_create_is_a_section_with_its_heading_above_the_card(client, workspace, desc):
    """S5: "Create" is a section heading (h2, as Pipelines and Files are) above a card that
    has no title of its own."""
    lab_id, _ = _two_spec_lab(workspace, desc)
    doc = parse(client.get(f"/labs/{lab_id}").text)
    region = doc.find(role="region", name="Create")
    (heading,) = region.find_all(role="heading")
    assert heading.tag == "h2" and "section-title" in _classes(heading)
    (card,) = [n for n in region.iter() if "create-card" in _classes(n)]
    assert "card" in _classes(card) and card.find_all(role="heading") == []
    assert not _inside(heading, card)


def _pipelines_header(doc):
    (header,) = [n for n in doc.iter() if n.attrs.get("id") == "pipelines-header"]
    return header


def test_the_pipelines_header_jumps_to_create(client, workspace, desc):
    """The Create card is at the foot of the page: the Pipelines header's Create is a link
    to its heading (lab.js scrolls there and focuses the card's first field)."""
    lab_id, _ = _two_spec_lab(workspace, desc)
    doc = parse(client.get(f"/labs/{lab_id}").text)
    (jump,) = _pipelines_header(doc).find_all(role="link", name="Create")
    assert jump.attrs["href"] == "#create-heading"
    assert "data-jump-create" in jump.attrs
    assert doc.by_id("create-heading") is not None


def test_no_create_jump_in_a_read_only_studio(make_client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    page = make_client(host="0.0.0.0", lab_command=FAKE).get(f"/labs/{lab_id}").text
    header = _pipelines_header(parse(page))
    assert header.find_all(role="link") == [] and header.find_all(role="button") == []


def test_lab_js_focuses_the_create_cards_first_field():
    lab_js = (Path(__file__).parents[2] / "fabricgym_studio/static/lab.js").read_text()
    assert "[data-jump-create]" in lab_js


def test_files_sub_headings_use_the_subheading_size():
    """S6: a list's h3 under the Files heading is the Subheading step, not the Heading."""
    css = _css()
    rule = css[css.index(".section-header:has(h3) .section-title") :]
    rule = rule[: rule.index("}")]
    assert "font-size: var(--fs-subheading)" in rule
    assert "line-height: var(--lh-subheading)" in rule
    assert ".section-header:has(h3) { min-height: var(--control-sm); }" in css


def _summary_badge(client, lab_id: str) -> Node | None:
    summary = parse(client.get(f"/partials/labs/{lab_id}/status").text).by_id("lab-summary")
    assert summary.attrs["hx-swap-oob"] == "true"
    assert not [n for n in summary.iter() if n.attrs.get("aria-busy") == "true"]
    found = _badges(summary)
    return found[0] if found else None


def _list_cell(client, lab_id: str) -> Node:
    return parse(client.get("/partials/labs/counts").text).by_id(f"lab-status-{lab_id}")


def test_the_header_says_a_command_is_running_as_the_labs_list_does(
    client, workspace, desc, monkeypatch, tmp_path
):
    """S11 (R-F2-4): a running command beats the out-of-date count in the header too."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("FAKE_GATE", str(gate))
    form = {"action": "build", "fabric": "clos", "site": "s1", "label": "clos@s1"}
    assert client.post(f"/labs/{lab_id}/run", data=form).status_code == 200
    try:
        # The check itself answers at once (the run already has its own environment).
        monkeypatch.setenv("FAKE_MODE", "json")
        monkeypatch.setenv("FAKE_STDOUT", '[{"label": "clos@s1", "status": "stale"}]')
        badge = _summary_badge(client, lab_id)
        assert badge is not None and "badge-info" in _classes(badge)
        assert badge.text.startswith("Build running ")
        assert [n for n in badge.iter() if "data-started-at" in n.attrs]  # app.js ticks it
        (listed,) = _badges(_list_cell(client, lab_id))
        assert listed.text.split()[:2] == badge.text.split()[:2] == ["Build", "running"]
    finally:
        gate.write_text("")
    finished(client, lab_id)


@pytest.mark.parametrize(
    ("rows", "exit_code"),
    [
        ('[{"label": "clos@s1", "status": "stale", "reason": null}]', "0"),
        ('[{"label": "clos@s1", "status": "current", "reason": null}]', "0"),
        ("no status for you", "1"),
    ],
)
def test_the_header_and_the_labs_list_say_the_same(
    client, workspace, desc, monkeypatch, rows, exit_code
):
    """S11 (R-F2-4): one precedence, so one lab's two badges never disagree."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", rows)
    monkeypatch.setenv("FAKE_EXIT", exit_code)
    header = _summary_badge(client, lab_id)
    (listed,) = _badges(_list_cell(client, lab_id))
    assert header is not None
    assert (header.text, _classes(header)) == (listed.text, _classes(listed))


def test_a_lab_with_no_pipelines_reads_no_pipelines_on_the_list_and_has_no_header_badge(
    client, workspace, desc, monkeypatch
):
    """R-F2-4 (revises RC8 item 5): an empty lab is not "Up to date": nothing in its header,
    and a muted "No pipelines" on the Labs list."""
    lab_id, _ = new_lab(workspace, desc, {"fabric-spec:fabric=clos": "fabric: clos\n"})
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "[]")
    assert pipeline_regions(client.get(f"/labs/{lab_id}").text) == []
    assert _summary_badge(client, lab_id) is None
    cell = _list_cell(client, lab_id)
    assert cell.text == "No pipelines" and _badges(cell) == []
    (words,) = [n for n in cell.iter() if n.text == "No pipelines" and n is not cell]
    assert "muted" in _classes(words)


def test_an_empty_lab_with_no_check_reads_no_pipelines_too(make_client, workspace):
    """R-F2-4: with no out-of-date check described, an empty lab still reads "No pipelines"
    rather than the no-check dash, which is about checking pipelines it does not have."""

    def strip(raw):
        for kind in raw["kinds"]:
            kind["staleness"] = None

    install_description(workspace, strip)
    desc = load_description(workspace)
    lab_id, _ = new_lab(workspace, desc, {"fabric-spec:fabric=clos": "fabric: clos\n"})
    client = make_client(lab_command=FAKE)
    assert _list_cell(client, lab_id).text == "No pipelines"
    assert _summary_badge(client, lab_id) is None


def _no_spec_lab(client, workspace, desc, monkeypatch):
    files = {k: v for k, v in PIPELINE.items() if not k.startswith("fabric-spec")}
    lab_id, _ = new_lab(workspace, desc, files)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", '[{"label": "clos@s1", "status": "current"}]')
    return lab_id


def test_a_pipeline_with_no_spec_says_so_and_cannot_build(client, workspace, desc, monkeypatch):
    """S18: a warning badge "Spec missing" on its header, a warning dot on its Inputs stage,
    and Build off with the reason in its tip."""
    lab_id = _no_spec_lab(client, workspace, desc, monkeypatch)
    page = client.get(f"/labs/{lab_id}").text
    (region,) = pipeline_regions(page)
    st = stages(region)
    assert "no spec file" in st["Inputs"].text
    assert "data-warn" in st["Inputs"].attrs
    assert "data-warn" not in st["Bound"].attrs and "data-warn" not in st["Deployed"].attrs
    (build,) = in_stage(st["Bound"], "build")
    assert "disabled" in build.attrs
    assert build.parent.description == "Build: writes a local file. No spec file to build from."
    # Its other commands are still offered.
    (cleanup,) = in_stage(st["Deployed"], "cleanup")
    assert "disabled" not in cleanup.attrs
    body = parse(client.get(f"/partials/labs/{lab_id}/status").text)
    sid = region.attrs["id"].removeprefix("pipeline-")
    badge = oob_marks(body)[sid]  # the badge itself carries the placeholder's id
    assert badge.text == "Spec missing" and "badge-warning" in _classes(badge)


def test_an_adopted_pipeline_with_no_spec_keeps_its_badge(client, workspace, desc, monkeypatch):
    """Adopted and unresolvable are shown as such, never as out of date:
    the check's own word stays on the header; Build is still off, the dot still on."""
    lab_id = _no_spec_lab(client, workspace, desc, monkeypatch)
    monkeypatch.setenv("FAKE_STDOUT", '[{"label": "clos@s1", "status": "adopted"}]')
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    assert "data-warn" in stages(region)["Inputs"].attrs
    body = parse(client.get(f"/partials/labs/{lab_id}/status").text)
    assert oob_marks(body)[region.attrs["id"].removeprefix("pipeline-")].text == "adopted"


def test_the_inputs_warning_dot_is_drawn_from_its_mark():
    css = _css()
    assert ".stage[data-warn]::before" in css
    rule = css[css.index(".stage[data-warn]::before") :]
    assert "var(--warning-fg)" in rule[: rule.index("}")]


def test_the_acceptance_names_its_target_and_titles_the_banner_with_the_warning(
    client, workspace, desc, monkeypatch
):
    """S19 (R-F2-3): "Deploy clos@s1 Anyway"; the banner's title is the warning's own last
    output line; the panel stays failed (spec §5.3)."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_EXIT", "3")
    first = confirmed(client, lab_id, {"action": "deploy", "fabric": "clos", "site": "s1"})
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "planning\nwarning: 2 links will flap\n")
    client.post(f"/labs/{lab_id}/run", data=first)
    finished(client, lab_id)
    body = client.get(f"/partials/labs/{lab_id}/run").text
    accept = button(body, "deploy")
    assert accept.name == "Deploy clos@s1 Anyway: changes the lab"
    (panel,) = parse(body).find_all(role="region")
    (title,) = [n for n in panel.iter() if "banner-title" in _classes(n)]
    assert title.text == "warning: 2 links will flap"
    assert panel.attrs["data-state"] == "failed"
    assert panel.find(text="Failed")


def test_an_acceptance_with_no_output_keeps_the_words_it_had(client, workspace, desc, monkeypatch):
    """R-F2-3: with no output line to quote, the title falls back to today's text."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_EXIT", "3")
    first = confirmed(client, lab_id, {"action": "deploy", "fabric": "clos", "site": "s1"})
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "")
    client.post(f"/labs/{lab_id}/run", data=first)
    finished(client, lab_id)
    (panel,) = parse(client.get(f"/partials/labs/{lab_id}/run").text).find_all(role="region")
    (title,) = [n for n in panel.iter() if "banner-title" in _classes(n)]
    assert title.text == "Deploy stopped on the warning above"


def test_the_legend_sits_under_the_pipelines(client, workspace, desc):
    """P1: one legend line under the section, after its last pipeline, before Create."""
    lab_id, _ = _two_spec_lab(workspace, desc)
    doc = parse(client.get(f"/labs/{lab_id}").text)
    order = list(doc.iter())
    create = doc.find(role="region", name="Create")
    (legend,) = [n for n in order if "effect-legend" in _classes(n) and not _inside(n, create)]
    last = [n for n in order if n.role == "region" and "pipeline" in _classes(n)][-1]
    assert order.index(last) < order.index(legend) < order.index(create)
    assert not _inside(legend, last)


def test_the_first_block_is_24_px_under_the_header():
    """P6: with no task panel, the block under the header is 24 px below it, as on every
    page; after a panel, the Pipelines section is 32 px below it, as a section is."""
    css = _css()
    assert (
        ":is(main.content, .stack, .section) > .page-header + .command-output:not(:has(*)) + *"
        " { margin-top: var(--space-5); }"
    ) in css


def test_the_status_loader_is_last_in_the_lab_body(client, workspace, desc):
    """P6: the hidden loader does not lead the body, so the Pipelines heading is its first
    block and the header's gap is not a section's."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    body = parse(client.get(f"/labs/{lab_id}").text).by_id("lab-body")
    kids = [c for c in body.children if isinstance(c, Node)]
    assert "section-header" in _classes(kids[0])
    assert kids[-1].attrs.get("hx-get") == f"/partials/labs/{lab_id}/status"
    assert "section" in _classes(body)


def test_a_failed_check_says_not_checked_on_each_pipeline(client, workspace, desc, monkeypatch):
    """P10: the failure is the lab's, said once in the header; each pipeline is "Not
    checked", in the neutral tone."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "no status for you")
    monkeypatch.setenv("FAKE_EXIT", "1")
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    body = parse(client.get(f"/partials/labs/{lab_id}/status").text)
    sid = region.attrs["id"].removeprefix("pipeline-")
    badge = oob_marks(body)[sid]  # the badge itself carries the placeholder's id
    assert badge.text == "Not checked" and "badge-neutral" in _classes(badge)
    (summary,) = _badges(body.by_id("lab-summary"))
    assert summary.text == "Check failed"
    assert [b.text for b in _badges(body)].count("Check failed") == 1


def test_a_heading_focused_by_the_script_shows_the_focus_ring():
    """P13: a tabindex -1 heading (a pipeline's, the page title) gets the token ring."""
    css = _css()
    assert '[tabindex="-1"]:focus-visible { outline: 2px solid var(--focus-ring);' in css


@pytest.fixture
def unguided(workspace):
    """A description with no ``lab status``: the lab page draws no setup guide, so its empty
    state keeps its own words (a guided one waits for the guide)."""
    install_description(workspace, lambda raw: raw["lab_commands"].pop("status"))


def _empty_text(doc: Node) -> Node:
    (text,) = [n for n in doc.iter() if "empty-text" in _classes(n)]
    return text


def _empty_lab_page(client, workspace, desc, files) -> Node:
    lab_id, _ = new_lab(workspace, desc, files)
    return parse(client.get(f"/labs/{lab_id}").text)


@pytest.mark.parametrize(
    ("files", "words"),
    [
        ({}, "Create a site and a fabric spec below; "),
        ({"fabric-spec:fabric=clos": "fabric: clos\n"}, "Create a site below; "),
        ({"site:site=s1": "name: s1\n"}, "Create a fabric spec below; "),
    ],
)
def test_the_empty_pipelines_state_says_what_create_offers(
    client, workspace, unguided, desc, files, words
):
    """P15: with no Pipeline row in Create yet, the empty state names what to create first;
    it sits in a card, as a table's empty state does."""
    doc = _empty_lab_page(client, workspace, desc, files)
    text = _empty_text(doc)
    assert text.text == (
        f"No pipelines yet. {words}a pipeline starts when a spec and a site are built together."
    )
    state = text.parent
    assert "empty-state" in _classes(state) and "card" in _classes(state.parent)


def test_the_empty_pipelines_state_points_at_the_pipeline_row_when_create_has_one(
    client, workspace, unguided, desc
):
    doc = _empty_lab_page(
        client,
        workspace,
        desc,
        {"fabric-spec:fabric=clos": "fabric: clos\n", "site:site=s1": "name: s1\n"},
    )
    assert _empty_text(doc).text == (
        "No pipelines yet. A pipeline starts when a spec and a site are built together:"
        " use Create below."
    )


def test_a_read_only_empty_lab_does_not_point_at_create(make_client, workspace, unguided, desc):
    lab_id, _ = new_lab(workspace, desc, {})
    doc = parse(make_client(host="0.0.0.0", lab_command=FAKE).get(f"/labs/{lab_id}").text)
    assert _empty_text(doc).text == (
        "No pipelines yet. A pipeline starts when a spec and a site are built together."
    )


def test_a_restored_failed_panels_bar_is_a_live_failed_ones(
    make_client, workspace, desc, monkeypatch
):
    """P16: one failed state, one look: the restored panel's bar is full, as the live one's."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_EXIT", "2")
    live = make_client(lab_command=FAKE)
    live.post(f"/labs/{lab_id}/run", data={"action": "build", "fabric": "clos", "site": "s1"})
    finished(live, lab_id)

    def bar(client) -> dict[str, str]:
        (panel,) = parse(client.get(f"/partials/labs/{lab_id}/run").text).find_all(role="region")
        assert panel.attrs["data-state"] == "failed"
        (b,) = [n for n in panel.iter() if n.role == "progressbar"]
        return {k: b.attrs[k] for k in ("data-mode", "data-fraction")}

    assert bar(live) == {"data-mode": "stopped", "data-fraction": "1"}
    assert bar(make_client(lab_command=FAKE)) == bar(live)  # a restart: read from the log


def test_a_restored_task_bar_counts_as_started():
    """P16: a task known to have run (``started``) fills its bar when it ends, start time
    or not; one lost before it started has an empty track."""
    from fabricgym_studio.tasks import TaskView, bar_for

    def view(started: bool) -> TaskView:
        return TaskView(
            id="t", title="t", icon="x", state="failed", started_at=None, duration=None,
            steps=None, activity=None, queue_ahead=None, reason=None, progress_url=None,
            final_url=None, detail=None, position=None, now=0.0, started=started,
        )  # fmt: skip

    assert bar_for(view(True)).fraction == 1
    assert bar_for(view(False)).fraction == 0


def _create_section(page: str) -> Node:
    return parse(page).find(role="region", name="Create")


def test_a_finished_create_marks_its_field_to_be_cleared(client, workspace, desc):
    """R-F2-8: after a Create finishes, the page's redraw names that form and the name it
    created (and the run, so it is acted on once); lab.js then leaves that field empty."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    form = {"action": "scaffold", "kind": "site", "name": "s9"}
    assert client.post(f"/labs/{lab_id}/run", data=form).status_code == 200
    run = finished(client, lab_id)
    section = _create_section(client.get(f"/labs/{lab_id}").text)
    assert section.attrs["data-created-form"] == "create-kind-site"
    assert section.attrs["data-created-name"] == "s9"
    assert section.attrs["data-created-run"] == run.id


def test_a_finished_create_says_what_it_made_with_an_edit_link(client, workspace, desc):
    """After a Create, the page stays where it is: the made file is named under the row the
    Create was typed in, with an Edit link to its editor, and the task panel (out of view by
    then) carries the same link."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    form = {"action": "scaffold", "kind": "site", "name": "s9"}
    assert client.post(f"/labs/{lab_id}/run", data=form).status_code == 200
    finished(client, lab_id)
    made = rel(desc, "site", site="s9")
    doc = parse(client.get(f"/labs/{lab_id}").text)
    row = doc.by_id("create-kind-site")
    note = next(n for n in row.iter() if "create-made" in n.attrs.get("class", "").split())
    assert note.text.startswith(f"Created {made}")
    assert note.find(role="link", name="Edit").attrs["href"] == f"/labs/{lab_id}/file?path={made}"
    # Only that row says so.
    other = doc.by_id("create-kind-fabric-spec")
    assert not [n for n in other.iter() if "create-made" in n.attrs.get("class", "").split()]
    panel = parse(client.get(f"/partials/labs/{lab_id}/run").text)
    assert panel.find(role="link", name="Edit").attrs["href"] == f"/labs/{lab_id}/file?path={made}"


def test_a_failed_create_offers_no_edit(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_EXIT", "1")
    client.post(f"/labs/{lab_id}/run", data={"action": "scaffold", "kind": "site", "name": "s9"})
    finished(client, lab_id)
    assert (
        parse(client.get(f"/partials/labs/{lab_id}/run").text).find_all(role="link", name="Edit")
        == []
    )
    doc = parse(client.get(f"/labs/{lab_id}").text)
    assert not [n for n in doc.iter() if "create-made" in n.attrs.get("class", "").split()]


def test_lab_js_keeps_the_create_card_still_through_a_create():
    """The task panel sticks above while a Create runs and the body is redrawn when it ends:
    lab.js puts the Create card back where it was on screen."""
    lab_js = (Path(__file__).parents[2] / "fabricgym_studio/static/lab.js").read_text()
    assert "createAnchor" in lab_js and "window.scrollBy(0," in lab_js


def test_a_failed_create_keeps_its_name(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_EXIT", "1")
    form = {"action": "scaffold", "kind": "site", "name": "s9"}
    assert client.post(f"/labs/{lab_id}/run", data=form).status_code == 200
    finished(client, lab_id)
    section = _create_section(client.get(f"/labs/{lab_id}").text)
    assert "data-created-form" not in section.attrs


def test_lab_js_does_not_put_back_a_name_its_create_used():
    """R-F2-8: only that form's name, only while it is still the created name, once a run."""
    script = _script("lab.js")
    restore = script[
        script.index(
            'document.addEventListener("htmx:afterSettle", () => {\n  const body = document.getElementById("lab-body");\n  if (!createState'
        ) :
    ]
    restore = restore[: restore.index("\n});\n")]
    assert "data-created-run" in script and "createdRuns" in restore
    assert "kept.value === fresh.name" in restore and "kept.form === fresh.form" in restore
    assert 'kept.name === "name"' in restore  # only the name field, never its row's selects


# -- components and layout after F2


def _rule(selector: str) -> dict[str, str]:
    """The declarations of the one rule whose selector list holds ``selector``."""
    from tests.test_design_tokens import _rules

    (decls,) = [d for sels, d in _rules(_css()) if selector in sels]
    return decls


def _media(query: str) -> str:
    """The body of the stylesheet's ``@media <query>`` blocks, joined."""
    css, out, head = _css(), [], f"@media {query} {{"
    at = css.find(head)
    while at != -1:
        depth, i = 1, at + len(head)
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        out.append(css[at + len(head) : i - 1])
        at = css.find(head, i)
    return "\n".join(out)


def test_both_attention_dots_are_one_size():
    """M2: Build's mark (a ::after, which ``* { box-sizing }`` does not reach) and Deploy's
    span are one rule, and that rule sizes its border box: 12 px with 8 px of colour."""
    from tests.test_design_tokens import _rules

    build = '.stage:has(.stage-note[data-stale]) .command-btn[data-action="build"]::after'
    (sels,) = [sels for sels, _ in _rules(_css()) if ".attention-dot" in sels]
    assert build in sels  # one rule draws both
    dot = _rule(".attention-dot")
    assert dot["box-sizing"] == "border-box"
    assert dot["width"] == dot["height"] == "var(--size-attention)"


def test_a_file_node_in_a_files_table_has_no_box():
    """M3: in a 28 px dense row a node's outline touched the row's hairlines and its
    neighbours; a table's node is its icon and name alone."""
    decls = _rule(".files-table .node")
    assert decls["border"] == "0" and decls["padding"] == "0" and decls["background"] == "none"
    assert decls["height"] == "auto"


def test_a_pipeline_node_is_a_small_controls_height():
    """P2: a node is 28 px, the height of the quiet commands on its stage line."""
    decls = _rule(".node")
    assert decls["height"] == "var(--control-sm)"
    assert decls["padding"] == "0 var(--space-2)"


def _nodes(scope: Node) -> list[Node]:
    return [n for n in scope.iter() if "node" in _classes(n)]


def _glyphs(node: Node) -> list[str]:
    """The sprite icons drawn in ``node``, less a button's busy spinner (always there)."""
    spinners = [n for n in node.iter() if "btn-spinner" in _classes(n)]
    inside = {id(u) for sp in spinners for u in sp.iter()}
    return [
        u.attrs["href"].rpartition("#")[2]
        for u in node.iter()
        if u.tag == "use" and id(u) not in inside
    ]


def test_a_file_node_carries_its_kind_icon(client, workspace, desc):
    """S17 (R-F2-7): a written file's node leads with file-text, a generated one's with
    file (file-pen is the effect's); a missing file is words with no icon."""
    files = {**PIPELINE, "deployed-topology:fabric=x,site=s1": deployed_yaml("x")}
    del files["site-discovered:site=s1"]  # one missing file: "not discovered yet"
    lab_id, _ = new_lab(workspace, desc, files)
    doc = parse(client.get(f"/labs/{lab_id}").text)
    linked = [n for n in _nodes(doc) if n.tag == "a"]
    origins = {o for n in linked for o in _classes(n) if o in ("authored", "generated")}
    assert origins == {"authored", "generated"}  # both kinds are on the page
    for n in linked:
        want = "file-text" if "authored" in _classes(n) else "file"
        assert _glyphs(n) == [want], (n.text, _glyphs(n))
        assert n.find(tag="svg").attrs["aria-hidden"] == "true"  # the name is the link's
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    missing = [n for n in _nodes(region) if "missing" in _classes(n)]
    assert missing and all(_glyphs(n) == [] for n in missing)
    # The Files table's nodes are the same component.
    files = doc.find(role="region", name="Deployed Files Not Linked (1)")
    assert [_glyphs(n) for n in _nodes(files)] == [["file"]]


def test_a_file_node_is_text_coloured_and_underlined_on_hover_only():
    """S17 (R-F2-7): one cue for "opens", not three; a missing file has no edge."""
    node = _rule(".node")
    assert node["color"] == "var(--text)" and node["text-decoration"] == "none"
    assert _rule("a.node:hover")["text-decoration"] == "underline"
    missing = _rule(".node.missing")
    assert missing["border"] == "0" and missing["padding-left"] == "0"
    assert missing["color"] == "var(--text-muted)"


def test_move_to_workspace_is_a_quiet_button(client, workspace, desc):
    """S7: a row action is a quiet button, not a column of bordered ones."""
    lab_id, _ = new_lab(workspace, desc, {"credentials:name=c2": "two\n"})
    page = parse(client.get(f"/labs/{lab_id}").text)
    move = page.find(role="button", name="Move to Workspace")
    assert "btn-quiet" in _classes(move) and "btn-secondary" not in _classes(move)


def test_the_files_tables_give_the_file_its_room():
    """S8: File is 40% and Kind the widest kind's width; under 1024 px the row's Cleanup
    drops its shown phrase (its name and tip keep it), the action column narrows to Move
    to Workspace's, Kind to 8rem, and File and Note share the rest."""
    tokens = _script("tokens.css")
    assert "--size-files-kind: 9.5rem;" in tokens
    assert "--size-files-kind-narrow: 8rem;" in tokens
    assert "--size-files-action-narrow: 11rem;" in tokens
    from tests.test_design_tokens import _rules

    wide = [d for sels, d in _rules(_css()) if sels == [".files-table th:first-child"]]
    assert [d["width"] for d in wide] == ["40%", "auto"]  # the page's, then under 1024 px
    narrow = _media("(max-width: 1023px)")
    assert ".files-table .command-phrase { display: none; }" in narrow
    assert ".files-table th.actions { width: var(--size-files-action-narrow); }" in narrow
    assert ".files-table th.files-kind { width: var(--size-files-kind-narrow); }" in narrow
    assert ".files-table th:first-child { width: auto; }" in narrow


def test_cleanups_skeleton_dialog_shows_at_once():
    """S9: the dialog opens after its own 300 ms wait, "at once with a skeleton plan": its
    skeleton has no wait or fade of its own (the blocks' shimmer is theirs)."""
    assert _rule(".dialog .skeleton")["animation"] == "none"
    from tests.test_design_tokens import _rules

    blocks = [d for sels, d in _rules(_css()) if sels == [".skeleton-block"]]
    assert any("ui-shimmer" in d.get("animation", "") for d in blocks)


def test_copy_command_follows_the_command_text_in_the_lead(client, workspace, desc):
    """S10 (R-F2-6): the command line's Copy is in the lead after the command, inline as
    ui.copyable's is, so the toolbar group holds one Copy: the output's."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    client.post(f"/labs/{lab_id}/run", data={"action": "build", "fabric": "clos", "site": "s1"})
    finished(client, lab_id)
    (panel,) = parse(client.get(f"/partials/labs/{lab_id}/run").text).find_all(role="region")
    (toolbar,) = _of_class(panel, "well-toolbar")
    (lead,) = _of_class(toolbar, "well-toolbar-lead")
    copies = [b for b in toolbar.find_all(tag="button") if _glyphs(b) == ["copy"]]
    assert [b.name for b in copies] == ["Copy Command", "Copy"]
    command, output = copies
    assert _inside(command, lead) and not _inside(output, lead)
    lead_parts = [c for c in lead.children if isinstance(c, Node)]
    assert lead_parts[0].tag == "code" and _inside(command, lead_parts[1])
    # Inline flow, as .copyable's: the button follows the command's last line.
    assert _rule(".well-toolbar-lead:has(> .well-command)")["display"] == "block"
    assert _rule(".well-toolbar-lead > .well-command + *")["vertical-align"] == "middle"


def test_the_dialogs_user_values_are_stacked(client, workspace, desc):
    """S12: the user's values had their own label column, off the subject list's; a
    dialog's one or two fields put their labels above them, Update Command under them
    at the right edge."""
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    form = {"action": "deploy", "fabric": "clos", "site": "s1", "ssh_host": "host1"}
    dialog = dialog_of(client.post(f"/labs/{lab_id}/confirm", data=form).text)
    values = next(n for n in dialog.iter() if _matches(n, "form.user-values"))
    (grid,) = _of_class(values, "form-grid")
    assert "is-stacked" in _classes(grid)
    assert _rule(".form-grid.is-stacked .form-action")["align-self"] == "flex-end"


def test_a_form_errors_icon_sits_on_its_first_line():
    """P9: a long error wraps, and its icon stays on the first line, not the middle."""
    from tests.test_design_tokens import _rules

    (error,) = [d for sels, d in _rules(_css()) if sels == [".form-error"]]
    assert error["align-items"] == "flex-start"
    margin = _rule(".form-error > svg.icon")["margin-top"]
    assert margin == "calc((var(--lh-small) - var(--icon-sm)) / 2)"


def test_cleanup_plan_nodes_are_24_px_apart():
    """P11: a node's heading is nearer its own steps than the previous node's."""
    assert _rule(".dialog-body > .plan-node + .plan-node")["margin-top"] == "var(--space-5)"


def test_a_task_badge_is_a_flex_box_on_the_heads_line():
    """P14: an inline badge box sat in a 20 px line box, 1.5 px under the elapsed time."""
    assert _rule(".task-badge")["display"] == "inline-flex"


def test_a_stuck_running_panel_folds_its_output_and_keeps_the_page_still():
    """S1: while its host is stuck under the top bar, a running panel shows its head, bar
    and step line (Show Output brings the rest back); the folded height is kept as the
    host's margin, so the page under it does not move, and it opens again when the host
    is back in its place. Focus inside the output keeps it open."""
    js = _script("task.js")
    stuck = _function(js, "function stick(")
    assert 'host.toggleAttribute("data-stuck", true)' in stuck
    assert "setReserve(host, detail)" in stuck
    assert "detail.contains(document.activeElement)" in stuck
    unstick = _function(js, "function unstick(")
    assert "clearReserve(host)" in unstick
    # It reopens only an output it folded, and only while the panel still runs.
    assert 'if (s.state === "running" && s.toggle' in unstick
    # Show Output while stuck, by any route (a fold of the script's, or a Hide before the
    # host stuck), keeps the output open: the next scroll's stick does not fold it again.
    toggle = _function(js, "function toggleDetail(")
    assert "s.keptOpen = s.keptOpen || isStuck(host);" in toggle
    assert "if (s.folded) {" in toggle  # only the script's fold had a reserve to give back
    assert "if (s.folded || s.keptOpen ||" in stuck.splitlines()[1]  # stick's early return
    # An ended panel no longer sticks: its reserve goes.
    ended = js[js.index("if (ENDED.has(doc.state)) {") :]
    assert "clearReserve(panel.parentElement);" in ended[: ended.index("if (doc.duration")]
    # A resize while folded measures the reserve again (the output wraps anew).
    assert "setReserve(host, detail)" in _function(js, "function watchSticky(")
    reserve = _function(js, "function setReserve(")
    assert "--stuck-reserve" in reserve and "detail.hidden = false;" in reserve
    clear = _function(js, "function clearReserve(")
    assert 'host.removeAttribute("data-stuck")' in clear
    assert '.removeProperty("--stuck-reserve")' in clear
    assert _rule("[data-sticky-host][data-stuck]")["margin-bottom"] == "var(--stuck-reserve)"


def test_the_create_cards_fields_and_buttons_are_one_height(client, workspace, desc):
    """M4: the Pipeline row's selects are each a 32 px box holding their label (one left
    edge for the field column), sharing the column equally, and the card's commands are
    32 px, as its fields are."""
    lab_id, _ = _two_spec_lab(workspace, desc)
    card = _create_card(client.get(f"/labs/{lab_id}").text)
    pipeline = _rows(card)[0]
    selects = pipeline.find_all(tag="select")
    boxes = [s.parent for s in selects]
    assert all(b.tag == "label" and "inline-field" in _classes(b) for b in boxes)
    shown = [next(n for n in b.iter() if "inline-field-label" in _classes(n)) for b in boxes]
    assert [n.text for n in shown] == ["Pipeline Spec", "Pipeline Site"]
    assert [field_label(s) for s in selects] == ["Pipeline Spec", "Pipeline Site"]
    commands = [b for r in _rows(card) for b in r.find_all(role="button")]
    assert commands and all("btn-md" in _classes(b) for b in commands)
    assert all("command-quiet" in _classes(b) for b in commands)  # still the page's strength


def _prepare(workspace, desc, files, action, form):
    from fabricgym_studio.lab.actions import prepare
    from fabricgym_studio.lab.pipelines import build_view, scan

    _, root = new_lab(workspace, desc, files)
    lab = next(lab for lab in list_labs(workspace, desc)[0] if lab.root == root)
    scanned = scan(lab, desc)
    return prepare(action, form, lab, desc, scanned, build_view(scanned, desc))


def test_build_passes_the_bound_files_name(workspace, desc):
    files = {**PIPELINE, "bound-topology:fabric=clos,site=s1": bound_yaml("custom")}
    argv = _prepare(workspace, desc, files, "build", {"fabric": "clos", "site": "s1"}).argv
    i = argv.index("--name")
    assert argv[i : i + 2] == ["--name", "custom"]


def test_new_pipeline_build_passes_no_name(workspace, desc):
    files = {k: v for k, v in PIPELINE.items() if not k.startswith(("bound", "deployed"))}
    argv = _prepare(workspace, desc, files, "build", {"fabric": "clos", "site": "s1"}).argv
    assert "--name" not in argv


def test_preview_needs_a_bound_file(workspace, desc):
    from fabricgym_studio.lab.actions import ActionError

    files = {k: v for k, v in PIPELINE.items() if not k.startswith(("bound", "deployed"))}
    with pytest.raises(ActionError, match="no pipeline for"):
        _prepare(workspace, desc, files, "preview", {"fabric": "clos", "site": "s1"})


def test_preview_runs_the_preview_argv(workspace, desc):
    p = _prepare(workspace, desc, PIPELINE, "preview", {"fabric": "clos", "site": "s1"})
    assert p.argv[-1] == "--print" and "--name" in p.argv


# Rebuild preview on the page: the Bound stage's
# Preview, filled in by the status partial, and the dialog it opens.

PREVIEW_ROWS = {
    "clos": "stale",
    "leafspine": "adopted",
    "same": "current",
    "lost": "unresolvable",
    "broken": "error",
}


def static_digest(name: str) -> str:
    """The content hash the studio puts in a vendored editor file's URL."""
    body = (FIXTURES.parents[2] / "fabricgym_studio/static/vendor/editor" / name).read_bytes()
    return hashlib.sha256(body).hexdigest()[:10]


def preview_lab(workspace, desc):
    """A lab with one pipeline per check status in ``PREVIEW_ROWS``, all at site s1."""
    files = {k: v for k, v in PIPELINE.items() if not k.startswith(("bound", "deployed"))}
    for fabric in PREVIEW_ROWS:
        files[f"fabric-spec:fabric={fabric}"] = f"fabric: {fabric}\n"
        files[f"bound-topology:fabric={fabric},site=s1"] = bound_yaml(fabric)
    return new_lab(workspace, desc, files)


def check_says(monkeypatch, rows: list[dict], rebuilt: str = "") -> None:
    """The fake ``fabricgym`` prints ``rows`` for the out-of-date check and ``rebuilt`` for
    a preview (``--print``)."""
    monkeypatch.setenv("FAKE_MODE", "json")
    by = {"--print": rebuilt, "build-status": json.dumps(rows)}
    monkeypatch.setenv("FAKE_STDOUT_BY", json.dumps(by))


def preview_slots(page: Node) -> dict[str, Node]:
    """Each pipeline's Preview slot on the page, by the pipeline's label."""
    out = {}
    for section in page.iter():
        if "pipeline" not in section.attrs.get("class", "").split() or section.tag != "section":
            continue
        label = section.by_id(section.attrs["aria-labelledby"]).text
        (slot,) = [n for n in section.iter() if n.attrs.get("id", "").endswith("-preview")]
        out[label] = slot
    return out


def preview_buttons(client, lab_id: str) -> dict[str, Node]:
    """The Preview button the status partial puts in each pipeline's slot, by label."""
    slots = preview_slots(parse(client.get(f"/labs/{lab_id}").text))
    body = parse(client.get(f"/partials/labs/{lab_id}/status").text)
    out = {}
    for label, slot in slots.items():
        assert slot.children == [], "the page draws the slot empty"
        filled = body.by_id(slot.attrs["id"])
        found = (
            [n for n in filled.iter() if n.attrs.get("data-action") == "preview"] if filled else []
        )
        if found:
            assert filled.attrs["hx-swap-oob"] == "true"
            (out[label],) = found
    return out


def test_status_offers_preview_for_stale_and_adopted(client, workspace, desc, monkeypatch):
    lab_id, _ = preview_lab(workspace, desc)
    rows = [{"label": f"{f}@s1", "status": s, "reason": None} for f, s in PREVIEW_ROWS.items()]
    check_says(monkeypatch, rows)
    found = preview_buttons(client, lab_id)
    assert sorted(found) == ["clos@s1", "leafspine@s1"]
    for label, b in found.items():
        assert b.attrs["hx-get"] == f"/partials/labs/{lab_id}/preview"
        assert b.attrs["hx-target"] == "#command-dialog"
        assert vals_of(b) == {"fabric": label.split("@")[0], "site": "s1"}
        # The local level's colour and icon, worded "writes nothing" (§12.5).
        assert b.attrs["data-effect"] == "local"
        assert b.name == "Preview: writes nothing"


def test_stale_deployed_file_alone_offers_no_preview(client, workspace, desc, monkeypatch):
    # The header says out of date for a stale deployed file, but the bound file is current:
    # a rebuild would change nothing, so there is nothing to preview.
    files = {
        **PIPELINE,
        "deployed-topology:fabric=clos,site=s1": deployed_yaml(bound_hash="0" * 64),
    }
    lab_id, _ = new_lab(workspace, desc, files)
    check_says(monkeypatch, [{"label": "clos@s1", "status": "current", "reason": None}])
    assert preview_buttons(client, lab_id) == {}


def test_read_only_status_still_offers_preview(make_client, workspace, desc, monkeypatch):
    client = make_client(host="0.0.0.0", lab_command=FAKE)
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    check_says(monkeypatch, [{"label": "clos@s1", "status": "stale", "reason": None}])
    assert list(preview_buttons(client, lab_id)) == ["clos@s1"]


def test_no_preview_button_without_description_preview(client, workspace, desc, monkeypatch):
    def no_preview(raw):
        (bound,) = [k for k in raw["kinds"] if k["kind"] == "bound-topology"]
        del bound["preview"]

    install_description(workspace, no_preview)
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    check_says(monkeypatch, [{"label": "clos@s1", "status": "stale", "reason": None}])
    assert preview_buttons(client, lab_id) == {}


def preview_dialog(client, lab_id: str) -> Node:
    response = client.get(
        f"/partials/labs/{lab_id}/preview", params={"fabric": "clos", "site": "s1"}
    )
    assert response.status_code == 200, response.text
    return dialog_of(response.text)


def accept_form(dialog: Node) -> Node:
    (form,) = [
        n
        for n in dialog.iter()
        if n.tag == "form" and n.attrs.get("hx-post", "").endswith("/accept")
    ]
    return form


def test_dialog_has_accept_form_fields(client, workspace, desc, monkeypatch):
    from fabricgym_studio.lab.preview import fingerprint

    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    rebuilt = bound_yaml() + "# rebuilt\n"
    check_says(monkeypatch, [{"label": "clos@s1", "status": "stale", "reason": None}], rebuilt)
    dialog = preview_dialog(client, lab_id)
    assert dialog.attrs["data-effect"] == "local"
    assert dialog.name == "Preview clos@s1: this writes nothing"
    form = accept_form(dialog)
    assert form.attrs["hx-post"] == f"/labs/{lab_id}/accept"
    assert form.attrs["hx-target"] == "#command-output"  # as Build's own button
    fields = {n.attrs["name"]: n.attrs["value"] for n in form.iter() if n.tag == "input"}
    assert fields == {
        "fabric": "clos",
        "site": "s1",
        "fingerprint": fingerprint(bound_yaml(), rebuilt),
    }
    (submit,) = [b for b in form.find_all(role="button") if b.attrs.get("type") == "submit"]
    assert submit.attrs["data-action"] == "build" and submit.name == "Accept: writes a local file"
    assert not any(n.attrs.get("name") == "drop_adopted" for n in form.iter())
    # The diff's mount, with where the editor bundle lives, and Cancel beside Accept.
    # The bundle's URLs carry their content hash, so a browser holding an older bundle (one
    # without the diff view) fetches the new one; the base is where its workers live.
    (mount,) = [n for n in dialog.iter() if "data-preview-diff" in n.attrs]
    assert mount.attrs["data-editor-base"] == "/static/vendor/editor/"
    for name, attr in (("editor.js", "data-editor-js"), ("editor.css", "data-editor-css")):
        assert mount.attrs[attr] == f"/static/vendor/editor/{name}?v={static_digest(name)}"
    assert dialog.find(role="button", name="Cancel").attrs.get("data-close-dialog") == ""


def test_adopted_dialog_shows_warning_and_button(client, workspace, desc, monkeypatch):
    from fabricgym_studio.lab.preview import ADOPTED_BUTTON, ADOPTED_WARNING

    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    rows = [{"label": "clos@s1", "status": "adopted", "reason": "holds adopted L3"}]
    check_says(monkeypatch, rows, bound_yaml() + "# rebuilt\n")
    dialog = preview_dialog(client, lab_id)
    form = accept_form(dialog)
    # First a plain Accept that saves nothing: it reveals the warning and the second button.
    (first,) = form.find_all(role="button")
    assert first.name == "Accept: writes a local file"
    assert first.attrs["type"] == "button" and "data-reveal-adopted" in first.attrs
    (warning,) = [n for n in dialog.iter() if "data-adopted-step" in n.attrs]
    assert warning.hidden and ADOPTED_WARNING in warning.raw_text
    (ack,) = [n for n in form.iter() if n.attrs.get("name") == "drop_adopted"]
    assert ack.attrs["value"] == "1" and ack.attrs["type"] == "submit"
    assert ADOPTED_BUTTON in ack.raw_text
    assert ack not in form.find_all(role="button")  # hidden until Accept is pressed


def test_adopted_refused_dialog_has_the_warning_shown(client, workspace, desc, monkeypatch):
    from fabricgym_studio.lab.preview import ADOPTED_BUTTON, ADOPTED_WARNING

    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    rows = [{"label": "clos@s1", "status": "adopted", "reason": None}]
    check_says(monkeypatch, rows, bound_yaml() + "# rebuilt\n")
    text = preview_dialog(client, lab_id)
    fp = next(n for n in text.iter() if n.attrs.get("name") == "fingerprint").attrs["value"]
    refused = client.post(
        f"/labs/{lab_id}/accept", data={"fabric": "clos", "site": "s1", "fingerprint": fp}
    )
    assert refused.status_code == 409
    dialog = dialog_of(refused.text)
    assert ADOPTED_WARNING in dialog.text  # shown at once: Accept was pressed already
    (ack,) = accept_form(dialog).find_all(role="button")
    assert ack.attrs.get("name") == "drop_adopted" and ADOPTED_BUTTON in ack.name


def test_read_only_dialog_has_no_accept(make_client, workspace, desc, monkeypatch):
    from fabricgym_studio.lab.preview import ADOPTED_BUTTON, ADOPTED_WARNING

    client = make_client(host="0.0.0.0", lab_command=FAKE)
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    rows = [{"label": "clos@s1", "status": "adopted", "reason": None}]
    check_says(monkeypatch, rows, bound_yaml() + "# rebuilt\n")
    dialog = preview_dialog(client, lab_id)
    assert not any(n.tag == "form" for n in dialog.iter())
    assert [b.name for b in dialog.find_all(role="button")] == ["Cancel"]
    assert ADOPTED_WARNING in dialog.text  # the consequence is shown, read-only or not
    assert ADOPTED_BUTTON not in dialog.raw_text
    assert any("data-preview-diff" in n.attrs for n in dialog.iter())  # the diff still shows


def test_dialog_escapes_file_text(client, workspace, desc, monkeypatch):
    files = {**PIPELINE, "bound-topology:fabric=clos,site=s1": bound_yaml() + "# </script><b>x\n"}
    lab_id, _ = new_lab(workspace, desc, files)
    check_says(monkeypatch, [{"label": "clos@s1", "status": "stale", "reason": None}], bound_yaml())
    response = client.get(
        f"/partials/labs/{lab_id}/preview", params={"fabric": "clos", "site": "s1"}
    )
    assert response.status_code == 200
    assert "</script><b>" not in response.text
    assert response.text.count("</script>") == 1
    assert "<b>" not in response.text


BUILD_FORM = {"fabric": "clos", "site": "s1"}


def bound_file(workspace: Path, desc: Description, lab_id: str) -> Path:
    (lab,) = [lab for lab in list_labs(workspace, desc)[0] if lab.id == lab_id]
    return lab.fabric_dir / rel(desc, "bound-topology", fabric="clos", site="s1")


def test_build_of_an_unparseable_bound_file_runs_with_the_specs_name(workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    bound_file(workspace, desc, lab_id).write_text("name: [unclosed\n")
    (lab,) = [lab for lab in list_labs(workspace, desc)[0] if lab.id == lab_id]
    files = scan(lab, desc)
    argv = prepare("build", BUILD_FORM, lab, desc, files, build_view(files, desc)).argv
    assert "build" in argv and "--name" not in argv


def test_a_required_field_placeholder_on_an_unreadable_bound_file_still_refuses(workspace):
    def require_name(raw):
        bound = next(k for k in raw["kinds"] if k["kind"] == "bound-topology")
        for key in ("producer", "preview"):
            bound[key]["placeholders"]["name"]["optional"] = False

    install_description(workspace, require_name)
    strict = load_description(workspace)
    lab_id, _ = new_lab(workspace, strict, PIPELINE)
    bound_file(workspace, strict, lab_id).write_text("name: [unclosed\n")
    (lab,) = [lab for lab in list_labs(workspace, strict)[0] if lab.id == lab_id]
    files = scan(lab, strict)
    with pytest.raises(ArgvError, match="name"):
        prepare("build", BUILD_FORM, lab, strict, files, build_view(files, strict))


def test_a_local_pipeline_names_the_built_in_site_and_pairs_an_example_spec(
    client, workspace, desc, monkeypatch
):
    # A containerlab fabric's bound file names no site: it is the description's default
    # site, which has no file. Its spec is a shipped example, a spec like any other.
    lab_id, root = new_lab(workspace, desc, {"bound-topology:fabric=clos,site=local": bound_yaml()})
    example = root / desc.lab_dir_subdir / "examples" / "clos.yaml"
    example.parent.mkdir(parents=True)
    example.write_text("fabric: clos\n")
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", '[{"label": "clos", "status": "stale"}]')
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    st = stages(region)
    inputs = " ".join(st["Inputs"].text.split())
    assert "examples/clos.yaml" in inputs
    assert "built-in site local" in inputs and "no site file" not in inputs
    assert "data-warn" not in st["Inputs"].attrs
    # Build is on once the check answers (stale here): there is a spec to build from.
    assert (
        "disabled"
        not in _oob_build(parse(client.get(f"/partials/labs/{lab_id}/status").text)).attrs
    )
    # The built-in site is not discovered: no Discover, and no "not discovered yet".
    assert not in_stage(st["Inputs"], "discover") and "not discovered yet" not in inputs


# --- Build and Deploy are offered only when they would do something ---

UP_TO_DATE = "Up to date: a rebuild writes the same topology"
CHECKING = "Checking whether a rebuild would change it"
DEPLOYED_OFF = "Deployed: clean up first to deploy again"
REDEPLOY_NOTE = "the deployed fabric is out of date until you clean up and deploy again"


def _checked(client, workspace, desc, monkeypatch, status, files=None):
    lab_id, _ = new_lab(workspace, desc, files or PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", f'[{{"label": "clos@s1", "status": "{status}"}}]')
    return lab_id, parse(client.get(f"/partials/labs/{lab_id}/status").text)


def _oob_build(body: Node) -> Node:
    (build,) = [n for n in body.find_all(role="button") if n.attrs.get("data-action") == "build"]
    assert any(a.attrs.get("hx-swap-oob") == "true" for a in ancestors(build))
    return build


def test_build_is_off_while_the_check_runs(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    (build,) = in_stage(stages(region)["Bound"], "build")
    assert "disabled" in build.attrs
    assert CHECKING in build.parent.description


def test_an_up_to_date_bound_file_has_build_off_saying_why(client, workspace, desc, monkeypatch):
    _, body = _checked(client, workspace, desc, monkeypatch, "current")
    build = _oob_build(body)
    assert "disabled" in build.attrs and UP_TO_DATE in build.parent.description


def test_a_stale_bound_file_has_build_on_and_says_the_deploy_goes_out_of_date(
    client, workspace, desc, monkeypatch
):
    _, body = _checked(client, workspace, desc, monkeypatch, "stale")
    build = _oob_build(body)
    assert "disabled" not in build.attrs
    assert REDEPLOY_NOTE in (build.description or "").lower()


def test_a_stale_bound_file_with_no_deploy_says_nothing_of_one(
    client, workspace, desc, monkeypatch
):
    files = {k: v for k, v in PIPELINE.items() if not k.startswith("deployed-topology")}
    _, body = _checked(client, workspace, desc, monkeypatch, "stale", files)
    build = _oob_build(body)
    assert "disabled" not in build.attrs
    assert REDEPLOY_NOTE not in (build.description or "").lower()


def test_a_failed_check_leaves_build_on(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "no status for you")
    monkeypatch.setenv("FAKE_EXIT", "1")
    build = _oob_build(parse(client.get(f"/partials/labs/{lab_id}/status").text))
    assert "disabled" not in build.attrs


def test_a_pipeline_with_no_spec_keeps_build_off_after_the_check(
    client, workspace, desc, monkeypatch
):
    lab_id = _no_spec_lab(client, workspace, desc, monkeypatch)
    build = _oob_build(parse(client.get(f"/partials/labs/{lab_id}/status").text))
    assert "disabled" in build.attrs and "No spec file to build from" in build.parent.description


def test_a_deployed_pipeline_says_so_and_has_deploy_off(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    deployed = stages(region)["Deployed"]
    assert "deployed" in [
        n.text for n in deployed.iter() if "tag" in n.attrs.get("class", "").split()
    ]
    (deploy,) = in_stage(deployed, "deploy")
    assert "disabled" in deploy.attrs and DEPLOYED_OFF in deploy.parent.description
    (cleanup,) = in_stage(deployed, "cleanup")
    assert "disabled" not in cleanup.attrs


def test_a_destroyed_deploy_can_deploy_again(client, workspace, desc):
    files = dict(PIPELINE)
    files["deployed-topology:fabric=clos,site=s1"] = deployed_yaml(state="destroyed")
    lab_id, _ = new_lab(workspace, desc, files)
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    deployed = stages(region)["Deployed"]
    (deploy,) = in_stage(deployed, "deploy")
    assert "disabled" not in deploy.attrs
    tags = [n.text for n in deployed.iter() if "tag" in n.attrs.get("class", "").split()]
    assert "destroyed" in tags and "deployed" not in tags


def test_a_failed_deploy_also_needs_a_cleanup_first(client, workspace, desc):
    files = dict(PIPELINE)
    files["deployed-topology:fabric=clos,site=s1"] = deployed_yaml(state="failed")
    lab_id, _ = new_lab(workspace, desc, files)
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    (deploy,) = in_stage(stages(region)["Deployed"], "deploy")
    assert "disabled" in deploy.attrs


# --- Mark Destroyed: core's forget, for a deploy cleanup cannot remove ---

FORGET_PLAN = {
    "deployed": "clos@s1",
    "platform": "containerlab",
    "forget": True,
    "steps": [
        {"node": None, "action": "remove-lab", "summary": "Removes lab clab-clos.", "commands": []}
    ],
}


def _forget_form():
    return {"action": "forget", "fabric": "clos", "site": "s1", "label": "clos@s1"}


def test_a_live_deploy_offers_mark_destroyed_beside_cleanup(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    (region,) = pipeline_regions(client.get(f"/labs/{lab_id}").text)
    deployed = stages(region)["Deployed"]
    (forget,) = in_stage(deployed, "forget")
    assert forget.find(text="Mark Destroyed") is not None
    assert "disabled" not in forget.attrs
    # It is never offered for a deploy already destroyed.
    files = dict(PIPELINE)
    files["deployed-topology:fabric=clos,site=s1"] = deployed_yaml(state="destroyed")
    other, _ = new_lab(workspace, desc, files, name="lab2")
    (region,) = pipeline_regions(client.get(f"/labs/{other}").text)
    assert not in_stage(stages(region)["Deployed"], "forget")


def test_mark_destroyed_confirms_with_what_is_left_as_it_is(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", json.dumps(FORGET_PLAN))
    dialog = dialog_of(client.post(f"/labs/{lab_id}/confirm", data=_forget_form()).text)
    text = " ".join(dialog.text.split())
    assert dialog.find(role="heading", name="Left As It Is (containerlab)") is not None
    assert "Removes lab clab-clos." in text
    assert "--forget" in text and "--yes" in text
    # Its confirm is offered, named for what it does.
    confirm = [b for b in dialog.find_all(role="button") if b.attrs.get("data-action") == "forget"]
    assert confirm and confirm[0].find(text="Mark clos@s1 Destroyed") is not None


def test_mark_destroyed_without_a_plan_warns_and_is_still_offered(
    client, workspace, desc, monkeypatch
):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    no_plan = {"deployed": "clos@s1", "steps": [], "plan_error": "docker is down", "forget": True}
    monkeypatch.setenv("FAKE_STDOUT", json.dumps(no_plan))
    dialog = dialog_of(client.post(f"/labs/{lab_id}/confirm", data=_forget_form()).text)
    assert "docker is down" in dialog.text
    assert [b for b in dialog.find_all(role="button") if b.attrs.get("data-action") == "forget"]


def test_mark_destroyed_runs_cores_forget(client, workspace, desc, monkeypatch, tmp_path):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", json.dumps(FORGET_PLAN))
    dialog = dialog_of(client.post(f"/labs/{lab_id}/confirm", data=_forget_form()).text)
    (confirm,) = [
        b
        for b in dialog.find_all(role="button")
        if b.attrs.get("data-action") == "forget" and "disabled" not in b.attrs
    ]
    vals = json.loads(confirm.attrs["hx-vals"])
    assert vals["confirmed"]
    monkeypatch.setenv("FAKE_MODE", "exit")
    assert client.post(f"/labs/{lab_id}/run", data=vals).status_code == 200
    run = finished(client, lab_id)
    assert run.argv[:5] == ["cleanup", "fabric", "-t", "clos@s1", "--forget"]


# A command stopped by a plugin namespace change (plugin-namespaces.md#d8, R4).

NAMESPACE_TEXT = (
    "error: fabricgym-otg now declares namespace 'other'; it declared 'otg'\n"
    "    fabricgym plugins accept fabricgym-otg\n"
)


def test_a_command_stopped_by_a_namespace_change_says_how_to_accept_it(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    code = desc.plugin_namespace_changed_exit
    ended_run(client, lab_id, code, NAMESPACE_TEXT.encode())
    page = client.get(f"/partials/labs/{lab_id}/run").text
    assert "Plugin namespace changed" in page and "exit 4" not in page
    assert "fabricgym plugins accept fabricgym-otg" in page  # the command's own output
    assert "in a terminal" in page
    assert "plugins accept" not in " ".join(
        n.attrs.get("hx-post", "") for n in parse(page).find_all(tag="button")
    )


def test_another_exit_code_is_still_a_plain_failure(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    ended_run(client, lab_id, 2, b"boom\n")
    page = client.get(f"/partials/labs/{lab_id}/run").text
    assert "exit 2" in page and "namespace" not in page.lower()


def test_without_the_published_code_exit_4_is_a_plain_failure(client, workspace, desc):
    import dataclasses

    import fabricgym_studio.lab_page_routes as routes

    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    run = ended_run(client, lab_id, 4, b"boom\n")
    lab = SimpleNamespace(id=lab_id, name="lab1")
    older = SimpleNamespace(desc=dataclasses.replace(desc, plugin_namespace_changed_exit=None))
    assert routes.command_task(older, lab, run).reason == "exit 4"  # type: ignore[arg-type]
    current = SimpleNamespace(desc=desc)
    assert routes.command_task(current, lab, run).reason == "plugin namespace changed"  # type: ignore[arg-type]


# -- each pipeline collapses ---------------------------------------------

TWO_PIPELINES = {
    **PIPELINE,
    "bound-topology:fabric=leaf,site=s1": bound_yaml("leaf"),
    "fabric-spec:fabric=leaf": "fabric: leaf\n",
}


def _pipeline_cards(doc):
    return [n for n in doc.iter() if n.tag == "section" and "pipeline" in _classes(n)]


def _details_of(card):
    (details,) = [
        n for n in card.iter() if n.tag == "details" and "pipeline-details" in _classes(n)
    ]
    return details


def test_a_lone_pipeline_is_drawn_open(client, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    (card,) = _pipeline_cards(parse(client.get(f"/labs/{lab_id}").text))
    assert "open" in _details_of(card).attrs


def test_pipelines_are_drawn_closed_when_there_are_several(client, workspace, desc):
    """Each pipeline is a collapsible section: its summary is the card's header (its name and
    status), the stages below it. With more than one, they start closed."""
    lab_id, _ = new_lab(workspace, desc, TWO_PIPELINES)
    cards = _pipeline_cards(parse(client.get(f"/labs/{lab_id}").text))
    assert len(cards) == 2
    for card in cards:
        details = _details_of(card)
        assert "open" not in details.attrs
        (summary,) = [n for n in details.iter() if n.tag == "summary"]
        assert "pipeline-header" in _classes(summary)
        assert summary.find(tag="h3") is not None
        # Closed, the summary still says how the pipeline stands: its status badge.
        assert [n for n in summary.iter() if "badge" in _classes(n)]
        # The stages are inside the details, below the summary.
        stages = [n for n in details.iter() if n.tag == "ol" and "stages" in _classes(n)]
        assert len(stages) == 1 and stages[0] not in list(summary.iter())


def test_lab_js_remembers_which_pipelines_are_open():
    """A command redraws #lab-body: what the user opened or closed is put back (and kept for
    the session); untouched pipelines follow the rule, open only when the lab has one."""
    lab_js = (Path(__file__).parents[2] / "fabricgym_studio/static/lab.js").read_text()
    block = lab_js[lab_js.index("// Pipelines collapse") :]
    assert 'closest("details.pipeline-details > summary.pipeline-header")' in block
    assert "sessionStorage.setItem(PIPELINES_KEY" in block
    assert 'document.addEventListener("htmx:afterSettle", applyPipelineOpen);' in block
    assert "const lone = cards.length === 1;" in block
