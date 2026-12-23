"""The Lab Setup Guide's First Test and Smoke Test steps.

Core's ``lab status`` is canned (tests/fixtures/lab/guide, real core output) and answered by
the fake ``fabricgym``; every argument the fake gets other than ``lab status``'s runs in
``FAKE_OTHERWISE``'s mode, so the smoke run prints its own argv."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from fabricgym_studio.lab.actions import ACTION_PERMISSION, RUN_AT_ONCE, confirm_token
from fabricgym_studio.lab.description import Description, load_description
from fabricgym_studio.lab_routes import lab_runner
from fabricgym_studio.security import CHANGE_LAB, EDIT_FILES, MANAGE_LABS, RUN_COMMANDS, Access
from tests.a11y import Node, parse
from tests.lab.test_lab_guide import FAKE, L2_FILES, new_lab, status_of

TWO_READY = "status-tgen-two-ready"
"""Physical L2 with an AresONE, deployed: otg.ccl and keysight.kaidcb ready, and a workload
whose smoke run needs --config (core's own test workload, registered for the fixture)."""
ONE_READY = "status-tgen-one-ready"
EARLIER = "status-tgen-earlier-deploy"
FAILED = "status-tgen-smoke-failed"
NOT_READY = "status-l2-missing-credentials"
NO_FIT = "status-nofit"


@pytest.fixture
def desc(workspace) -> Description:
    return load_description(workspace)


@pytest.fixture
def answer(monkeypatch):
    """Make the fake answer ``lab status`` with ``status``; any other command (the smoke
    run) prints its argv and runs in ``otherwise``'s mode."""

    def set_to(status: dict[str, Any], otherwise: str = "exit") -> None:
        monkeypatch.setenv("FAKE_MODE", "json")
        monkeypatch.setenv("FAKE_STDOUT_BY", json.dumps({"status": json.dumps(status)}))
        monkeypatch.setenv("FAKE_OTHERWISE", otherwise)

    return set_to


@pytest.fixture
def client(make_client, workspace):
    return make_client(lab_command=FAKE)


def guide(client, lab, **query: str) -> Node:
    response = client.get(f"/partials/labs/{lab.id}/guide", params=query)
    assert response.status_code == 200, response.text
    return parse(response.text)


def step(doc: Node, sid: str) -> Node:
    found = [n for n in doc.iter() if n.tag == "li" and n.attrs.get("data-step") == sid]
    assert found, f"no step {sid!r} drawn"
    return found[0]


def smoke_buttons(doc: Node) -> list[Node]:
    return [n for n in doc.iter() if n.attrs.get("data-action") == "smoke"]


def needs(doc: Node) -> dict[str, Node]:
    return {n.attrs["data-need"]: n for n in doc.iter() if "data-need" in n.attrs}


def fit_of(status: dict[str, Any], workload: str) -> dict[str, Any]:
    return next(f for f in status["pipelines"][0]["first_test"] if f["workload"] == workload)


SMOKE_FORM = {"action": "smoke", "fabric": "l2", "site": "l2", "workload": "otg.ccl"}


def snapshot(*roots: Path) -> dict[str, bytes]:
    out = {}
    for root in roots:
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                path = Path(dirpath) / name
                out[str(path)] = path.read_bytes()
    return out


def test_pick_shows_that_fits_missing_settings(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(NOT_READY))
    before = needs(guide(client, lab))
    assert "plugins.otg.location" not in before  # nothing is drawn until a pick
    first = step(guide(client, lab), "first-test")
    picks = [n for n in first.iter() if "data-guide-pick" in n.attrs]
    assert {p.attrs["data-guide-pick"] for p in picks} == {"keysight.kaidcb", "otg.ccl"}
    otg = next(p for p in picks if p.attrs["data-guide-pick"] == "otg.ccl")
    url = urlsplit(otg.attrs["hx-get"])
    assert url.path == f"/partials/labs/{lab.id}/guide"
    assert parse_qs(url.query)["pick"] == ["otg.ccl"]
    assert otg.attrs.get("hx-target") == "#lab-guide"

    doc = guide(client, lab, **{k: v[0] for k, v in parse_qs(url.query).items()})
    drawn = needs(doc)
    for fld in ("plugins/otg/location", "plugins/otg/port_location"):
        node = drawn[fld.replace("/", ".")]
        assert node.attrs.get("data-state") == "missing"
        assert "need-missing" in node.attrs.get("class", "")  # dashed
        (link,) = [n for n in node.iter() if n.tag == "a"]
        href = urlsplit(link.attrs["href"])
        assert href.path == f"/labs/{lab.id}/file"
        assert parse_qs(href.query) == {"path": ["sites/l2.yaml"], "at": [fld]}
        assert client.get(link.attrs["href"]).status_code == 200  # the file page opens
    block = next(n for n in doc.iter() if n.attrs.get("data-block") == "plugins.otg")
    assert "plugins.otg.location" in [n.attrs.get("data-need") for n in block.iter()]
    assert "plugins.kaidcb.controller" not in drawn  # the other fit's are not drawn
    picked = next(n for n in doc.iter() if n.attrs.get("data-guide-pick") == "otg.ccl")
    assert picked.attrs.get("aria-pressed") == "true"


def test_pick_of_a_run_option_names_the_flag_without_a_link(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(TWO_READY))
    doc = guide(client, lab, pipeline="l2@l2", pick="acme.needscfg")
    node = needs(doc)["the smoke run needs --config"]
    assert not [n for n in node.iter() if n.tag == "a"]


def test_pick_is_not_stored(client, workspace, desc, answer, tmp_path):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(NOT_READY))
    guide(client, lab)
    state = Path(os.environ["FABRICGYM_BOOTSTRAP_DIR"])
    before = snapshot(tmp_path, state)
    guide(client, lab, pipeline="l2@l2", pick="otg.ccl")
    assert snapshot(tmp_path, state) == before
    # A load without the pick draws none: the page holds it, not the studio.
    assert "plugins.otg.location" not in needs(guide(client, lab))


