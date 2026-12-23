"""The Labs page, Add Lab, the out-of-date counts and the Installation section."""

from __future__ import annotations

import json
import shutil
import sys
from html import unescape
from pathlib import Path
from types import SimpleNamespace

import pytest
from fabricgym import installation

from fabricgym_studio.lab.description import load_description
from fabricgym_studio.lab.labs import add_lab
from fabricgym_studio.lab_routes import NO_CHECK
from fabricgym_studio.security import NOT_LOOPBACK, is_loopback
from tests.a11y import Node, parse, table_rows
from tests.lab.conftest import FIXTURES, install_description

FAKE = FIXTURES / "fake_fabricgym.py"


POLL = "labs-counts-poll"
"""The counts partial's poller: its own out-of-band swap, set aside from the cells."""


def oob(body: str) -> dict[str, Node]:
    """The counts partial's out-of-band status cells, by id; each must carry hx-swap-oob."""
    cells = {
        n.attrs["id"]: n
        for n in parse(body).iter()
        if n.attrs.get("hx-swap-oob") == "true" and n.attrs["id"] != POLL
    }
    assert all(i.startswith("lab-status-") for i in cells), cells
    return cells


def others(body: str) -> list[Node]:
    """The counts partial's cells for every lab but the Workspace."""
    return [c for i, c in oob(body).items() if i != "lab-status-workspace"]


ROWS = (
    '[{"label": "a@s1", "status": "stale", "reason": null},'
    ' {"label": "b@s1", "status": "current", "reason": null},'
    ' {"label": "c@s1", "status": "stale", "reason": null},'
    ' {"label": "d@s1", "status": "adopted", "reason": null}]'
)


@pytest.fixture
def workspace(tmp_path, monkeypatch) -> Path:
    """A workspace holding the fixture description, which ``installation.current`` returns."""
    ws = tmp_path / "ws"
    boot = tmp_path / "boot"
    (ws / "config").mkdir(parents=True)
    (ws / "fabric").mkdir()
    boot.mkdir()
    install_description(ws)
    monkeypatch.setattr(
        installation, "current", lambda: SimpleNamespace(workspace=ws, bootstrap_dir=boot)
    )
    monkeypatch.setattr("fabricgym_studio.lab_routes.version_warning", lambda d: None)
    return ws


def lab_path(workspace: Path, name: str) -> Path:
    """Where lab ``name`` lives: beside the workspace, as labs may not nest inside it."""
    return workspace.parent / "labs" / name


@pytest.fixture
def client(make_client, workspace):
    return make_client(lab_command=(sys.executable, str(FAKE)))


def test_is_loopback():
    for host in ("127.0.0.1", "127.9.9.9", "::1", "localhost", "LOCALHOST"):
        assert is_loopback(host), host
    for host in (
        "0.0.0.0",
        "::",
        "",
        "192.0.2.5",
        "lab1.example",
        "127.0.0.1.example",
        "::2",
        "::ffff:127.0.0.1",  # Python 3.12 and 3.13 disagree on this one; it is refused
        "[::ffff:127.0.0.1]",
    ):
        assert not is_loopback(host), host


def test_labs_tab_in_top_bar(client):
    nav = parse(client.get("/labs").text).find(role="navigation", name="Main")
    assert nav.find(role="link", name="Labs").attrs["aria-current"] == "page"
    nav = parse(client.get("/methodologies").text).find(role="navigation", name="Main")
    assert "aria-current" not in nav.find(role="link", name="Labs").attrs


def test_labs_page_lists_workspace_and_labs(client, workspace):
    desc = load_description(workspace)
    add_lab(workspace, desc, str(lab_path(workspace, "lab1")))
    add_lab(workspace, desc, str(lab_path(workspace, "lab2")))
    page = client.get("/labs").text
    assert page.index("Workspace") < page.index("lab1") < page.index("lab2")
    assert str(lab_path(workspace, "lab1").resolve()) in page
    # Each lab's out-of-date cell is filled in later by the counts partial.
    assert 'hx-get="/partials/labs/counts"' in page
    assert 'hx-trigger="load"' in page


def test_lab_with_a_problem_is_listed_with_it(client, workspace):
    desc = load_description(workspace)
    add_lab(workspace, desc, str(lab_path(workspace, "lab1")))
    shutil.rmtree(lab_path(workspace, "lab1") / desc.lab_dir_subdir)
    (table,) = parse(client.get("/labs").text).find_all(role="table")
    rows = {r["Lab"].find(role="link").name: r for r in table_rows(table)}
    problem = f"has no {desc.labs_file().lab_list.requires_subdir}/ subdirectory"
    # The status names the problem; its reason is written out with it, not in a title.
    assert rows["lab1"]["Status"].find(text="Subdirectory missing")
    assert problem in rows["lab1"]["Status"].text


def test_unparsable_labs_file_is_named_and_linked(client, workspace):
    (workspace / "config" / "labs.yaml").write_text("lab_dirs: [unclosed\n")
    doc = parse(client.get("/labs").text)
    (banner,) = [a for a in doc.find(tag="main").find_all(role="alert") if "YAML" in a.text]
    assert "does not parse as YAML" in banner.text
    # The banner's action is the link to the file.
    link = banner.find(role="link", name="Open the Labs File")
    assert link.attrs["href"] == "/labs/installation/file?path=config/labs.yaml"


def test_missing_description_explains_setup(make_client, tmp_path, monkeypatch):
    ws = tmp_path / "bare"
    ws.mkdir()
    monkeypatch.setattr(
        installation, "current", lambda: SimpleNamespace(workspace=ws, bootstrap_dir=tmp_path)
    )
    response = make_client().get("/labs")
    assert response.status_code == 200
    doc = parse(response.text)
    doc.find(role="heading", name="Labs")
    (alert,) = doc.find(tag="main").find_all(role="alert")
    assert "The Labs tab cannot work yet" in alert.text
    assert "fabricgym setup" in alert.text
    assert "fabricgym-schema.json" in alert.text
    assert "Add Lab" not in response.text


def test_no_installation_explains_setup(make_client, monkeypatch):
    def none():
        raise installation.NoInstallationError("no installation found")

    monkeypatch.setattr(installation, "current", none)
    response = make_client().get("/labs")  # app creation does not need an installation
    assert response.status_code == 200
    assert "no installation found" in response.text
    assert "fabricgym setup" in response.text


def test_counts_without_an_installation_is_an_error_card(make_client, monkeypatch):
    def none():
        raise installation.NoInstallationError("no installation found")

    monkeypatch.setattr(installation, "current", none)
    response = make_client().get("/partials/labs/counts")
    assert response.status_code == 503
    assert "no installation found" in response.text


