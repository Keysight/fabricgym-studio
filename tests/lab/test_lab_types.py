"""``Use this type`` and ``Remove…``: core's ``lab init --type``
and ``lab remove`` run through the lab's runner, lock and confirmation token. ``lab status`` is
canned (real core output, tests/fixtures/lab/guide); every other command the fake gets prints
its argv and is logged, so a refusal is shown by the log holding no command."""

from __future__ import annotations

import json
import shutil
from html import unescape
from typing import Any

import pytest

from fabricgym_studio.lab.actions import (
    ACTION_PERMISSION,
    RUN_AT_ONCE,
    confirm_token,
    permission_for,
)
from fabricgym_studio.lab.description import Description, load_description
from fabricgym_studio.lab.labs import list_labs
from fabricgym_studio.lab_routes import ACTION_TITLES
from fabricgym_studio.security import CHANGE_LAB, EDIT_FILES, MANAGE_LABS, RUN_COMMANDS, Access
from tests.lab.conftest import install_description
from tests.lab.test_lab_guide import FAKE, new_lab, status_of
from tests.lab.test_lab_page import finished

TYPE = "containerlab+linux-host"
NO_TYPE, STRAY, TYPED = "status-no-lab-type", "status-no-lab-type-stray", "status-clab"
INIT = {"action": "lab-init", "type": TYPE}
REMOVE = {"action": "remove", "path": "sites/clab.yaml"}


@pytest.fixture
def desc(workspace) -> Description:
    return load_description(workspace)


@pytest.fixture
def client(make_client, workspace):
    return make_client(lab_command=FAKE)


@pytest.fixture
def setup(monkeypatch, tmp_path):
    """Answer ``lab status`` with a fixture; other commands print their argv and exit 0.
    Returns the function reading the logged non-status argv lists."""
    log = tmp_path / "fake.log"

    def answer(name: str | dict[str, Any]) -> None:
        status = status_of(name) if isinstance(name, str) else name
        monkeypatch.setenv("FAKE_MODE", "json")
        monkeypatch.setenv("FAKE_STDOUT_BY", json.dumps({"status": json.dumps(status)}))
        monkeypatch.setenv("FAKE_OTHERWISE", "exit")
        monkeypatch.setenv("FAKE_LOG", str(log))

    def logged() -> list[list[str]]:
        if not log.exists():
            return []
        rows = [json.loads(line) for line in log.read_text().splitlines()]
        return [r for r in rows if "status" not in r]

    answer.logged = logged  # type: ignore[attr-defined]
    return answer


def post(client, lab, route: str, data: dict[str, str]):
    return client.post(f"/labs/{lab.id}/{route}", data=data)


def token_of(client, lab, form: dict[str, str]) -> str:
    dialog = post(client, lab, "confirm", form)
    assert dialog.status_code == 200, dialog.text
    from tests.a11y import parse

    node = next(
        n
        for n in parse(dialog.text).iter()
        if "hx-vals" in n.attrs and "confirmed" in n.attrs["hx-vals"]
    )
    return json.loads(node.attrs["hx-vals"])["confirmed"]


def test_use_this_type_runs_lab_init_at_once(client, workspace, desc, setup):
    lab = new_lab(workspace, desc, {})
    setup(NO_TYPE)
    r = post(client, lab, "run", INIT)
    assert r.status_code == 200, r.text
    finished(client, lab.id)
    assert setup.logged()[0][:4] == ["lab", "init", "--type", TYPE]


def test_use_this_type_refused_while_a_file_is_unused(client, workspace, desc, setup):
    lab = new_lab(workspace, desc, {})
    setup(STRAY)
    r = post(client, lab, "run", INIT)
    assert r.status_code == 400
    assert "sites/clab.yaml is not used in any pipeline; remove it or pair it first" in unescape(
        r.text
    )
    assert not setup.logged()


def test_use_this_type_refused_with_cores_init_blockers(client, workspace, desc, setup):
    """The refusal is core's init_blockers, joined, whatever else the status says."""
    lab = new_lab(workspace, desc, {})
    status = status_of(NO_TYPE)
    status["init_blockers"] = ["core says not now", "nor later"]
    setup(status)
    r = post(client, lab, "run", INIT)
    assert r.status_code == 400 and "core says not now; nor later" in unescape(r.text)
    assert not setup.logged()


def test_lab_init_takes_its_effect_from_the_description(make_client, workspace, desc, setup):
    """A description giving lab init another effect than local gets the confirmation."""

    def changes_lab(raw: dict[str, Any]) -> None:
        raw["lab_commands"]["init"]["effect"] = "changes-lab"

    install_description(workspace, changes_lab)
    client = make_client(lab_command=FAKE)
    lab = new_lab(workspace, desc, {})
    setup(NO_TYPE)
    assert post(client, lab, "run", INIT).status_code == 400
    assert not setup.logged()
    token = token_of(client, lab, INIT)
    r = post(client, lab, "run", {**INIT, "confirmed": token})
    assert r.status_code == 200, r.text
    finished(client, lab.id)
    assert setup.logged()[0][:4] == ["lab", "init", "--type", TYPE]


def test_use_this_type_refused_on_a_typed_lab(client, workspace, desc, setup):
    lab = new_lab(workspace, desc, {})
    setup(TYPED)
    r = post(client, lab, "run", INIT)
    assert r.status_code == 400 and "already has a lab type" in r.text
    assert not setup.logged()