def test_smoke_offers_only_ready_fits(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(ONE_READY))
    smoke = step(guide(client, lab), "smoke")
    (button,) = smoke_buttons(smoke)
    vals = json.loads(button.attrs["hx-vals"])
    assert vals == {**SMOKE_FORM, "label": "l2@l2"}
    assert button.attrs.get("hx-post") == f"/labs/{lab.id}/confirm"
    assert button.attrs.get("data-effect") == "changes-lab"
    assert not [n for n in smoke.iter() if n.tag == "select"]
    assert "keysight.kaidcb" not in vals.values()


def test_two_ready_fits_give_a_choice(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(TWO_READY))
    smoke = step(guide(client, lab), "smoke")
    (button,) = smoke_buttons(smoke)
    (select,) = [n for n in smoke.iter() if n.tag == "select"]
    assert select.attrs.get("name") == "workload"
    options = [o.attrs.get("value") for o in select.iter() if o.tag == "option"]
    assert options == ["keysight.kaidcb", "otg.ccl"]  # not acme.needscfg: not ready
    assert button.attrs.get("hx-include") == "#" + select.attrs["id"]
    assert "workload" not in json.loads(button.attrs["hx-vals"])


def test_smoke_runs_core_argv_verbatim(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    status = status_of(TWO_READY)
    answer(status)
    argv = fit_of(status, "otg.ccl")["smoke_argv"]
    dialog = client.post(f"/labs/{lab.id}/confirm", data=SMOKE_FORM)
    assert dialog.status_code == 200, dialog.text
    confirm = next(
        n for n in parse(dialog.text).iter() if n.attrs.get("hx-post") == f"/labs/{lab.id}/run"
    )
    vals = json.loads(confirm.attrs["hx-vals"])
    assert vals["confirmed"] == confirm_token(argv)
    assert vals["workload"] == "otg.ccl"
    response = client.post(f"/labs/{lab.id}/run", data=vals)
    assert response.status_code == 200, response.text
    run = lab_runner(client.app).get(lab.id)
    assert run is not None and run.wait(20) == 0
    assert json.loads(run.output().splitlines()[0]) == argv
    assert run.action == "smoke" and run.label == "l2@l2"


def test_smoke_needs_its_confirmation(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(TWO_READY))
    assert "smoke" not in RUN_AT_ONCE
    response = client.post(f"/labs/{lab.id}/run", data=SMOKE_FORM)
    assert response.status_code == 400
    wrong = client.post(f"/labs/{lab.id}/run", data={**SMOKE_FORM, "confirmed": "0" * 64})
    assert wrong.status_code == 409
    assert lab_runner(client.app).get(lab.id) is None


def test_smoke_refused_when_fit_not_ready_on_recheck(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    status = status_of(TWO_READY)
    answer(status)
    argv = fit_of(status, "keysight.kaidcb")["smoke_argv"]
    form = {**SMOKE_FORM, "workload": "keysight.kaidcb"}
    assert client.post(f"/labs/{lab.id}/confirm", data=form).status_code == 200
    answer(status_of(ONE_READY))  # the kaidcb block was removed since the dialog opened
    response = client.post(f"/labs/{lab.id}/run", data={**form, "confirmed": confirm_token(argv)})
    assert response.status_code == 409
    assert response.headers.get("HX-Retarget") == "#command-dialog"
    (dialog,) = parse(response.text).find_all(role="dialog")
    assert "keysight.kaidcb is not ready" in dialog.text
    assert "plugins.kaidcb.controller" in dialog.text
    assert lab_runner(client.app).get(lab.id) is None
    confirm = client.post(f"/labs/{lab.id}/confirm", data=form)
    assert confirm.status_code == 409
    assert "keysight.kaidcb is not ready" in confirm.text


def test_smoke_of_a_workload_that_does_not_fit_is_refused(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(TWO_READY))
    form = {**SMOKE_FORM, "workload": "fabricgym.traffic"}
    response = client.post(f"/labs/{lab.id}/confirm", data=form)
    assert response.status_code == 409
    assert "fabricgym.traffic" in response.text


def test_smoke_needs_change_lab(make_client, workspace, desc, answer):
    assert ACTION_PERMISSION["smoke"] == CHANGE_LAB
    client = make_client(
        lab_command=FAKE,
        access_policy=lambda request: Access(
            frozenset({EDIT_FILES, RUN_COMMANDS, MANAGE_LABS}), "no change_lab"
        ),
    )
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(TWO_READY))
    assert not smoke_buttons(guide(client, lab))
    assert client.post(f"/labs/{lab.id}/confirm", data=SMOKE_FORM).status_code == 403
    assert client.post(f"/labs/{lab.id}/run", data=SMOKE_FORM).status_code == 403


def test_earlier_deploy_shows_run_again(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(EARLIER))
    doc = guide(client, lab)
    # The guide's step list stays collapsed (the pipeline's own card is a details too).
    (details,) = [
        n
        for n in doc.iter()
        if n.tag == "details" and "pipeline-details" not in n.attrs.get("class", "")
    ]
    summary = next(n for n in details.iter() if n.tag == "summary")
    assert "earlier deploy" in summary.text
    smoke = step(doc, "smoke")
    assert "Passed on an earlier deploy" in smoke.text
    assert "throughput_gbps is 40" in smoke.text
    links = [n.attrs.get("href") for n in smoke.iter() if n.tag == "a"]
    assert "/run/2026-11-23T09-00-00" in links
    (button,) = smoke_buttons(smoke)
    assert button.name.startswith("Run Again")


def test_passed_smoke_links_to_its_run(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, {"fabric-spec:fabric=clab1": "fabric: clab1\n"})
    answer(status_of("status-smoke-passed"))
    smoke = step(guide(client, lab), "smoke")
    assert "Traffic flowed" in smoke.text and "throughput_gbps is 9.4" in smoke.text
    assert "/run/2026-11-24T10-15-00" in [n.attrs.get("href") for n in smoke.iter()]
    assert not smoke_buttons(smoke)  # done: nothing to run


def test_smoke_while_busy_is_refused(client, workspace, desc, answer, tmp_path, monkeypatch):
    """Two tabs: one runs Smoke Test, the other presses Create; the lab's one-command lock
    refuses the Create with the running command's name."""
    lab = new_lab(workspace, desc, L2_FILES)
    status = status_of(TWO_READY)
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_GATE", str(gate))
    answer(status, otherwise="sleep")
    argv = fit_of(status, "otg.ccl")["smoke_argv"]
    started = client.post(
        f"/labs/{lab.id}/run", data={**SMOKE_FORM, "confirmed": confirm_token(argv)}
    )
    assert started.status_code == 200, started.text
    try:
        create = {"action": "scaffold", "kind": "credentials", "name": "l2"}
        refused = client.post(f"/labs/{lab.id}/run", data=create)
        assert refused.status_code == 409
        assert "already running smoke" in refused.text
        again = client.post(f"/labs/{lab.id}/confirm", data=SMOKE_FORM)
        assert again.status_code == 409 and "already running smoke" in again.text
        (button,) = smoke_buttons(guide(client, lab))
        assert button.attrs.get("aria-busy") == "true"
    finally:
        gate.write_text("")
    run = lab_runner(client.app).get(lab.id)
    assert run is not None and run.wait(20) is not None


def test_no_ready_fit_names_missing_settings(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(NOT_READY))
    doc = guide(client, lab)
    smoke = step(doc, "smoke")
    assert not smoke_buttons(smoke)
    text = smoke.text
    assert "No fitting workload is ready" in text
    for name in ("otg.ccl", "plugins.otg.location", "keysight.kaidcb", "plugins.kaidcb.storage"):
        assert name in text
    first = step(doc, "first-test")
    links = [n.attrs.get("href") for n in smoke.iter() if n.tag == "a"]
    assert "#" + first.attrs["id"] in links


def test_no_fit_names_the_endpoint_kind(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(NO_FIT))
    first = step(guide(client, lab), "first-test")
    assert "No installed plugin drives nic-host" in first.text
    assert not [n for n in first.iter() if "data-guide-pick" in n.attrs]


def test_failed_smoke_shows_error_and_link(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(FAILED))
    doc = guide(client, lab)
    smoke = step(doc, "smoke")
    assert smoke.attrs.get("data-state") == "next" and smoke.attrs.get("aria-current") == "step"
    assert "The smoke run failed: the run recorded validation errors" in smoke.text
    assert "/run/2026-11-24T09-00-00" in [n.attrs.get("href") for n in smoke.iter()]
    # The step list is not collapsed (the pipeline's own card is a details, not counted).
    assert not [
        n
        for n in doc.iter()
        if n.tag == "details" and "pipeline-details" not in n.attrs.get("class", "")
    ]
    (button,) = smoke_buttons(smoke)
    assert button.name.startswith("Run Again")


def test_fit_list_marks_ready_and_notes(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(TWO_READY))
    first = step(guide(client, lab), "first-test")
    rows = {n.attrs["data-fit"]: n for n in first.iter() if "data-fit" in n.attrs}
    assert list(rows) == ["acme.needscfg", "keysight.kaidcb", "otg.ccl"]
    assert "Ready" in rows["otg.ccl"].text
    assert "the smoke run needs --config" in rows["acme.needscfg"].text
    assert "no smoke preset" in rows["acme.needscfg"].text


def test_smoke_workload_choice_hidden_without_change_lab(make_client, workspace, desc, answer):
    """The choice beside Smoke Test is drawn only where its button is."""
    client = make_client(
        lab_command=FAKE,
        access_policy=lambda request: Access(
            frozenset({EDIT_FILES, RUN_COMMANDS, MANAGE_LABS}), "no change_lab"
        ),
    )
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(TWO_READY))
    smoke = step(guide(client, lab), "smoke")
    assert not [n for n in smoke.iter() if n.tag in ("select", "label")]


def workload_row(dialog_text: str) -> str:
    (dialog,) = parse(dialog_text).find_all(role="dialog")
    (row,) = [n for n in dialog.iter() if n.tag == "dd" and "otg.ccl" in n.text]
    return " ".join(row.text.split())


def test_smoke_dialog_names_the_preset_when_the_fit_has_one(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    answer(status_of(TWO_READY))
    dialog = client.post(f"/labs/{lab.id}/confirm", data=SMOKE_FORM)
    assert dialog.status_code == 200, dialog.text
    assert workload_row(dialog.text) == "otg.ccl (its smoke preset, tagged smoke=true)"


def test_smoke_dialog_without_a_preset_says_it_runs_with_defaults(client, workspace, desc, answer):
    lab = new_lab(workspace, desc, L2_FILES)
    status = status_of(TWO_READY)
    fit_of(status, "otg.ccl")["has_smoke"] = False
    answer(status)
    dialog = client.post(f"/labs/{lab.id}/confirm", data=SMOKE_FORM)
    assert dialog.status_code == 200, dialog.text
    row = workload_row(dialog.text)
    assert (
        row == "otg.ccl (no smoke preset: it runs with the workload's defaults, tagged smoke=true)"
    )