def test_version_warning_banner(make_client, workspace, monkeypatch):
    monkeypatch.setattr(
        "fabricgym_studio.lab_routes.version_warning", lambda d: "written by FabricGym 0.0.1"
    )
    doc = parse(make_client().get("/labs").text)
    (note,) = [n for n in doc.find_all(role="status") if "written by" in n.text]
    assert note.text == "written by FabricGym 0.0.1"
    assert doc.find(tag="main").find_all(role="alert") == []  # a warning, not an error
    assert (
        doc.find(role="dialog", name="Add Lab").find(role="button", name="Add Lab").attrs["type"]
        == "submit"
    )


def test_add_lab_creates_and_lists(client, workspace):
    new = lab_path(workspace, "newlab")
    response = client.post("/labs", data={"path": str(new)}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/labs"
    assert new.is_dir()
    assert "newlab" in client.get("/labs").text
    assert str(new) in (workspace / "config" / "labs.yaml").read_text()


def test_add_lab_existing_path_shows_error(client, workspace):
    taken = lab_path(workspace, "taken")
    taken.mkdir(parents=True)
    response = client.post("/labs", data={"path": str(taken)})
    assert response.status_code == 400
    doc = parse(response.text)
    (alert,) = doc.find(tag="main").find_all(role="alert")
    assert "exists" in alert.text
    assert f'value="{taken}"' in response.text  # the form keeps what was typed
    # Posted plainly (no script), the page comes back with its dialog drawn open.
    assert "open" in doc.find(role="dialog", name="Add Lab").attrs
    assert not (workspace / "config" / "labs.yaml").exists()


@pytest.mark.parametrize("name", ["rack-1.2", "me@x", "-x"])
def test_add_lab_refuses_a_name_core_cannot_use(client, workspace, name):
    """Core's ``lab init`` defaults the name to the directory's; a name the description's part
    pattern rejects would leave a lab that can never get a type, so Add Lab refuses it first."""
    new = lab_path(workspace, name)
    response = client.post("/labs", data={"path": str(new)})
    assert response.status_code == 400
    assert f"{name} can&#39;t name the lab&#39;s site file; choose another directory name." in (
        response.text
    )
    assert not new.exists()
    assert not (workspace / "config" / "labs.yaml").exists()


@pytest.mark.parametrize("typed", ["", "   "])
def test_add_lab_blank_path_gets_the_enter_a_path_message(client, workspace, typed):
    response = client.post("/labs", data={"path": typed})
    assert response.status_code == 400
    assert "enter a path for the new lab" in response.text
    assert "name the lab" not in response.text
    assert not (workspace / "config" / "labs.yaml").exists()


@pytest.mark.parametrize("typed", [".", "/"])
def test_add_lab_nameless_path_is_not_called_a_bad_name(client, workspace, typed):
    """A path with no last component is left to ``add_lab``'s own refusal."""
    response = client.post("/labs", data={"path": typed})
    assert response.status_code == 400
    assert "name the lab" not in response.text
    assert not (workspace / "config" / "labs.yaml").exists()


def test_add_lab_name_check_applies_only_with_lab_init(make_client, workspace):
    install_description(workspace, lambda raw: raw["lab_commands"].pop("init"))
    client = make_client(lab_command=(sys.executable, str(FAKE)))
    new = lab_path(workspace, "rack-1.2")
    assert client.post("/labs", data={"path": str(new)}, follow_redirects=False).status_code == 303
    assert new.is_dir()


def test_add_lab_refused_on_non_loopback_bind(make_client, workspace):
    labs_yaml = workspace / load_description(workspace).labs_file().path
    labs_yaml.write_text("# mine\nlab_dirs: []\n")
    client = make_client(host="0.0.0.0")
    new = lab_path(workspace, "newlab")
    response = client.post("/labs", data={"path": str(new)})
    assert response.status_code == 403
    assert not new.exists()
    assert labs_yaml.read_text() == "# mine\nlab_dirs: []\n"
    page = client.get("/labs").text
    assert 'action="/labs"' not in page  # no form to offer
    assert unescape(NOT_LOOPBACK) in unescape(page)


def test_add_lab_cross_origin_refused(client, workspace):
    new = lab_path(workspace, "newlab")
    response = client.post(
        "/labs", data={"path": str(new)}, headers={"Origin": "http://evil.example"}
    )
    assert response.status_code == 403
    assert not new.exists()


def test_counts_cross_origin_refused(client):
    response = client.get("/partials/labs/counts", headers={"Origin": "http://evil.example"})
    assert response.status_code == 403


def test_counts_count_stale_rows_per_lab(client, workspace, monkeypatch):
    desc = load_description(workspace)
    add_lab(workspace, desc, str(lab_path(workspace, "lab1")))
    add_lab(workspace, desc, str(lab_path(workspace, "lab2")))
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", ROWS)
    labs_page = client.get("/labs").text
    body = client.get("/partials/labs/counts").text
    from fabricgym_studio.lab.labs import list_labs

    labs, _ = list_labs(workspace, desc)
    by_name = {lab.name: lab for lab in labs}
    for name in ("lab1", "lab2"):
        lab = by_name[name]
        assert parse(labs_page).by_id(f"lab-status-{lab.id}") is not None  # the swap's target
        assert oob(body)[f"lab-status-{lab.id}"].text == "2 out of date"
    # The Workspace lab summarizes like any lab: its own pipelines, checked the same way.
    assert oob(body)["lab-status-workspace"].text == "2 out of date"


def test_counts_say_up_to_date_for_a_fresh_lab(client, workspace, monkeypatch):
    desc = load_description(workspace)
    add_lab(workspace, desc, str(lab_path(workspace, "lab1")))
    # A lab with a pipeline: an empty one reads "No pipelines" instead (R-F2-4).
    from tests.lab.conftest import make_lab

    make_lab(
        lab_path(workspace, "lab1").parent,
        load_description(workspace),
        "lab1",
        {"bound-topology:fabric=a,site=s1": "x: 1\n"},
    )
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", '[{"label": "a@s1", "status": "current", "reason": null}]')
    cells = oob(client.get("/partials/labs/counts").text)
    (lab1,) = [c for i, c in cells.items() if i != "lab-status-workspace"]
    assert lab1.text == "Up to date"


def test_counts_skip_labs_with_a_problem(client, workspace, monkeypatch):
    desc = load_description(workspace)
    add_lab(workspace, desc, str(lab_path(workspace, "lab1")))
    shutil.rmtree(lab_path(workspace, "lab1") / desc.lab_dir_subdir)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", ROWS)
    body = client.get("/partials/labs/counts").text
    (lab1,) = others(body)
    assert "out of date" not in lab1.text
    assert lab1.find(text="Subdirectory missing") is not None
    assert "has no fabric/ subdirectory" in lab1.text


def test_counts_failure_shows_check_failed_with_the_error(client, workspace, monkeypatch):
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "boom <b>bold</b>")
    monkeypatch.setenv("FAKE_EXIT", "3")
    response = client.get("/partials/labs/counts")
    assert response.status_code == 200
    assert "<b>bold" not in response.text  # escaped
    (lab1,) = [c for i, c in oob(response.text).items() if i != "lab-status-workspace"]
    assert lab1.find(text="Check failed") is not None
    assert "boom <b>bold</b>" in lab1.text  # the reason, as visible text


