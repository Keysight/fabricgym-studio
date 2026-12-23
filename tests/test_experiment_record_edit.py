"""Editing an experiment's record before its first run:
the record opens in the file editor under the ``experiment`` id, is checked against core's
record schema, and Save then runs ``fabricgym experiment validate``."""

import json
import re
import sys
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import pytest
from fabricgym.methodologies import (
    EXPERIMENT_TAG,
    METHODOLOGY_TAG,
    Methodology,
    MethodologyRegistry,
    Next,
    group_experiments,
)
from fabricgym.reporting import Slot
from fabricgym.runs import runs_dir
from fabricgym.testing import finished_run, write_experiment_record
from pydantic import BaseModel, ConfigDict

from fabricgym_studio.lab.drafts import file_sha
from fabricgym_studio.security import EDIT_FILES, Access

pytestmark = pytest.mark.unit


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cycles: int = 20
    locations: list[str] = []
    mode: Literal["fast", "slow"] | None = None


DEMO = Methodology(
    id="demo.sweep",
    title="Demo sweep",
    params=_Params,
    key=lambda p, t: "k",
    run_key=lambda m: (m.get("tags") or {}).get("demo.rig"),
    slot=lambda m: Slot("base", "Baseline", "combine", (0,)),
    label=lambda m: "x",
    plan=lambda p, f, d: Next((), complete=True),
)


def _registry():
    registry = MethodologyRegistry()
    registry.register(DEMO)
    return registry


def _recorder(tmp_path, *, exit_code=0, text="ok"):
    script = tmp_path / "recorder.py"
    calls = tmp_path / "argv.json"
    script.write_text(
        "import json, sys\n"
        f"open({str(calls)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        f"print({text!r})\n"
        f"sys.exit({exit_code})\n"
    )
    return (sys.executable, str(script)), calls


def _url(name: str, route: str = "file") -> str:
    return f"/labs/experiment/{route}?path={quote(name, safe='')}"


def _data(page: str) -> dict:
    m = re.search(r'<script type="application/json" id="file-data">(.*?)</script>', page, re.S)
    assert m, "no file-data block"
    return json.loads(m.group(1))


def _record(root: Path, name: str = "e1") -> Path:
    write_experiment_record(root, name, "demo.sweep", target="clos", params={"cycles": 5})
    (found,) = [e for e in group_experiments(_registry(), [], root) if e.name == name]
    assert found.setup is not None and found.setup.path is not None
    return found.setup.path  # core's layout, read through its public API


@pytest.fixture
def make(make_client, workspace, tmp_path):
    def make_(*, exit_code=0, text="ok", **kw):
        command, calls = _recorder(tmp_path, exit_code=exit_code, text=text)
        client = make_client(methodology_registry=_registry(), lab_command=command, **kw)
        return client, calls

    return make_


def test_a_created_experiments_record_opens_editable_with_its_schema(make, tmp_path):
    path = _record(tmp_path)
    client, _ = make()
    response = client.get(_url("e1"))
    assert response.status_code == 200
    data = _data(response.text)
    assert data["readOnly"] is False
    assert data["text"] == path.read_text()
    assert data["baseSha"] == file_sha(path)
    params = data["schema"]["properties"]["params"]
    assert set(params["properties"]) == {"cycles", "locations", "mode"}


def test_save_writes_the_record_then_runs_validate(make, tmp_path):
    path = _record(tmp_path)
    client, calls = make(text="step  slot\ncomplete")
    text = path.read_text().replace("cycles: 5", "cycles: 7")
    form = {"path": "e1", "text": text, "base_sha": file_sha(path)}
    response = client.post("/labs/experiment/save", data=form)
    assert response.status_code == 200, response.text
    assert path.read_text() == text
    assert json.loads(calls.read_text()) == ["experiment", "validate", "e1"]
    assert response.json()["check"] == {"ok": True, "problems": []}


def test_a_record_validate_refuses_is_kept_and_its_problems_come_back(make, tmp_path):
    path = _record(tmp_path)
    client, _ = make(exit_code=2, text="error: no deployed fabric clos\nerror: second <b>")
    text = path.read_text().replace("cycles: 5", "cycles: 8")
    form = {"path": "e1", "text": text, "base_sha": file_sha(path)}
    response = client.post("/labs/experiment/save", data=form)
    assert response.status_code == 200
    assert path.read_text() == text  # kept, as `create` keeps a refused record
    assert response.json()["check"] == {
        "ok": False,
        "problems": ["no deployed fabric clos", "second <b>"],
    }