def test_use_this_type_refuses_an_option_looking_value(client, workspace, desc, setup):
    lab = new_lab(workspace, desc, {})
    setup(NO_TYPE)
    r = post(client, lab, "run", {"action": "lab-init", "type": "--force"})
    assert r.status_code == 400 and not setup.logged()


def test_remove_needs_its_confirmation(client, workspace, desc, setup):
    lab = new_lab(workspace, desc, {})
    setup(STRAY)
    assert post(client, lab, "run", REMOVE).status_code == 400
    wrong = post(client, lab, "run", {**REMOVE, "confirmed": "0" * 64})
    assert wrong.status_code == 409
    assert not setup.logged()


def test_remove_dialog_names_the_file_and_the_consequence(client, workspace, desc, setup):
    lab = new_lab(workspace, desc, {})
    setup(STRAY)
    dialog = unescape(post(client, lab, "confirm", REMOVE).text)
    assert "sites/clab.yaml" in dialog and "Remove File" in dialog
    assert (
        f"Deletes it from {lab.name}/fabric/. It is not used in any pipeline. "
        "This can't be undone from the studio." in dialog
    )
    assert not setup.logged()


def test_remove_runs_after_confirm(client, workspace, desc, setup):
    lab = new_lab(workspace, desc, {})
    setup(STRAY)
    token = token_of(client, lab, REMOVE)
    r = post(client, lab, "run", {**REMOVE, "confirmed": token})
    assert r.status_code == 200, r.text
    finished(client, lab.id)
    assert setup.logged()[0][:3] == ["lab", "remove", "sites/clab.yaml"]
    assert token == confirm_token(setup.logged()[0])


@pytest.mark.parametrize(
    "path", ["../x.yaml", "specs/clab-min.yaml", "bound/a@b.yaml", "sites/./clab.yaml", ""]
)
def test_remove_refuses_a_path_core_does_not_list(client, workspace, desc, setup, path):
    lab = new_lab(workspace, desc, {})
    setup(STRAY)
    form = {"action": "remove", "path": path}
    assert post(client, lab, "confirm", form).status_code == 400
    assert (
        post(
            client, lab, "run", {**form, "confirmed": confirm_token(["lab", "remove", path])}
        ).status_code
        == 400
    )
    assert not setup.logged()


def test_remove_refused_when_nothing_is_unused(client, workspace, desc, setup):
    lab = new_lab(workspace, desc, {})
    setup(NO_TYPE)
    assert post(client, lab, "confirm", REMOVE).status_code == 400
    assert not setup.logged()


def test_both_actions_are_local_run_commands_with_titles():
    for action in ("lab-init", "remove"):
        assert ACTION_PERMISSION[action] == RUN_COMMANDS == permission_for(action)
        assert ACTION_TITLES[action]
    assert "lab-init" in RUN_AT_ONCE and "remove" not in RUN_AT_ONCE
    assert ACTION_TITLES["lab-init"] == "Use Lab Type" and ACTION_TITLES["remove"] == "Remove File"


@pytest.mark.parametrize(
    ("status", "form", "route"),
    [(NO_TYPE, INIT, "run"), (STRAY, REMOVE, "confirm"), (STRAY, REMOVE, "run")],
)
@pytest.mark.parametrize("held", [(CHANGE_LAB, EDIT_FILES, MANAGE_LABS), (RUN_COMMANDS,)])
def test_both_need_run_commands(make_client, workspace, desc, setup, status, form, route, held):
    client = make_client(
        lab_command=FAKE, access_policy=lambda request: Access(frozenset(held), "test")
    )
    lab = new_lab(workspace, desc, {})
    setup(status)
    r = post(client, lab, route, form)
    if RUN_COMMANDS in held:
        assert r.status_code != 403
    else:
        assert r.status_code == 403
        assert not setup.logged()


def _workspace_lab(workspace, desc):
    labs, _ = list_labs(workspace, desc)
    return next(lab for lab in labs if lab.is_workspace)


def _problem_lab(workspace, desc):
    lab = new_lab(workspace, desc, {})
    shutil.rmtree(lab.root / desc.lab_dir_subdir)
    labs, _ = list_labs(workspace, desc)
    found = next(x for x in labs if x.id == lab.id)
    assert found.problem is not None
    return found


@pytest.mark.parametrize("which", ["workspace", "problem"])
@pytest.mark.parametrize(
    ("status", "form", "needs_token"),
    [(NO_TYPE, INIT, False), (STRAY, REMOVE, True)],
    ids=["lab-init", "remove"],
)
def test_the_workspace_and_a_lab_with_a_problem_are_refused(
    client, workspace, desc, setup, which, status, form, needs_token
):
    """Core's status here would let either action through (it is canned), so only the
    studio's own guard stops it."""
    lab = (_workspace_lab if which == "workspace" else _problem_lab)(workspace, desc)
    setup(status)
    assert post(client, lab, "confirm", form).status_code == 400
    run_form = dict(form)
    if needs_token:
        run_form["confirmed"] = confirm_token(["lab", "remove", form["path"]])
    assert post(client, lab, "run", run_form).status_code == 400
    assert not setup.logged()