def test_counts_unexpected_output_shows_check_failed(client, workspace, monkeypatch):
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", '{"not": "a list"}')
    response = client.get("/partials/labs/counts")
    assert response.status_code == 200
    (lab1,) = [c for i, c in oob(response.text).items() if i != "lab-status-workspace"]
    assert lab1.find(text="Check failed") is not None
    assert "unexpected output" in lab1.text


def test_counts_command_is_the_descriptions_with_the_lab_filled_in(workspace):
    from fabricgym_studio.lab.labs import list_labs
    from fabricgym_studio.lab_routes import staleness_argvs

    desc = load_description(workspace)
    add_lab(workspace, desc, str(lab_path(workspace, "lab1")))
    labs, _ = list_labs(workspace, desc)
    lab = next(lab for lab in labs if lab.name == "lab1")
    assert staleness_argvs(desc, lab) == [["fabric", "build-status", "--lab-dir", str(lab.root)]]


def _two_staleness_kinds(raw):
    for kind in raw["kinds"]:
        if kind["kind"] == "site":
            kind["staleness"] = {"argv": ["fabric", "site-status", "--lab-dir", "{lab}"]}


def test_counts_run_every_kinds_check_once_and_sum(make_client, workspace, monkeypatch):
    install_description(workspace, _two_staleness_kinds)
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    log = workspace.parent / "argv.log"
    runner = workspace.parent / "recorder.py"
    runner.write_text(
        "import sys\n"
        f"open({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        'print(\'[{"status": "stale"}]\')\n'
    )
    client = make_client(lab_command=(sys.executable, str(runner)))
    body = client.get("/partials/labs/counts").text
    lab_dir = str(lab_path(workspace, "lab1").resolve())
    ran = sorted(line for line in log.read_text().splitlines() if lab_dir in line)
    assert [line.split()[:2] for line in ran] == [
        ["fabric", "build-status"],
        ["fabric", "site-status"],
    ]
    (lab1,) = [c for i, c in oob(body).items() if i != "lab-status-workspace"]
    assert lab1.text == "2 out of date"  # one stale row from each kind's check


def test_counts_run_the_labs_checks_at_once(make_client, workspace):
    """Each check is a CLI start (about a second), so the labs' checks run side by side, not
    one after another. The recorder answers only once every lab's check has started; one
    that is left waiting alone fails, so a serial run shows Check failed."""
    desc = load_description(workspace)
    add_lab(workspace, desc, str(lab_path(workspace, "lab1")))
    add_lab(workspace, desc, str(lab_path(workspace, "lab2")))
    started = workspace.parent / "started"
    started.mkdir()
    runner = workspace.parent / "barrier.py"
    runner.write_text(
        "import os, sys, time\n"
        f"d = {str(started)!r}\n"
        "open(os.path.join(d, str(os.getpid())), 'w').close()\n"
        "deadline = time.monotonic() + 5\n"
        "while len(os.listdir(d)) < 3:\n"  # the Workspace, lab1 and lab2
        "    if time.monotonic() > deadline:\n"
        "        sys.exit('ran alone')\n"
        "    time.sleep(0.02)\n"
        'print(\'[{"status": "stale"}]\')\n'
    )
    client = make_client(lab_command=(sys.executable, str(runner)))
    cells = oob(client.get("/partials/labs/counts").text)
    assert len(cells) == 3
    assert {c.text for c in cells.values()} == {"1 out of date"}
    # The cells keep the list's order, whichever check finished first.
    page = client.get("/labs").text
    body = client.get("/partials/labs/counts").text
    ids = list(oob(body))
    assert ids == sorted(ids, key=page.index)


def test_kinds_sharing_a_check_share_one_run(workspace):
    from fabricgym_studio.lab.labs import list_labs
    from fabricgym_studio.lab_routes import staleness_argvs

    def share(raw):
        for kind in raw["kinds"]:
            if kind["kind"] == "site":
                kind["staleness"] = {"argv": ["fabric", "build-status", "--lab-dir", "{lab}"]}

    install_description(workspace, share)
    desc = load_description(workspace)
    add_lab(workspace, desc, str(lab_path(workspace, "lab1")))
    labs, _ = list_labs(workspace, desc)
    assert len(staleness_argvs(desc, labs[-1])) == 1


def test_counts_without_a_staleness_check_are_none_and_run_nothing(make_client, workspace):
    def strip(raw):
        for kind in raw["kinds"]:
            kind["staleness"] = None

    install_description(workspace, strip)
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    # A lab with a pipeline: an empty one reads "No pipelines" instead (R-F2-4).
    from tests.lab.conftest import make_lab

    make_lab(
        lab_path(workspace, "lab1").parent,
        load_description(workspace),
        "lab1",
        {"bound-topology:fabric=a,site=s1": "x: 1\n"},
    )
    marker = workspace.parent / "ran"
    runner = workspace.parent / "recorder.py"
    runner.write_text(
        "import sys\n"
        f"open({str(marker)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "print('[]')\n"
    )
    client = make_client(lab_command=(sys.executable, str(runner)))
    body = client.get("/partials/labs/counts").text
    lab_dir = str(lab_path(workspace, "lab1").resolve())
    assert lab_dir not in (marker.read_text() if marker.exists() else "")
    (lab1,) = [c for i, c in oob(body).items() if i != "lab-status-workspace"]
    assert "title" not in lab1.attrs  # a reason is a tip, never a hover-only title
    lab1.find(text="\N{EN DASH}")  # neither a count nor "Up to date"
    tip = lab1.find(role="img", name="No out-of-date check")
    assert tip.attrs["tabindex"] == "0"  # it opens on focus as well as hover
    assert tip.description == NO_CHECK