def test_a_record_that_fails_the_schema_is_not_saved_or_validated(make, tmp_path):
    path = _record(tmp_path)
    before = path.read_text()
    client, calls = make()
    form = {
        "path": "e1",
        "text": before.replace("cycles: 5", "cycles: five"),
        "base_sha": file_sha(path),
    }
    response = client.post("/labs/experiment/save", data=form)
    assert response.status_code == 422
    assert path.read_text() == before and not calls.exists()


def test_once_the_experiment_has_run_its_record_is_read_only(make, tmp_path):
    path = _record(tmp_path)
    finished_run(
        runs_dir(tmp_path),
        "r1",
        tags={METHODOLOGY_TAG: "demo.sweep", EXPERIMENT_TAG: "e1", "demo.rig": "a"},
    )
    client, calls = make()
    page = client.get(_url("e1"))
    assert page.status_code == 200
    assert _data(page.text)["readOnly"] is True
    assert "first run" in page.text
    form = {"path": "e1", "text": path.read_text() + "#\n", "base_sha": file_sha(path)}
    assert client.post("/labs/experiment/save", data=form).status_code == 403
    assert not path.read_text().endswith("#\n") and not calls.exists()


def test_save_without_run_commands_saves_and_says_validate_did_not_run(make, tmp_path):
    path = _record(tmp_path)
    client, calls = make(access_policy=lambda r: Access(frozenset({EDIT_FILES}), "no commands"))
    text = path.read_text() + "# note\n"
    form = {"path": "e1", "text": text, "base_sha": file_sha(path)}
    response = client.post("/labs/experiment/save", data=form)
    assert response.status_code == 200
    assert path.read_text() == text and not calls.exists()
    assert response.json()["check"] == {"ok": None, "problems": ["no commands"]}


@pytest.mark.parametrize("name", ["nope", "../e1", "e1/record.yaml", "", "/etc/passwd"])
def test_only_a_named_experiments_own_record_is_served(make, tmp_path, name):
    _record(tmp_path)
    client, _ = make()
    assert client.get(_url(name)).status_code == 404
    form = {"path": name, "text": "x: 1\n", "base_sha": ""}
    assert client.post("/labs/experiment/save", data=form).status_code in (403, 404)


def test_a_record_whose_methodology_is_not_installed_is_not_served(make, tmp_path):
    write_experiment_record(tmp_path, "e2", "other.thing", target="clos")
    client, _ = make()
    assert client.get(_url("e2")).status_code == 404


def test_a_record_validate_stopped_by_a_namespace_change_says_how_to_accept_it(make, tmp_path):
    from fabricgym_studio.tasks import NAMESPACE_CHANGED_NOTE

    path = _record(tmp_path)
    client, _ = make(exit_code=4, text="error: fabricgym-otg now declares namespace 'x'")
    text = path.read_text().replace("cycles: 5", "cycles: 9")
    form = {"path": "e1", "text": text, "base_sha": file_sha(path)}
    check = client.post("/labs/experiment/save", data=form).json()["check"]
    assert check["ok"] is False
    assert check["problems"][-1] == NAMESPACE_CHANGED_NOTE
    assert "fabricgym-otg now declares namespace 'x'" in check["problems"][0]


def test_a_records_choose_one_params_are_pickers(make, tmp_path):
    # A parameter the methodology's schema gives an enum is drawn as a picker, like a lab
    # file's choice field: the values come from the record schema, not from lab choices.
    _record(tmp_path)
    client, _ = make()
    assert _data(client.get(_url("e1")).text)["choicesUrl"] == _url("e1", "choices")
    choices = client.get(_url("e1", "choices")).json()["choices"]
    assert choices["paths"] == [{"path": "params/mode", "source": "enum:params/mode"}]
    assert [r["value"] for r in choices["values"]["enum:params/mode"]] == ["fast", "slow"]
    assert choices["readOnly"] is False and choices["create"] == []


def test_a_frozen_records_pickers_are_read_only(make, tmp_path):
    _record(tmp_path)
    finished_run(
        runs_dir(tmp_path),
        "r1",
        tags={METHODOLOGY_TAG: "demo.sweep", EXPERIMENT_TAG: "e1", "demo.rig": "a"},
    )
    client, _ = make()
    assert client.get(_url("e1", "choices")).json()["choices"]["readOnly"] is True
