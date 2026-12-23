"""Who may change things (security.access): every gate asks for one permission, and the
policy, not the bind address, answers.

Each test grants one permission through ``create_app(access_policy=)`` and checks the gates
that need it let the request through while every other gate refuses with the policy's
reason. The bind policy itself (everything on loopback, nothing elsewhere) is pinned here
too, and the one question that is not a permission: whether a page may carry secrets.
"""

from __future__ import annotations

import json
from html import unescape
from types import SimpleNamespace

import pytest

from fabricgym_studio.lab.actions import ACTION_PERMISSION, ACTIONS, permission_for
from fabricgym_studio.lab.description import load_description
from fabricgym_studio.security import (
    CHANGE_LAB,
    EDIT_FILES,
    MANAGE_LABS,
    NOT_LOOPBACK,
    PERMISSIONS,
    RUN_COMMANDS,
    Access,
    access,
    secure_channel,
)
from tests.a11y import parse
from tests.lab.test_lab_page import FAKE, PIPELINE, button, finished, new_lab, rel
from tests.lab.test_lab_page import buttons as command_buttons
from tests.test_experiment_pages import (
    DEMO,
    _deploy,
    _experiment_href,
    _gated,
    _preset_methodology,
    _record,
    _recorder,
    _registry,
)

pytestmark = pytest.mark.unit

WHY = "Not yours to change (test policy)"


def only(*granted: str):
    """A policy granting ``granted`` and refusing the rest with WHY."""
    return lambda request: Access(frozenset(granted), WHY)


@pytest.fixture
def desc(workspace):
    return load_description(workspace)


@pytest.fixture
def client_with(make_client):
    def make(*granted: str, **kwargs):
        return make_client(lab_command=FAKE, access_policy=only(*granted), **kwargs)

    return make


# --- the seam ---


def test_access_knows_only_the_named_permissions():
    with pytest.raises(ValueError, match="unknown permission"):
        Access(PERMISSIONS).can("edit")
    with pytest.raises(ValueError, match="unknown permissions"):
        Access(frozenset({"root"}))
    partial = Access(frozenset({EDIT_FILES}), WHY)
    assert partial.can(EDIT_FILES) and not partial.can(CHANGE_LAB)
    assert partial.why_not(EDIT_FILES) is None and partial.why_not(CHANGE_LAB) == WHY
    assert Access(PERMISSIONS).everything and not partial.everything


def _request(host, policy=None):
    state = SimpleNamespace(bind_host=host, access_policy=policy)
    return SimpleNamespace(app=SimpleNamespace(state=state))


@pytest.mark.parametrize(
    ("host", "granted", "reason"),
    [
        ("127.0.0.1", PERMISSIONS, None),
        ("localhost", PERMISSIONS, None),
        ("0.0.0.0", set(), NOT_LOOPBACK),
    ],
)
def test_the_bind_policy_grants_everything_on_loopback_and_nothing_elsewhere(host, granted, reason):
    got = access(_request(host))
    assert set(got.granted) == set(granted) and got.reason == reason


def test_a_policy_replaces_the_bind_address_and_secrets_still_go_by_it():
    # A login would be a policy: it decides alone, whatever the bind address says ...
    remote = _request("0.0.0.0", only(EDIT_FILES))
    assert access(remote).can(EDIT_FILES) and not access(remote).can(CHANGE_LAB)
    # ... while whether a page may carry secrets is the channel's, not the policy's.
    assert not secure_channel(remote)
    assert secure_channel(_request("127.0.0.1", only()))


def test_every_lab_action_names_its_permission():
    assert set(ACTION_PERMISSION) == set(ACTIONS) - {"preview"}
    assert permission_for("preview") is None
    assert {a: permission_for(a) for a in ("build", "discover", "scaffold")} == dict.fromkeys(
        ("build", "discover", "scaffold"), RUN_COMMANDS
    )
    assert {a: permission_for(a) for a in ("deploy", "cleanup", "forget")} == dict.fromkeys(
        ("deploy", "cleanup", "forget"), CHANGE_LAB
    )
    # A new action nobody mapped needs the strongest permission, never none.
    assert permission_for("reboot-the-rack") == CHANGE_LAB


# --- each gate asks for its own permission ---


def _confirm(client, lab_id, action):
    form = {"action": action, "fabric": "clos", "site": "s1", "label": "clos@s1"}
    return client.post(f"/labs/{lab_id}/confirm", data=form)


@pytest.mark.parametrize(
    ("granted", "allowed", "refused"),
    [
        (RUN_COMMANDS, ["discover"], ["deploy", "cleanup", "forget"]),
        (CHANGE_LAB, ["deploy", "cleanup", "forget"], ["discover"]),
        (EDIT_FILES, [], ["discover", "deploy", "cleanup", "forget"]),
        (MANAGE_LABS, [], ["discover", "deploy", "cleanup", "forget"]),
    ],
)
def test_a_lab_command_needs_its_actions_permission(
    client_with, workspace, desc, monkeypatch, granted, allowed, refused
):
    client = client_with(granted)
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", json.dumps({"steps": []}))
    for action in allowed:
        assert _confirm(client, lab_id, action).status_code == 200, action
    for action in refused:
        response = _confirm(client, lab_id, action)
        assert response.status_code == 403, action
        assert WHY in unescape(response.text), action