def test_pipeline_count_is_the_labs_bound_files(client, workspace):
    from tests.lab.conftest import make_lab

    desc = load_description(workspace)
    lab = lab_path(workspace, "lab1")
    add_lab(workspace, desc, str(lab))
    make_lab(
        lab.parent,
        desc,
        "lab1",
        {
            "bound-topology:fabric=f1,site=s1": "x: 1\n",
            "bound-topology:fabric=f1,site=s2": "x: 1\n",
            "fabric-spec:fabric=f1": "x: 1\n",
        },
    )
    (table,) = parse(client.get("/labs").text).find_all(role="table")
    rows = {r["Lab"].find(role="link").name: r for r in table_rows(table)}
    assert rows["lab1"]["Pipelines"].text == "2"
    assert rows["Workspace"]["Pipelines"].text == "0"


def test_installation_section_lists_config_files(client, workspace):
    desc = load_description(workspace)

    def rows() -> dict[str, Node]:
        section = parse(client.get("/labs").text).by_id("installation")
        return {li.find(role="link").name: li for li in section.iter() if li.tag == "li"}

    listed = rows()
    assert sorted(listed) == sorted(f.path for f in desc.installation_files)
    for f in desc.installation_files:
        link = listed[f.path].find(role="link")
        assert link.attrs["href"] == f"/labs/installation/file?path={f.path}"
        # None exists in a fresh workspace: each row is tagged so.
        assert listed[f.path].find_all(text="Not created yet")
    (workspace / "config" / "fabricgym.yaml").write_text("{}\n")
    assert not rows()["config/fabricgym.yaml"].find_all(text="Not created yet")


def test_installation_page(client):
    response = client.get("/labs/installation")
    assert response.status_code == 200
    assert "/labs/installation/file?path=config/labs.yaml" in response.text
    assert "Add Lab" not in response.text


def test_effect_phrases_are_one_mapping():
    from fabricgym_studio.lab.effects import EFFECTS

    assert {k: v[1] for k, v in EFFECTS.items()} == {
        "local": "writes a local file",
        "reads-lab": "reads the lab",
        "changes-lab": "changes the lab",
        "tears-down": "tears down the lab",
    }
    assert {k: v[0] for k, v in EFFECTS.items()} == {
        "local": "file-pen",
        "reads-lab": "eye",
        "changes-lab": "triangle-alert",
        "tears-down": "trash-2",
    }


def test_effect_tokens_in_both_themes():
    static = Path(__file__).parents[2] / "fabricgym_studio" / "static"
    tokens = (static / "tokens.css").read_text()
    css = (static / "app.css").read_text()
    light = tokens.split('[data-theme="light"] {', 1)[1].split("}", 1)[0]
    dark = tokens.split('[data-theme="dark"] {', 1)[1].split("}", 1)[0]
    for name in ("local", "reads", "changes", "teardown"):
        for token in (f"--effect-{name}:", f"--effect-{name}-ink:"):
            assert token in light, token
            assert token in dark, token
    for effect in ("local", "reads-lab", "changes-lab", "tears-down"):
        assert f".effect-{effect}" in css


def test_lab_runner_is_created_per_installation(client, workspace, tmp_path):
    from fabricgym_studio.lab_routes import lab_runner

    runner = lab_runner(client.app)
    assert runner is lab_runner(client.app)
    assert runner.state_dir == tmp_path / "boot"


def test_add_lab_error_page_escapes_what_was_typed(client):
    hostile = '"><script>x</script>'
    response = client.post("/labs", data={"path": hostile})
    assert response.status_code == 400  # a relative path would nest inside the workspace
    assert "<script>x</script>" not in response.text
    assert "&lt;script&gt;x&lt;/script&gt;" in response.text


def test_add_lab_with_a_5000_character_path_is_a_400(client, workspace):
    response = client.post("/labs", data={"path": "a" * 5000})
    assert response.status_code == 400
    assert not list(workspace.parent.glob("a" * 50 + "*"))


def test_description_without_a_labs_file_explains_instead_of_failing(make_client, workspace):
    def drop(raw):
        raw["installation_files"] = [f for f in raw["installation_files"] if f["id"] != "labs"]

    install_description(workspace, drop)
    response = make_client().get("/labs")
    assert response.status_code == 200
    assert "fabricgym setup" in response.text
    assert "labs" in response.text


# -- Add Lab in place (ui-refinement.md#other-waits) -------------------------------------

HX = {"HX-Request": "true"}


def _ancestor(node: Node, tag: str) -> Node:
    while node.tag != tag:
        assert node.parent is not None, tag
        node = node.parent
    return node


def _header(doc: Node) -> Node:
    """The page header: the header element holding the page's h1."""
    return _ancestor(doc.find(tag="h1"), "header")


def _dialog(doc: Node) -> Node:
    return doc.find(role="dialog", name="Add Lab")


def test_add_lab_is_the_headers_action_and_opens_its_dialog(client):
    doc = parse(client.get("/labs").text)
    opener = _header(doc).find(role="button", name="Add Lab")
    assert opener.attrs["aria-haspopup"] == "dialog"
    dialog = _dialog(doc)
    assert opener.attrs["aria-controls"] == dialog.attrs["id"]
    assert "open" not in dialog.attrs  # drawn closed; the button opens it
    assert "dialog-lg" in dialog.attrs["class"].split()  # 880 px: three cards across
    # The form around the dialog posts in place, and plainly without script.
    form = _ancestor(dialog, "form")
    assert form.attrs["id"] == "add-lab"
    assert form.attrs["method"] == "post" and form.attrs["action"] == "/labs"
    assert form.attrs["hx-post"] == "/labs"
    assert form.attrs["hx-target"] == "#labs-body" and form.attrs["hx-select"] == "#labs-body"
    assert form.attrs["hx-swap"] == "outerHTML"
    assert form in list(doc.by_id("labs-body").iter())  # redrawn with the list
    # Its one field, labelled, with its help; then Cancel and the submit.
    field = dialog.find(tag="input")
    assert field.attrs["id"] == "add-lab-path" and field.attrs["name"] == "path"
    assert dialog.find(tag="label", text="Path of the new lab").attrs["for"] == "add-lab-path"
    assert field.attrs["aria-describedby"] == "add-lab-path-help"
    assert "lists it in the labs file" in doc.by_id("add-lab-path-help").text
    assert dialog.find(role="button", name="Cancel").attrs["type"] == "button"
    assert dialog.find(role="button", name="Add Lab").attrs["type"] == "submit"
    # The always-open form at the foot of the page is gone: its heading is the dialog's.
    (heading,) = doc.find_all(role="heading", name="Add Lab")
    assert _ancestor(heading, "dialog") is dialog


