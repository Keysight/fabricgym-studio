"""Rebuild preview: a bound file on disk against what Build would write, and Accept, which runs
Build only when both texts are still the ones shown.
"""

from __future__ import annotations

import json
import re

import pytest

from fabricgym_studio.lab.actions import confirm_token, prepare
from fabricgym_studio.lab.labs import list_labs
from fabricgym_studio.lab.pipelines import build_view, scan
from fabricgym_studio.lab.preview import (
    ADOPTED_REFUSED,
    GOING_STALE,
    NO_CHANGES,
    PREVIEW_CHANGED,
    fingerprint,
)
from fabricgym_studio.lab_page_routes import NO_VERDICT, PREVIEW_ONLY
from fabricgym_studio.lab_routes import lab_runner
from tests.lab.conftest import install_description
from tests.lab.test_lab_page import FAKE, PIPELINE, bound_yaml, desc, new_lab, rel

__all__ = ["desc"]  # the lab page's fixture, registered here under its own name

DISK = bound_yaml()
REBUILT = bound_yaml() + "# rebuilt </script> <b>\n"
FORM = {"fabric": "clos", "site": "s1"}
STALE = [{"label": "clos@s1", "status": "stale", "reason": "spec changed"}]
ADOPTED = [{"label": "clos@s1", "status": "adopted", "reason": "holds adopted L3"}]


@pytest.fixture
def client(make_client, workspace):
    return make_client(lab_command=FAKE)


def answers(monkeypatch, rebuilt: str = REBUILT, rows: list | None = None) -> None:
    """The fake ``fabricgym`` prints ``rebuilt`` for a preview and ``rows`` for the check."""
    monkeypatch.setenv("FAKE_MODE", "json")
    by = {"--print": rebuilt, "build-status": json.dumps(STALE if rows is None else rows)}
    monkeypatch.setenv("FAKE_STDOUT_BY", json.dumps(by))


def preview_data(text: str) -> dict:
    """The two texts the dialog hands the diff view."""
    m = re.search(r'<script type="application/json" id="preview-data">(.*?)</script>', text, re.S)
    assert m, "no preview-data block"
    return json.loads(m.group(1))


def fingerprint_of(text: str) -> str:
    m = re.search(r'name="fingerprint" value="([0-9a-f]{64})"', text)
    assert m, "no fingerprint field"
    return m.group(1)


def has_accept(text: str, lab_id: str) -> bool:
    return f'hx-post="/labs/{lab_id}/accept"' in text


def get_preview(client, lab_id: str, form: dict[str, str] = FORM):
    return client.get(f"/partials/labs/{lab_id}/preview", params=form)


def accept(client, lab_id: str, fp: str, **extra: str):
    return client.post(f"/labs/{lab_id}/accept", data={**FORM, "fingerprint": fp, **extra})


def bound_path(workspace, desc, lab_id: str):
    (lab,) = [lab for lab in list_labs(workspace, desc)[0] if lab.id == lab_id]
    return lab.fabric_dir / rel(desc, "bound-topology", fabric="clos", site="s1")


def no_run(client, lab_id: str) -> bool:
    return lab_runner(client.app).get(lab_id) is None


