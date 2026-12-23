"""Running core's ``lab status`` and ``lab choices`` (lab/guide.py)."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from fabricgym_studio.lab import guide
from fabricgym_studio.lab.commands import ArgvError
from fabricgym_studio.lab.description import load_description
from fabricgym_studio.lab.guide import GuideFailure, lab_choices, lab_command_argv, lab_status
from fabricgym_studio.lab.labs import Lab
from fabricgym_studio.lab_routes import LabContext
from fabricgym_studio.security import Access
from tests.lab.conftest import FIXTURES, install_description

FAKE = FIXTURES / "fake_fabricgym.py"
PREFIX = (sys.executable, str(FAKE))
GUIDE = FIXTURES / "guide"


@pytest.fixture
def ctx(tmp_path: Path) -> LabContext:
    install_description(tmp_path)
    return LabContext(
        workspace=tmp_path,
        desc=load_description(tmp_path),
        labs=[],
        labs_error=None,
        version_warning=None,
        access=Access(frozenset()),
    )


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    root = tmp_path / "demo"
    return Lab("abc123", "demo", root, root / "fabric", False, None)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch):
    def set_up(mode: str = "json", **env: str) -> None:
        monkeypatch.setenv("FAKE_MODE", mode)
        for k, v in env.items():
            monkeypatch.setenv(k, v)

    return set_up


def test_status_argv_from_description(ctx, lab, tmp_path):
    """The argv the child gets is the description's, with the lab filled in."""
    log = tmp_path / "argv.json"
    wrapper = tmp_path / "wrap.py"
    wrapper.write_text(
        "import json, sys\n"
        f"open({str(log)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        "print('{\"format\": 2}')\n"
    )
    assert lab_status(ctx, lab, prefix=(sys.executable, str(wrapper))) == {"format": 2}
    expected = [a.replace("{lab}", str(lab.root)) for a in ctx.desc.lab_commands["status"].argv]
    assert json.loads(log.read_text()) == expected


def test_status_returns_fixture_as_parsed(ctx, lab, fake):
    text = (GUIDE / "status-l2-missing-credentials.json").read_text()
    fake(FAKE_STDOUT=text)
    assert lab_status(ctx, lab, prefix=PREFIX) == json.loads(text)


STATUS_FIXTURES = [
    "status-clab",
    "status-l2-missing-credentials",
    "status-smoke-passed",
    "status-tgen-two-ready",
    "status-tgen-one-ready",
    "status-tgen-earlier-deploy",
    "status-tgen-smoke-failed",
    "status-nofit",
]
PIPELINE_KEYS = {"fabric", "site", "platform", "endpoint", "bound", "deployed", "needs", "steps"}
STEP_IDS = ["shape", "first-test", "details", "discover", "build", "deploy", "smoke"]


@pytest.mark.parametrize("name", STATUS_FIXTURES)
def test_status_fixtures_have_core_shape(ctx, lab, fake, name):
    """Core's own model cannot be imported here (private), so its keys are spelled out."""
    fake(FAKE_STDOUT=(GUIDE / f"{name}.json").read_text())
    result = lab_status(ctx, lab, prefix=PREFIX)
    assert not isinstance(result, GuideFailure)
    assert {"format", "lab_dir", "pipelines", "edges", "unpaired", "warnings"} <= set(result)
    for p in result["pipelines"]:
        assert PIPELINE_KEYS <= set(p) and "first_test" in p and "smoke" in p
        assert [s["id"] for s in p["steps"]] == STEP_IDS


def test_smoke_passed_fixture_is_a_passed_smoke(ctx, lab, fake):
    fake(FAKE_STDOUT=(GUIDE / "status-smoke-passed.json").read_text())
    result = lab_status(ctx, lab, prefix=PREFIX)
    assert not isinstance(result, GuideFailure)
    p = result["pipelines"][0]
    assert {s["id"]: s["state"] for s in p["steps"]}["smoke"] == "done"
    assert p["smoke"]["traffic"] is True and p["smoke"]["completed"] is True


def test_status_not_json_is_failure(ctx, lab, fake):
    fake(FAKE_STDOUT="Traceback (most recent call last):\n  boom")
    result = lab_status(ctx, lab, prefix=PREFIX)
    assert isinstance(result, GuideFailure)
    assert result.command == "lab status"
    assert "Traceback" in result.message


def test_status_nonzero_exit_is_failure_even_with_valid_json(ctx, lab, fake):
    fake(FAKE_STDOUT='{"format": 2}', FAKE_EXIT="2")
    result = lab_status(ctx, lab, prefix=PREFIX)
    assert isinstance(result, GuideFailure) and result.command == "lab status"


def test_status_timeout_is_failure(ctx, lab, fake, monkeypatch):
    monkeypatch.setattr(guide, "TIMEOUT_S", 0.3)
    fake(FAKE_STDOUT='{"format": 2}', FAKE_HANG="1")
    result = lab_status(ctx, lab, prefix=PREFIX)
    assert isinstance(result, GuideFailure)
    assert "timed out" in result.message