def test_add_lab_in_place_refreshes_the_list_and_toasts(client, workspace):
    new = lab_path(workspace, "newlab")
    response = client.post("/labs", data={"path": str(new)}, headers=HX)
    assert response.status_code == 200
    assert json.loads(response.headers["HX-Trigger"]) == {
        "toast": {"tone": "success", "text": "Added newlab"}
    }
    doc = parse(response.text)
    region = doc.by_id("labs-body")
    assert region.find(role="table").find_all(role="link", name="newlab")
    # The redrawn region holds a fresh, closed dialog, ready for the next.
    dialog = _dialog(region)
    assert "open" not in dialog.attrs
    assert doc.by_id("add-lab-path").attrs.get("value", "") == ""
    assert _header(doc).find(role="button", name="Add Lab")
    assert new.is_dir()


def test_add_lab_in_place_error_stays_beside_the_field(client, workspace):
    taken = lab_path(workspace, "taken")
    taken.mkdir(parents=True)
    response = client.post("/labs", data={"path": str(taken)}, headers=HX)
    assert response.status_code == 400
    assert "HX-Trigger" not in response.headers  # a failure is never only a toast
    # Only the dialog's field row is swapped: the dialog stays open, the list as it is.
    assert response.headers["HX-Retarget"] == "#add-lab-row"
    assert response.headers["HX-Reselect"] == "#add-lab-row"
    assert response.headers["HX-Reswap"] == "outerHTML"
    doc = parse(response.text)
    row = doc.by_id("add-lab-row")
    assert _ancestor(row, "dialog") is _dialog(doc)
    field = row.find(tag="input")
    assert field.attrs["id"] == "add-lab-path"
    assert field.attrs["value"] == str(taken) and field.attrs["aria-invalid"] == "true"
    assert field.attrs["aria-describedby"] == "add-lab-path-error"
    error = doc.by_id("add-lab-path-error")
    assert error.role == "alert" and "exists" in error.text
    assert error in list(row.iter())  # beside its field, in the swapped row
    assert not (workspace / "config" / "labs.yaml").exists()


def test_read_only_studio_disables_add_lab_and_says_why(make_client, workspace):
    doc = parse(make_client(host="0.0.0.0").get("/labs").text)
    button = _header(doc).find(role="button", name="Add Lab")
    assert "disabled" in button.attrs
    # A disabled button cannot take focus: its host does, and says why.
    host = button.parent
    assert host.attrs["tabindex"] == "0"
    assert host.description == NOT_LOOPBACK
    assert not doc.find_all(role="dialog")
    # Its empty state explains labs but offers nothing it cannot do.
    assert not _empty(doc).parent.find_all(role="button")


EMPTY_TEXT = (
    "Labs you add are listed here. A lab is a directory whose fabric/ holds its specs, "
    "its sites and the files built from them."
)


def _empty(doc: Node) -> Node:
    """The empty state's sentence."""
    (text,) = [n for n in doc.find_all(text=EMPTY_TEXT) if n.tag == "p"]
    return text


def test_only_the_workspace_lab_shows_the_empty_state(client, workspace):
    doc = parse(client.get("/labs").text)
    text = _empty(doc)
    assert text.parent.find(role="button", name="Add Lab").attrs["aria-haspopup"] == "dialog"
    # It sits under the table, in the list's card.
    assert doc.find(role="table") in list(_ancestor(text, "section").iter())
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    assert not parse(client.get("/labs").text).find_all(text=EMPTY_TEXT)


def test_the_list_is_lab_pipelines_and_status_with_the_path_under_the_name(client, workspace):
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    doc = parse(client.get("/labs").text)
    # The page says how many labs (the Workspace is not counted) and where.
    assert doc.find(text=f"1 lab \N{MIDDLE DOT} {workspace}")
    table = doc.find(role="table")
    head = [th.text for th in table.iter() if th.tag == "th"]
    assert head == ["Lab", "Pipelines", "Status"]
    rows = {r["Lab"].find(role="link").name: r for r in table_rows(table)}
    lab1 = rows["lab1"]["Lab"]
    assert lab1.find(tag="code").text == str(lab_path(workspace, "lab1").resolve())
    # The whole row opens the lab; its name is the link a keyboard reaches.
    tr = lab1.parent
    link = lab1.find(role="link")
    assert tr.attrs["data-row-link"] == ""
    assert link.attrs["href"].startswith("/labs/") and "data-row-target" in link.attrs
    assert "num" in rows["lab1"]["Pipelines"].attrs["class"].split()
    assert rows["Workspace"]["Pipelines"].text == "0"  # a lab like the others


def test_paths_are_shown_from_home_and_tipped_in_full(client, workspace, monkeypatch):
    """P4 (ui-refinement.md#labs-list draws "~/labs/lab1"): the server's home directory is
    shown as ~ in the page's meta line and under each name; the path is cut in its middle
    on one line, and its whole, unabbreviated form is the description its host gives on
    hover and focus."""
    monkeypatch.setenv("HOME", str(workspace.parent))
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    doc = parse(client.get("/labs").text)
    assert doc.find(text="1 lab \N{MIDDLE DOT} ~/ws")
    rows = {r["Lab"].find(role="link").name: r for r in table_rows(doc.find(role="table"))}
    code = rows["lab1"]["Lab"].find(tag="code")
    assert code.text == "~/labs/lab1"
    (host,) = [n for n in code.iter() if n.attrs.get("tabindex") == "0"]
    assert host.description == str(lab_path(workspace, "lab1").resolve())
    assert rows["Workspace"]["Lab"].find(tag="code").text == "~/ws"


def _row_controls() -> list[str]:
    """The selectors app.js's whole-row link handler takes as "another control in the row",
    which keep a click from opening the row's link."""
    import re

    script = (Path(__file__).parents[2] / "fabricgym_studio" / "static" / "app.js").read_text()
    handler = script[script.index('closest("[data-row-link]")') :]
    (found,) = re.findall(r'const control = e\.target\.closest\("([^"]+)"\)', handler)[:1]
    return [s.strip() for s in found.split(",")]


def _matches(node: Node, selector: str) -> bool:
    """Whether ``node`` matches one simple selector of the forms app.js uses: ``tag``,
    ``tag[attr]``, ``[attr]``, each optionally ending ``:not(.class)``."""
    import re

    m = re.fullmatch(r"([a-z]*)(?:\[([a-z-]+)\])?(?::not\(\.([a-z-]+)\))?", selector)
    assert m, selector
    tag, attr, not_class = m.groups()
    return (
        (not tag or node.tag == tag)
        and (not attr or attr in node.attrs)
        and not (not_class and not_class in node.attrs.get("class", "").split())
    )


