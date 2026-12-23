"""Guard: the lab fixture is the installed core's installation description, byte for byte.

The fixture is the studio's copy of the contract core owns. When core regenerates
``fabricgym-schema.json`` or a schema it names, this test fails until the fixture is
refreshed from core (copy the files over, then rerun the lab tests).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from .conftest import DESCRIPTION_FILE, FIXTURES


def _named_schemas() -> list[str]:
    raw = json.loads((FIXTURES / DESCRIPTION_FILE).read_text())
    names = [f["schema"] for f in raw["installation_files"]] + [k["schema"] for k in raw["kinds"]]
    return sorted({n for n in names if n})


def _assert_fresh(name: str, core_workspace: Path) -> None:
    fixture = (FIXTURES / name).read_bytes()
    core = (core_workspace / name).read_bytes()
    # Decoded text, so pytest prints a line diff instead of a bytes repr.
    assert fixture.decode() == core.decode(), (
        f"tests/fixtures/lab/{name} is stale against the installed core. Refresh it: run "
        f"`fabricgym setup --non-interactive` into a temporary workspace and copy {name} "
        f"from there into {FIXTURES}."
    )
    assert fixture == core, f"{name} differs from core's in line endings or encoding only"


def test_fixture_description_equals_cores_generated_file(core_workspace: Path) -> None:
    _assert_fresh(DESCRIPTION_FILE, core_workspace)


@pytest.mark.parametrize("schema", _named_schemas())
def test_fixture_schema_equals_cores(schema: str, core_workspace: Path) -> None:
    _assert_fresh(schema, core_workspace)
