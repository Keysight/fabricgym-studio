"""The justfile's gates run every test the repo has, the editor bundle's node tests included."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _recipes() -> dict[str, dict]:
    assert shutil.which("just"), "just is not installed (the gates under test are its recipes)"
    out = subprocess.run(
        ["just", "--dump", "--dump-format", "json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    recipes: dict[str, dict] = json.loads(out)["recipes"]
    return recipes


def _body(recipe: dict) -> str:
    return "\n".join(
        "".join(part if isinstance(part, str) else "" for part in line) for line in recipe["body"]
    )


def test_just_test_runs_the_editor_bundles_node_tests() -> None:
    recipes = _recipes()
    assert "test-js" in [d["recipe"] for d in recipes["test"]["dependencies"]]
    body = _body(recipes["test-js"])
    assert "node --test scripts/editor-bundle/" in body
    assert "skipped" in body  # locally, without node (or its node_modules) it says so


def test_test_js_fails_in_ci_without_node(tmp_path: Path) -> None:
    """In CI a missing node is a failed gate, not a skipped one: the JS tests did not run."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("just", "sh"):
        found = shutil.which(tool)
        assert found
        (bin_dir / tool).symlink_to(found)
    env = {**os.environ, "CI": "1", "PATH": str(bin_dir)}
    run = subprocess.run(
        [str(bin_dir / "just"), "test-js"], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert run.returncode != 0
    assert "node is not installed" in run.stderr + run.stdout
    assert "skipped" not in run.stderr + run.stdout


def test_test_js_fails_in_ci_without_node_modules(tmp_path: Path) -> None:
    """The same for a bundle whose dependencies were never installed (no ``npm ci``)."""
    assert shutil.which("node"), "node is required: without it this tests the other branch"
    root = tmp_path / "repo"
    (root / "scripts" / "editor-bundle").mkdir(parents=True)
    shutil.copy(ROOT / "justfile", root / "justfile")
    env = {**os.environ, "CI": "1"}
    run = subprocess.run(["just", "test-js"], cwd=root, env=env, capture_output=True, text=True)
    assert run.returncode != 0
    assert "node_modules" in run.stderr + run.stdout
    assert "skipped" not in run.stderr + run.stdout