def _is_row_control(node: Node, controls: list[str]) -> bool:
    """As ``e.target.closest(controls)`` inside its row: the node or an ancestor below the row."""
    while node is not None and "data-row-link" not in node.attrs:
        if any(_matches(node, s) for s in controls):
            return True
        node = node.parent
    return False


def test_a_click_on_the_path_opens_the_lab(client, workspace):
    """The path's focusable truncate host (its tip on focus) is no control of its own: a
    click on it opens the lab as a click anywhere else in the row does. A disabled
    control's tip host (ui._tipped) still keeps the click."""
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    controls = _row_controls()
    doc = parse(client.get("/labs").text)
    rows = {r["Lab"].find(role="link").name: r for r in table_rows(doc.find(role="table"))}
    code = rows["lab1"]["Lab"].find(tag="code")
    (host,) = [n for n in code.iter() if n.attrs.get("tabindex") == "0"]
    for target in [host, *host.iter()]:
        assert not _is_row_control(target, controls), target
    tipped = parse(
        '<table><tr data-row-link><td><span class="tip-host" tabindex="0" '
        'aria-describedby="t"><button disabled>Go</button></span></td></tr></table>'
    )
    (span,) = [n for n in tipped.iter() if n.tag == "span"]
    assert _is_row_control(span, controls)


def _lab_ids(workspace: Path) -> dict[str, str]:
    from fabricgym_studio.lab.labs import list_labs

    labs, _ = list_labs(workspace, load_description(workspace))
    return {lab.name: lab.id for lab in labs}


def _running(client, lab_id: str, action: str, ago: float):
    """Put a stand-in run of ``action``, started ``ago`` seconds back, in the lab's runner."""
    import time

    from fabricgym_studio.lab.commands import Run
    from fabricgym_studio.lab_routes import lab_runner

    run = Run(lab_id, action, ["true"], time.time() - ago)
    lab_runner(client.app)._active[lab_id] = run
    return run


def test_status_precedence_problem_running_stale_ok_failed(client, workspace, monkeypatch):
    desc = load_description(workspace)
    for name in ("gone", "busy", "busygone", "stale"):
        add_lab(workspace, desc, str(lab_path(workspace, name)))
    shutil.rmtree(lab_path(workspace, "gone"))
    shutil.rmtree(lab_path(workspace, "busygone"))
    ids = _lab_ids(workspace)
    _running(client, ids["busy"], "deploy", 42)
    _running(client, ids["busygone"], "build", 5)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", ROWS)
    page = parse(client.get("/labs").text)
    cells = oob(client.get("/partials/labs/counts").text)

    def badge(cell: Node) -> Node:
        (b,) = [n for n in cell.iter() if "badge" in n.attrs.get("class", "").split()]
        return b

    # 1. A problem, its reason written out (beats a running command).
    for name in ("gone", "busygone"):
        for cell in (page.by_id(f"lab-status-{ids[name]}"), cells[f"lab-status-{ids[name]}"]):
            assert badge(cell).text == "Directory missing"
            assert "badge-danger" in badge(cell).attrs["class"]
            assert f"{lab_path(workspace, name).resolve()} does not exist" in cell.text
    # 2. A command running: its action and elapsed time, ticked from the server's clock.
    for cell in (page.by_id(f"lab-status-{ids['busy']}"), cells[f"lab-status-{ids['busy']}"]):
        assert badge(cell).text == "Deploy running 42 s"
        assert "badge-info" in badge(cell).attrs["class"]
        (clock,) = [n for n in cell.iter() if "data-started-at" in n.attrs]
        assert float(clock.attrs["data-now"]) - float(clock.attrs["data-started-at"]) >= 42
    # 3. The out-of-date count (filled in by the partial; a skeleton until then).
    pending = page.by_id(f"lab-status-{ids['stale']}")
    assert [n for n in pending.iter() if n.attrs.get("aria-busy") == "true"]
    assert badge(cells[f"lab-status-{ids['stale']}"]).text == "2 out of date"
    assert "badge-warning" in badge(cells[f"lab-status-{ids['stale']}"]).attrs["class"]


def test_status_up_to_date_is_quiet_success(client, workspace, monkeypatch):
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    # A lab with a pipeline: an empty one reads "No pipelines" instead (R-F2-4).
    from tests.lab.conftest import make_lab

    make_lab(
        lab_path(workspace, "lab1").parent,
        load_description(workspace),
        "lab1",
        {"bound-topology:fabric=a,site=s1": "x: 1\n"},
    )
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", '[{"label": "a@s1", "status": "current", "reason": null}]')
    (cell,) = others(client.get("/partials/labs/counts").text)
    (badge,) = [n for n in cell.iter() if "badge" in n.attrs.get("class", "").split()]
    assert badge.text == "Up to date" and "badge-success" in badge.attrs["class"]


def test_status_check_failed_has_its_reason_beside(client, workspace, monkeypatch):
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "boom")
    monkeypatch.setenv("FAKE_EXIT", "3")
    (cell,) = others(client.get("/partials/labs/counts").text)
    (badge,) = [n for n in cell.iter() if "badge" in n.attrs.get("class", "").split()]
    assert badge.text == "Check failed" and "badge-danger" in badge.attrs["class"]
    assert "boom" in cell.text


def test_a_running_lab_runs_no_check(make_client, workspace):
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    marker = workspace.parent / "ran"
    runner = workspace.parent / "recorder.py"
    runner.write_text(
        "import sys\n"
        f"open({str(marker)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "print('[]')\n"
    )
    client = make_client(lab_command=(sys.executable, str(runner)))
    _running(client, _lab_ids(workspace)["lab1"], "cleanup", 1)
    (cell,) = others(client.get("/partials/labs/counts").text)
    assert cell.text.startswith("Cleanup running")
    lab_dir = str(lab_path(workspace, "lab1").resolve())
    assert lab_dir not in (marker.read_text() if marker.exists() else "")


# -- Task 1 fixups --------------------------------------------------------------------