def test_preview_returns_disk_and_rebuilt_texts(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    response = get_preview(client, lab_id)
    assert response.status_code == 200, response.text
    assert preview_data(response.text) == {"disk": DISK, "rebuilt": REBUILT}
    assert fingerprint_of(response.text) == fingerprint(DISK, REBUILT)
    assert has_accept(response.text, lab_id)
    # File text never closes the script block it is embedded in.
    assert response.text.count("</script>") == 1
    assert "out of date" in response.text and "spec changed" in response.text
    assert no_run(client, lab_id)  # a preview is not a command in the lab's lock


def test_preview_without_description_preview_is_404(client, workspace, desc, monkeypatch):
    def no_preview(raw):
        (bound,) = [k for k in raw["kinds"] if k["kind"] == "bound-topology"]
        del bound["preview"]

    install_description(workspace, no_preview)
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    for response in (
        get_preview(client, lab_id),
        accept(client, lab_id, fingerprint(DISK, REBUILT)),
    ):
        assert response.status_code == 404
        assert "has no command to preview" in response.text  # not a route that is missing
    assert no_run(client, lab_id)


def test_preview_failure_shows_error_and_no_accept(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch, rebuilt="cannot build: no such site")
    monkeypatch.setenv("FAKE_EXIT", "1")
    response = get_preview(client, lab_id)
    assert "cannot build: no such site" in response.text
    assert not has_accept(response.text, lab_id)
    assert 'id="preview-data"' not in response.text


def test_preview_that_prints_nothing_is_an_error(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch, rebuilt="")
    response = get_preview(client, lab_id)
    assert "printed nothing" in response.text
    assert not has_accept(response.text, lab_id)


def test_identical_texts_say_no_changes_and_no_accept(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch, rebuilt=DISK)
    response = get_preview(client, lab_id)
    assert response.status_code == 200
    assert NO_CHANGES in response.text
    assert not has_accept(response.text, lab_id)


def test_preview_lists_deployed_files_going_stale(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    response = get_preview(client, lab_id)
    assert GOING_STALE in response.text
    assert rel(desc, "deployed-topology", fabric="clos", site="s1") in response.text


def test_preview_lists_no_deployed_files_when_there_are_none(client, workspace, desc, monkeypatch):
    files = {k: v for k, v in PIPELINE.items() if not k.startswith("deployed-topology")}
    lab_id, _ = new_lab(workspace, desc, files)
    answers(monkeypatch)
    response = get_preview(client, lab_id)
    assert preview_data(response.text) == {"disk": DISK, "rebuilt": REBUILT}
    assert GOING_STALE not in response.text


def test_read_only_preview_works_and_accept_is_403(make_client, workspace, desc, monkeypatch):
    client = make_client(host="0.0.0.0", lab_command=FAKE)
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    response = get_preview(client, lab_id)
    assert response.status_code == 200
    assert preview_data(response.text) == {"disk": DISK, "rebuilt": REBUILT}
    assert not has_accept(response.text, lab_id)
    assert accept(client, lab_id, fingerprint(DISK, REBUILT)).status_code == 403
    assert no_run(client, lab_id)


def test_preview_of_an_unknown_pipeline_is_400(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    response = get_preview(client, lab_id, {"fabric": "nope", "site": "s1"})
    assert response.status_code == 400
    assert not has_accept(response.text, lab_id)


def test_accept_matching_runs_build_only(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    fp = fingerprint_of(get_preview(client, lab_id).text)
    response = accept(client, lab_id, fp)
    assert response.status_code == 200, response.text
    assert response.headers["HX-Trigger"] == "lab-changed"
    run = lab_runner(client.app).get(lab_id)
    assert run is not None and run.action == "build"
    (lab,) = [lab for lab in list_labs(workspace, desc)[0] if lab.id == lab_id]
    files = scan(lab, desc)
    expected = prepare("build", FORM, lab, desc, files, build_view(files, desc)).argv
    assert run.argv == expected
    assert expected[expected.index("--name") + 1] == "clos" and "--print" not in expected
    assert run.wait(20) is not None


def test_accept_rebuilt_changed_is_409_with_new_preview(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    fp = fingerprint_of(get_preview(client, lab_id).text)
    newer = REBUILT + "# the spec changed again\n"
    answers(monkeypatch, rebuilt=newer)
    response = accept(client, lab_id, fp)
    assert response.status_code == 409
    assert PREVIEW_CHANGED in response.text
    assert preview_data(response.text) == {"disk": DISK, "rebuilt": newer}
    assert fingerprint_of(response.text) == fingerprint(DISK, newer)
    assert response.headers["HX-Retarget"] == "#command-dialog"
    assert no_run(client, lab_id)


def test_accept_disk_changed_is_409_with_new_preview(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    fp = fingerprint_of(get_preview(client, lab_id).text)
    edited = DISK + "# adopted from the CLI\n"
    bound_path(workspace, desc, lab_id).write_text(edited)
    response = accept(client, lab_id, fp)
    assert response.status_code == 409
    assert PREVIEW_CHANGED in response.text
    assert preview_data(response.text) == {"disk": edited, "rebuilt": REBUILT}
    assert no_run(client, lab_id)


def test_accept_without_fingerprint_is_409(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    response = client.post(f"/labs/{lab_id}/accept", data=FORM)
    assert response.status_code == 409
    assert PREVIEW_CHANGED in response.text
    assert no_run(client, lab_id)


def test_accept_adopted_without_ack_is_refused(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch, rows=ADOPTED)
    page = get_preview(client, lab_id).text
    assert 'name="drop_adopted" value="1"' in page
    response = accept(client, lab_id, fingerprint_of(page))
    assert response.status_code == 409
    assert ADOPTED_REFUSED in response.text
    assert no_run(client, lab_id)
    # The refusal keeps the preview, so its acknowledgement can be given there.
    assert 'name="drop_adopted" value="1"' in response.text


def test_accept_adopted_with_ack_runs_build(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch, rows=ADOPTED)
    fp = fingerprint_of(get_preview(client, lab_id).text)
    response = accept(client, lab_id, fp, drop_adopted="1")
    assert response.status_code == 200, response.text
    run = lab_runner(client.app).get(lab_id)
    assert run is not None and run.action == "build"
    assert run.wait(20) is not None


def test_accept_bound_file_gone_is_409(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    fp = fingerprint_of(get_preview(client, lab_id).text)
    bound_path(workspace, desc, lab_id).unlink()
    response = accept(client, lab_id, fp)
    assert response.status_code == 409
    assert "no pipeline for" in response.text  # a pipeline is named by its bound file
    assert not has_accept(response.text, lab_id)
    assert no_run(client, lab_id)


def test_accept_bound_file_unreadable_is_409(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    fp = fingerprint_of(get_preview(client, lab_id).text)
    bound_path(workspace, desc, lab_id).write_bytes(b"name: clos\n\xff\xfe\n")
    response = accept(client, lab_id, fp)
    assert response.status_code == 409
    assert "cannot read" in response.text
    assert no_run(client, lab_id)


def test_accept_while_busy_is_409(client, workspace, desc, monkeypatch, tmp_path):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    fp = fingerprint_of(get_preview(client, lab_id).text)
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("FAKE_GATE", str(gate))
    assert client.post(f"/labs/{lab_id}/run", data={"action": "build", **FORM}).status_code == 200
    first = lab_runner(client.app).get(lab_id)
    try:
        response = accept(client, lab_id, fp)
        assert response.status_code == 409
        assert "running build" in response.text
        assert lab_runner(client.app).get(lab_id) is first
    finally:
        gate.touch()
        assert first is not None and first.wait(20) is not None


def test_second_accept_finds_disk_changed(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    fp = fingerprint_of(get_preview(client, lab_id).text)
    assert accept(client, lab_id, fp).status_code == 200
    first = lab_runner(client.app).get(lab_id)
    assert first is not None and first.wait(20) is not None
    bound_path(workspace, desc, lab_id).write_text(REBUILT)  # what the Build wrote
    response = accept(client, lab_id, fp)  # the same Accept, from a second tab
    assert response.status_code == 409
    assert PREVIEW_CHANGED in response.text
    assert NO_CHANGES in response.text and not has_accept(response.text, lab_id)
    assert lab_runner(client.app).get(lab_id) is first


def test_confirm_refuses_preview(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    response = client.post(f"/labs/{lab_id}/confirm", data={"action": "preview", **FORM})
    assert response.status_code == 400
    assert PREVIEW_ONLY in response.text
    assert no_run(client, lab_id)


def test_run_refuses_preview(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    (lab,) = [lab for lab in list_labs(workspace, desc)[0] if lab.id == lab_id]
    files = scan(lab, desc)
    argv = prepare("preview", FORM, lab, desc, files, build_view(files, desc)).argv
    # A valid confirmation: without the refusal, this request would reach the runner.
    form = {"action": "preview", **FORM, "confirmed": confirm_token(argv)}
    response = client.post(f"/labs/{lab_id}/run", data=form)
    assert response.status_code == 400
    assert PREVIEW_ONLY in response.text
    assert no_run(client, lab_id)


def test_fingerprint_covers_both_texts_unambiguously():
    assert fingerprint("ab", "c") != fingerprint("a", "bc")
    assert fingerprint("a", "b") != fingerprint("b", "a")
    assert re.fullmatch(r"[0-9a-f]{64}", fingerprint("", ""))


def test_preview_runs_while_another_command_runs(client, workspace, desc, monkeypatch, tmp_path):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("FAKE_GATE", str(gate))
    assert client.post(f"/labs/{lab_id}/run", data={"action": "build", **FORM}).status_code == 200
    first = lab_runner(client.app).get(lab_id)
    try:
        answers(monkeypatch)  # the running Build keeps its own settings; the preview gets these
        response = get_preview(client, lab_id)
        assert response.status_code == 200
        assert preview_data(response.text) == {"disk": DISK, "rebuilt": REBUILT}
        assert lab_runner(client.app).get(lab_id) is first
    finally:
        gate.touch()
        assert first is not None and first.wait(20) is not None


def test_accept_refused_when_the_check_fails(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    fp = fingerprint_of(get_preview(client, lab_id).text)
    monkeypatch.setenv("FAKE_STDOUT_BY", json.dumps({"--print": REBUILT, "build-status": "?"}))
    page = get_preview(client, lab_id).text
    assert "not checked" in page and fingerprint_of(page) == fp  # the preview still shows
    response = accept(client, lab_id, fp, drop_adopted="1")
    assert response.status_code == 409
    assert "out-of-date check failed" in response.text
    assert no_run(client, lab_id)


def test_accept_refused_when_no_row_answers_for_the_bound_file(
    client, workspace, desc, monkeypatch
):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    others = [{"label": "leafspine@s1", "status": "current", "reason": None}]
    answers(monkeypatch, rows=others)  # the check runs, but says nothing of clos@s1
    page = get_preview(client, lab_id).text
    response = accept(client, lab_id, fingerprint_of(page), drop_adopted="1")
    assert response.status_code == 409
    assert NO_VERDICT in response.text
    assert not has_accept(response.text, lab_id)
    assert no_run(client, lab_id)


def test_accept_without_any_check_runs_build(client, workspace, desc, monkeypatch):
    def no_check(raw):
        (bound,) = [k for k in raw["kinds"] if k["kind"] == "bound-topology"]
        del bound["staleness"]

    install_description(workspace, no_check)
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    response = accept(client, lab_id, fingerprint_of(get_preview(client, lab_id).text))
    assert response.status_code == 200, response.text
    run = lab_runner(client.app).get(lab_id)
    assert run is not None and run.action == "build"
    assert run.wait(20) is not None


@pytest.mark.parametrize("route", ["preview", "status"])
@pytest.mark.parametrize(
    "headers", [{"sec-fetch-site": "cross-site"}, {"origin": "http://evil.example"}]
)
def test_lab_command_gets_refuse_cross_origin_requests(
    client, workspace, desc, monkeypatch, route, headers
):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    answers(monkeypatch)
    response = client.get(f"/partials/labs/{lab_id}/{route}", params=FORM, headers=headers)
    assert response.status_code == 403
    assert no_run(client, lab_id)


def test_a_crlf_bound_file_is_not_reported_as_unchanged(client, workspace, desc, monkeypatch):
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    bound_path(workspace, desc, lab_id).write_bytes(DISK.replace("\n", "\r\n").encode())
    answers(monkeypatch, rebuilt=DISK)  # the LF text: the bytes on disk differ
    response = get_preview(client, lab_id)
    assert response.status_code == 200
    assert NO_CHANGES not in response.text
    assert has_accept(response.text, lab_id)
    assert preview_data(response.text)["disk"] == DISK.replace("\n", "\r\n")