def test_choices_against_workspace(ctx, fake, tmp_path):
    log = tmp_path / "argv.json"
    wrapper = tmp_path / "wrap.py"
    wrapper.write_text(
        "import json, sys\n"
        f"open({str(log)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        f"print(open({str(GUIDE / 'choices.json')!r}).read())\n"
    )
    result = lab_choices(ctx, None, prefix=(sys.executable, str(wrapper)))
    assert result == json.loads((GUIDE / "choices.json").read_text())
    assert json.loads(log.read_text()) == [
        a.replace("{lab}", str(ctx.workspace)) for a in ctx.desc.lab_commands["choices"].argv
    ]


def test_choices_for_a_lab(ctx, lab, fake):
    fake(FAKE_STDOUT=(GUIDE / "choices.json").read_text())
    result = lab_choices(ctx, lab, prefix=PREFIX)
    assert not isinstance(result, GuideFailure) and "sources" in result


@pytest.mark.parametrize("text", ['{"format": 1}', '{"format": 3}', '{"pipelines": []}', "[1]"])
def test_unknown_format_is_failure(ctx, lab, fake, text):
    fake(FAKE_STDOUT=text)
    result = lab_status(ctx, lab, prefix=PREFIX)
    assert isinstance(result, GuideFailure)
    assert result.command == "lab status"


def test_description_without_the_command_is_failure(ctx, lab):
    bare = LabContext(**{**ctx.__dict__, "desc": _without(ctx.desc, "choices")})
    result = lab_choices(bare, lab, prefix=PREFIX)
    assert isinstance(result, GuideFailure) and "lab_commands.choices" in result.message


def _without(desc, key):
    from dataclasses import replace

    return replace(desc, lab_commands={k: v for k, v in desc.lab_commands.items() if k != key})


def test_choices_reads_format_1_and_status_reads_format_2(ctx, lab, fake):
    fake(FAKE_STDOUT='{"format": 2}')
    assert lab_status(ctx, lab, prefix=PREFIX) == {"format": 2}
    assert isinstance(lab_choices(ctx, lab, prefix=PREFIX), GuideFailure)


def test_lab_command_argv_fills_lab_and_values(ctx, lab):
    assert lab_command_argv(ctx.desc, "init", lab, {"type": "containerlab+linux-host"}) == [
        "lab",
        "init",
        "--type",
        "containerlab+linux-host",
        "--lab-dir",
        str(lab.root),
    ]
    assert lab_command_argv(ctx.desc, "remove", lab, {"path": "specs/x.yaml"}) == [
        "lab",
        "remove",
        "specs/x.yaml",
        "--lab-dir",
        str(lab.root),
    ]


def test_lab_command_argv_missing_key_names_setup(ctx, lab):
    bare = replace(ctx.desc, lab_commands={})
    with pytest.raises(ArgvError, match="fabricgym setup"):
        lab_command_argv(bare, "init", lab, {"type": "x"})


def test_lab_command_argv_unfilled_placeholder_is_refused(ctx, lab):
    with pytest.raises(ArgvError, match=r"\{type\}.*fabricgym setup"):
        lab_command_argv(ctx.desc, "init", lab, {})


def test_lab_command_argv_refuses_a_value_read_as_an_option(ctx, lab):
    with pytest.raises(ArgvError, match="option"):
        lab_command_argv(ctx.desc, "init", lab, {"type": "--lab-dir"})


STATUS_FIXTURES_NO_TYPE = ["status-no-lab-type", "status-no-lab-type-stray"]


@pytest.mark.parametrize("name", STATUS_FIXTURES_NO_TYPE)
def test_no_lab_type_fixtures(ctx, lab, fake, name):
    fake(FAKE_STDOUT=(GUIDE / f"{name}.json").read_text())
    result = lab_status(ctx, lab, prefix=PREFIX)
    assert not isinstance(result, GuideFailure)
    assert result["pipelines"] == [] and result["no_lab_type"]["reason"]
    assert result["lab_dir"] == "/labs/demo"


def test_choices_fixture_offers_three_featured_of_six(ctx, lab, fake):
    fake(FAKE_STDOUT=(GUIDE / "choices.json").read_text())
    rows = lab_choices(ctx, lab, prefix=PREFIX)["sources"]["shapes"]
    assert len(rows) == 6 and sum(r["featured"] for r in rows) == 3
    assert [r["rank"] for r in rows] == sorted(r["rank"] for r in rows)
    assert {"title", "blurb", "recommended", "creates", "fill_in", "first_tests"} <= set(rows[0])


@pytest.mark.parametrize("name", STATUS_FIXTURES)
def test_status_fixtures_carry_the_lab_type_and_step_sentences(ctx, lab, fake, name):
    fake(FAKE_STDOUT=(GUIDE / f"{name}.json").read_text())
    result = lab_status(ctx, lab, prefix=PREFIX)
    assert result["no_lab_type"] is None
    for p in result["pipelines"]:
        assert p["lab_type"] and all("does" in s for s in p["steps"])


def test_no_studio_sentences_left():
    assert not hasattr(guide, "STEP_SENTENCES")


def test_step_label_is_lab_type():
    assert guide.STEP_LABELS["shape"] == "Lab Type"
