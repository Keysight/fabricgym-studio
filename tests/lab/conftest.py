"""Fixtures for the Lab Browser tests: a workspace holding a description and its schemas."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from fabricgym_studio.lab.description import Description, load_description

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "lab"
DESCRIPTION_FILE = "fabricgym-schema.json"
# Variables core's installation code reads (locate.py, versions.py, api.py).
_CORE_ENV = {"FABRICGYM_BOOTSTRAP_DIR", "FABRICGYM_PINNED_VERSION", "FABRICGYM_RESULTS_ROOT"}


@pytest.fixture(scope="session")
def core_workspace(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The workspace the installed core's ``fabricgym setup`` wrote, description and schemas."""
    workspace = tmp_path_factory.mktemp("core-setup")
    # Setup records the workspace in a bootstrap dir ($HOME/.fabricgym unless overridden);
    # point both at tmp paths so no real bootstrap dir can be found or rewritten.
    home = tmp_path_factory.mktemp("core-home")
    boot = tmp_path_factory.mktemp("core-boot")
    # Nothing from the caller's environment may steer core's installation lookup.
    env = {k: v for k, v in os.environ.items() if k not in _CORE_ENV}
    env.update(HOME=str(home), FABRICGYM_BOOTSTRAP_DIR=str(boot))
    # The CLI that lives beside this interpreter, i.e. the installed core.
    exe = Path(sys.executable).parent / "fabricgym"
    result = subprocess.run(
        [str(exe), "setup", "--dir", str(workspace), "--non-interactive"],
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return workspace


def install_description(
    workspace: Path, mutate: Callable[[dict[str, Any]], None] | None = None
) -> None:
    """Copy the fixture description, and every schema file it names, into ``workspace``.

    ``mutate`` may edit the parsed description before it is written.
    """
    raw = json.loads((FIXTURES / DESCRIPTION_FILE).read_text())
    if mutate is not None:
        mutate(raw)
    names = [f["schema"] for f in raw["installation_files"]]
    names += [k["schema"] for k in raw["kinds"]]
    (workspace / DESCRIPTION_FILE).write_text(json.dumps(raw))
    for name in names:
        if name is None:
            continue
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIXTURES / name, target)


def load_modified(workspace: Path, mutate: Callable[[dict[str, Any]], None]) -> Description:
    """Load the fixture description after ``mutate`` edited its parsed JSON."""
    install_description(workspace, mutate)
    return load_description(workspace)


@pytest.fixture
def description(tmp_path: Path) -> Description:
    install_description(tmp_path)
    return load_description(tmp_path)


def make_lab(workspace: Path, desc: Description, name: str, files: Mapping[str, str]) -> Path:
    """Create ``workspace/name`` with files keyed ``"<kind>:<part>=<value>,..."``.

    Each key is turned into a path with the kind's first pattern, so tests never spell one.
    """
    lab = workspace / name
    root = lab / desc.lab_dir_subdir
    for sub in desc.lab_dir_create:
        (root / sub).mkdir(parents=True, exist_ok=True)
    for key, content in files.items():
        kind, _, spec = key.partition(":")
        parts = dict(item.split("=", 1) for item in spec.split(",") if item)
        path = root / desc.kind(kind).patterns[0].format(**parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return lab