def test_build_runs_with_run_commands_and_not_without(client_with, workspace, desc):
    form = {"action": "build", "fabric": "clos", "site": "s1"}
    denied = client_with(CHANGE_LAB, EDIT_FILES, MANAGE_LABS)
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    response = denied.post(f"/labs/{lab_id}/run", data=form)
    assert response.status_code == 403 and WHY in unescape(response.text)
    allowed = client_with(RUN_COMMANDS)
    assert allowed.post(f"/labs/{lab_id}/run", data=form).status_code == 200
    finished(allowed, lab_id)


def test_the_pipelines_buttons_are_the_ones_the_request_may_press(client_with, workspace, desc):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    page = client_with(RUN_COMMANDS).get(f"/labs/{lab_id}").text
    assert command_buttons(page, "build") and command_buttons(page, "discover")
    assert not command_buttons(page, "deploy") and not command_buttons(page, "cleanup")
    assert not command_buttons(page, "forget")
    page = client_with(CHANGE_LAB).get(f"/labs/{lab_id}").text
    assert command_buttons(page, "cleanup") and command_buttons(page, "forget")
    assert not command_buttons(page, "build")
    # Some changes refused: the page says why, in the policy's words.
    assert WHY in unescape(page)
    # All granted: no read-only note.
    full = client_with(*PERMISSIONS).get(f"/labs/{lab_id}").text
    assert WHY not in unescape(full) and button(full, "deploy") is not None


def test_saving_a_file_needs_edit_files(client_with, workspace, desc):
    from fabricgym_studio.lab.drafts import file_sha

    path = rel(desc, "site", site="s1")
    for granted, status in ((RUN_COMMANDS, 403), (EDIT_FILES, 200)):
        client = client_with(granted)
        lab_id, root = new_lab(workspace, desc, PIPELINE, name=f"lab-{granted}")
        fabric = root / desc.lab_dir_subdir
        form = {"path": path, "text": "site: s1\n", "base_sha": file_sha(fabric / path)}
        response = client.post(f"/labs/{lab_id}/save", data=form)
        assert response.status_code == status, granted
        if status == 403:
            assert response.json()["detail"] == WHY


def test_adding_a_lab_needs_manage_labs(client_with, workspace):
    from tests.lab.test_lab_routes import lab_path

    new = lab_path(workspace, "newlab")
    refused = client_with(EDIT_FILES, RUN_COMMANDS, CHANGE_LAB).post(
        "/labs", data={"path": str(new)}
    )
    assert refused.status_code == 403 and WHY in unescape(refused.text)
    assert not new.exists()
    allowed = client_with(MANAGE_LABS).post("/labs", data={"path": str(new)})
    assert allowed.status_code != 403


def test_an_experiments_create_needs_run_commands_and_its_run_change_lab(
    make_client, tmp_path, workspace
):
    _deploy(workspace, "link-failure-clos")
    command, calls = _recorder(tmp_path)
    create = {"name": "cut-one", "target": "link-failure-clos"}
    url = "/methodologies/demo.sweep/presets/readme-demo/create"
    no_create = make_client(
        methodology_registry=_registry(_preset_methodology()),
        lab_command=command,
        access_policy=only(CHANGE_LAB, EDIT_FILES, MANAGE_LABS),
    )
    response = no_create.post(url, data=create, follow_redirects=False)
    assert response.status_code == 403 and WHY in unescape(response.text)
    assert not calls.exists()

    gated, run_calls, gate = _gated(tmp_path)
    _record(tmp_path, "e1", plan=(["base", "step-200"], True, "rig-a"))
    no_run = make_client(
        methodology_registry=_registry(DEMO),
        lab_command=gated,
        access_policy=only(RUN_COMMANDS, EDIT_FILES, MANAGE_LABS),
    )
    href = _experiment_href(no_run.get("/experiments").text)
    page = parse(no_run.get(href).text)
    assert not [b for b in page.find_all(tag="button") if b.text.startswith("Run on")]
    response = no_run.post(href + "/run", data={"name": "e1"}, follow_redirects=False)
    assert response.status_code == 403 and WHY in unescape(response.text)
    assert not run_calls.exists()
    gate.write_text("go")


# --- secrets go by the channel, not by who asks ---


def test_a_credentials_file_opens_on_a_secure_channel_whatever_the_permissions(
    make_client, workspace, desc
):
    path = rel(desc, "credentials", name="c1")
    nothing = make_client(lab_command=FAKE, access_policy=only())
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    assert nothing.get(f"/labs/{lab_id}/file?path={path}").status_code == 200
    everything = make_client(host="0.0.0.0", lab_command=FAKE, access_policy=only(*PERMISSIONS))
    assert everything.get(f"/labs/{lab_id}/file?path={path}").status_code == 403