def test_the_counts_poll_every_10_s_while_a_lab_runs_and_stop_when_none_does(client, workspace):
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    lab_id = _lab_ids(workspace)["lab1"]
    page = parse(client.get("/labs").text)
    loader = page.by_id(POLL)
    assert loader.attrs["hx-get"] == "/partials/labs/counts" and loader.attrs["hx-swap"] == "none"
    assert loader.attrs["hx-trigger"] == "load"
    run = _running(client, lab_id, "deploy", 3)
    poll = parse(client.get("/partials/labs/counts").text).by_id(POLL)
    assert poll.attrs["hx-swap-oob"] == "true"
    # A timer, not a user event: app.js's isUserRequest keeps it silent (no busy, no line).
    assert poll.attrs["hx-trigger"] == "every 10s"
    assert poll.attrs["hx-get"].startswith("/partials/labs/counts?")
    assert poll.attrs["hx-swap"] == "none"
    from fabricgym_studio.lab_routes import lab_runner

    del lab_runner(client.app)._active[run.lab_id]
    stopped = parse(client.get("/partials/labs/counts").text).by_id(POLL)
    assert stopped.attrs["hx-swap-oob"] == "true"
    assert "hx-trigger" not in stopped.attrs and "hx-get" not in stopped.attrs


def test_the_poll_checks_no_idle_lab_and_gives_a_stopped_one_its_status_once(
    make_client, workspace
):
    """The 10 s poll fetches only the running labs' cells (no out-of-date check for an idle
    lab), and a lab that has stopped running since the last answer gets its real status,
    once: the poller names the labs that were running when it was drawn."""
    desc = load_description(workspace)
    for name in ("busy", "idle"):
        add_lab(workspace, desc, str(lab_path(workspace, name)))
    ids = _lab_ids(workspace)
    calls = workspace.parent / "calls"
    recorder = workspace.parent / "recorder.py"
    recorder.write_text(
        f"open({str(calls)!r}, 'a').write('x')\n"
        'print(\'[{"label": "a@s1", "status": "stale", "reason": null}]\')\n'
    )
    client = make_client(lab_command=(sys.executable, str(recorder)))
    run = _running(client, ids["busy"], "deploy", 3)
    first = client.get("/partials/labs/counts").text
    poll = parse(first).by_id(POLL)
    url = poll.attrs["hx-get"]
    assert url.startswith("/partials/labs/counts?") and ids["busy"] in url
    assert ids["idle"] not in url
    calls.unlink(missing_ok=True)
    # While it still runs: the running lab's cell only, and no check at all.
    cells = oob(client.get(url).text)
    assert set(cells) == {f"lab-status-{ids['busy']}"}
    assert not calls.exists()
    from fabricgym_studio.lab_routes import lab_runner

    del lab_runner(client.app)._active[run.lab_id]
    body = client.get(url).text
    cells = oob(body)
    # Stopped since: its real status, from one check, and the poll ends.
    assert set(cells) == {f"lab-status-{ids['busy']}"}
    assert "1 out of date" in cells[f"lab-status-{ids['busy']}"].text
    assert calls.read_text() == "x"
    assert "hx-get" not in parse(body).by_id(POLL).attrs


def test_the_labs_status_cell_has_its_own_class(client, workspace):
    add_lab(workspace, load_description(workspace), str(lab_path(workspace, "lab1")))
    page = parse(client.get("/labs").text)
    cell = page.by_id(f"lab-status-{_lab_ids(workspace)['lab1']}")
    classes = cell.attrs["class"].split()
    # Not the lab page's Pipelines-heading note (.lab-status), which app.css styles apart.
    assert "labs-status" in classes and "lab-status" not in classes


def test_a_lab_listed_twice_says_so(client, workspace):
    desc = load_description(workspace)
    add_lab(workspace, desc, str(lab_path(workspace, "lab1")))
    labs_file = workspace / desc.labs_file().path
    key = desc.labs_file().lab_list.key
    root = lab_path(workspace, "lab1").resolve()
    labs_file.write_text(f"{key}: [{root}, {root}/../lab1]\n")
    (table,) = parse(client.get("/labs").text).find_all(role="table")
    statuses = [r["Status"] for r in table_rows(table)]
    (twice,) = [s for s in statuses if s.find_all(text="Listed twice")]
    assert "duplicate of" in twice.text


def test_a_lab_problem_always_has_a_kind():
    import typing

    from fabricgym_studio.lab.labs import Lab

    hint = typing.get_type_hints(Lab)["problem_kind"]
    assert set(typing.get_args(hint)) == {
        typing.Literal["missing", "incomplete", "duplicate"],
        type(None),
    }


def test_a_drag_that_ends_on_the_backdrop_does_not_close_add_lab():
    """A click on a modal's backdrop closes it only when the press began there too: a text
    selection dragged out of the field ends with a click on the dialog element."""
    script = (Path(__file__).parents[2] / "fabricgym_studio" / "static" / "app.js").read_text()
    press = script[script.index("let backdropPress") :]
    assert '"pointerdown"' in press[:600] and "e.target" in press[:600]
    close = script[script.index("// The dialog element itself is only hit outside its content") :]
    close = close[: close.index("\n});\n")]
    assert "backdropPress !== dialog" in close


def test_a_running_command_shows_in_the_workspace_labs_summary(client, workspace):
    _running(client, "workspace", "deploy", 5)
    cell = oob(client.get("/partials/labs/counts").text)["lab-status-workspace"]
    assert cell.text.startswith("Deploy running")


# --- Add Lab asks for the lab's shape ---

CHOICES = (FIXTURES / "guide" / "choices.json").read_text()


@pytest.fixture
def shaped(client, monkeypatch, tmp_path):
    """The fake answers ``lab choices`` with core's real output, and logs every argv."""
    log = tmp_path / "argv.log"
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT_BY", json.dumps({"choices": CHOICES}))
    monkeypatch.setenv("FAKE_OTHERWISE", "exit")
    monkeypatch.setenv("FAKE_LOG", str(log))

    def ran() -> list[list[str]]:
        lines = log.read_text().splitlines() if log.exists() else []
        return [json.loads(x) for x in lines if "choices" not in json.loads(x)]

    return SimpleNamespace(client=client, ran=ran)


def cards_of(html: str) -> list[Node]:
    return [n for n in parse(html).iter() if n.attrs.get("class") == "type-card"]


def test_add_lab_draws_cards_with_recommended_checked(shaped, workspace):
    html = shaped.client.get("/partials/labs/shapes").text
    assert 'value="containerlab+linux-host" checked' in html
    assert "Try it on this machine" in html and "Start here" in html
    assert "You fill in" in html and ">nothing<" in html
    assert "No shape" not in html
    assert "3 more" in html  # canned choices.json: 3 featured of 6
    assert len(cards_of(html)) == 6
    assert html.count(" checked") == 1


def test_add_lab_card_recipe_words(shaped, workspace):
    html = unescape(shaped.client.get("/partials/labs/shapes").text)
    assert "a spec and a site" in html and "<dd>a spec</dd>" in html
    assert "First test" in html and " or " in html
    assert "(needs: " in html


