"""bin/fabricgym-studio is a thin `uv run` wrapper around the console script."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "bin" / "fabricgym-studio"


def test_wrapper_is_executable() -> None:
    assert WRAPPER.is_file()
    assert os.access(WRAPPER, os.X_OK)


def test_wrapper_runs_the_declared_console_script() -> None:
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    assert "fabricgym-studio" in scripts
    exec_lines = [line for line in WRAPPER.read_text().splitlines() if line.startswith("exec ")]
    assert exec_lines == ['exec uv run --project "$DIR" fabricgym-studio "$@"']