def test_add_lab_cards_open_the_more_group_after_the_featured(shaped, workspace):
    html = shaped.client.get("/partials/labs/shapes").text
    assert html.index("type-cards") < html.index("<details") < html.rindex('type-card"')


def test_card_text_is_cores(shaped, workspace, monkeypatch):
    """Every string a card draws comes from choices.json: change one there, see it here."""
    data = json.loads(CHOICES)
    row = data["sources"]["shapes"][0]
    row["title"] = "Edited <b>title</b>"
    row["blurb"] = "Edited blurb"
    row["fill_in"] = ["edited phrase one", "edited phrase two"]
    row["first_tests"] = [{"workload": "edited.workload", "needs": ["an edited need"]}]
    monkeypatch.setenv("FAKE_STDOUT_BY", json.dumps({"choices": json.dumps(data)}))
    html = shaped.client.get("/partials/labs/shapes").text
    text = unescape(html)
    assert "Edited &lt;b&gt;title&lt;/b&gt;" in html and "<b>title</b>" not in html
    assert "Edited blurb" in text
    assert "edited phrase one · edited phrase two" in text
    assert "edited.workload (needs: an edited need)" in text
    assert "Try it on this machine" not in text


def test_add_lab_skips_a_row_with_unknown_creates(shaped, workspace, monkeypatch):
    data = json.loads(CHOICES)
    data["sources"]["shapes"][0]["creates"] = ["spec", "site", "profile"]
    monkeypatch.setenv("FAKE_STDOUT_BY", json.dumps({"choices": json.dumps(data)}))
    html = shaped.client.get("/partials/labs/shapes").text
    assert "containerlab+linux-host" not in html and len(cards_of(html)) == 5


def test_add_lab_no_workload_note(shaped, workspace, monkeypatch):
    data = json.loads(CHOICES)
    data["sources"]["shapes"][0]["first_tests"] = []
    monkeypatch.setenv("FAKE_STDOUT_BY", json.dumps({"choices": json.dumps(data)}))
    assert (
        "no installed workload tests this shape yet"
        in shaped.client.get("/partials/labs/shapes").text
    )


def test_add_lab_choices_failure_shows_the_failure_line(client, workspace, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "not json")
    html = unescape(client.get("/partials/labs/shapes").text)
    assert "could not be listed" in html and "type-card" not in html


def test_add_lab_shapes_swap_into_their_own_div(client, workspace):
    """The loader sits inside the Add Lab form, whose hx-target and hx-select are
    #labs-body: inherited, the partial (no #labs-body in it) emptied the page."""
    loader = parse(client.get("/labs").text).by_id("add-lab-shape")
    assert loader is not None
    node = loader.parent
    while node is not None:
        passes_down = {"hx-target", "hx-select"} & node.attrs.keys()
        assert not passes_down or node.attrs.get("hx-disinherit") == "*", node.attrs
        node = node.parent


def test_add_lab_shapes_need_manage_labs(make_client, workspace):
    client = make_client(host="0.0.0.0", lab_command=(sys.executable, str(FAKE)))
    assert client.get("/partials/labs/shapes").status_code == 403


@pytest.mark.parametrize(
    "headers", [{"sec-fetch-site": "cross-site"}, {"origin": "http://evil.example"}]
)
def test_add_lab_shapes_refuse_a_foreign_origin(shaped, workspace, tmp_path, headers):
    """The partial runs ``lab choices``: a foreign page may not start it."""
    response = shaped.client.get("/partials/labs/shapes", headers=headers)
    assert response.status_code == 403
    assert not (tmp_path / "argv.log").exists()  # no child process was started


def test_add_lab_default_runs_lab_init(shaped, workspace):
    new = lab_path(workspace, "clablab")
    shaped.client.post("/labs", data={"path": str(new), "shape": "containerlab+linux-host"})
    (init,) = shaped.ran()
    assert init[:4] == ["lab", "init", "--type", "containerlab+linux-host"]
    assert str(new) in init and new.is_dir()


def test_add_lab_without_a_type_runs_nothing(shaped, workspace):
    new = lab_path(workspace, "plain")
    response = shaped.client.post("/labs", data={"path": str(new)}, follow_redirects=False)
    assert response.status_code == 303
    assert shaped.ran() == []


def test_add_lab_toast_counts_the_files_lab_init_wrote(shaped, workspace, monkeypatch):
    monkeypatch.setenv("FAKE_OTHERWISE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "\u2713 Wrote a.yaml\n\u2713 Wrote b.yaml\n")
    r = shaped.client.post(
        "/labs",
        data={"path": str(lab_path(workspace, "two")), "shape": "physical-l2+keysight-aresone"},
        headers={"hx-request": "true"},
    )
    assert r.status_code == 200
    assert "its spec and site" in unescape(r.headers["hx-trigger"])


def test_add_lab_without_init_command_names_setup(workspace, make_client, monkeypatch):
    install_description(workspace, lambda raw: raw["lab_commands"].pop("init"))
    client = make_client(lab_command=(sys.executable, str(FAKE)))
    new = lab_path(workspace, "oldlab")
    r = client.post("/labs", data={"path": str(new), "shape": "containerlab+linux-host"})
    assert "fabricgym setup" in unescape(r.text) and new.is_dir()


def test_add_lab_init_failure_keeps_lab_and_shows_output(shaped, workspace, monkeypatch):
    monkeypatch.setenv("FAKE_OTHERWISE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "boom: no write")
    monkeypatch.setenv("FAKE_OTHERWISE_EXIT", "1")
    new = lab_path(workspace, "failing")
    response = shaped.client.post(
        "/labs", data={"path": str(new), "shape": "containerlab+linux-host"}
    )
    assert response.status_code == 200
    assert new.is_dir()
    assert str(new) in (workspace / "config" / "labs.yaml").read_text()
    assert "boom: no write" in unescape(response.text)


@pytest.mark.parametrize(
    ("shape", "words"),
    [
        ("containerlab+linux-host", "Its spec was not created: "),
        ("physical-l2+keysight-aresone", "Its spec and site were not created: "),
    ],
)
def test_add_lab_not_allowed_to_run_says_what_the_type_creates(
    shaped, make_client, workspace, shape, words
):
    from fabricgym_studio.security import EDIT_FILES, MANAGE_LABS, Access

    client = make_client(
        lab_command=(sys.executable, str(FAKE)),
        access_policy=lambda request: Access(frozenset({EDIT_FILES, MANAGE_LABS}), "no commands"),
    )
    new = lab_path(workspace, "norun")
    r = client.post("/labs", data={"path": str(new), "shape": shape})
    assert words + "no commands" in unescape(r.text)
    assert new.is_dir() and shaped.ran() == []
