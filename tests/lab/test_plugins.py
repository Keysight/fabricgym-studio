"""Calling core's ``fabricgym.site_files`` hooks for a lab's sites."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from fabricgym_studio.lab import plugins as plugins_mod
from fabricgym_studio.lab.description import Description
from fabricgym_studio.lab.pipelines import LabFile
from fabricgym_studio.lab.plugins import (
    discover_hooks,
    plugin_files,
    site_schema_with_blocks,
)
from tests.lab.conftest import make_lab
from tests.lab.test_pipelines import lab_of


class FakeEntry:
    def __init__(self, name: str, hook: Any = None, error: Exception | None = None) -> None:
        self.name = name
        self._hook = hook
        self._error = error

    def load(self) -> Any:
        if self._error is not None:
            raise self._error
        return self._hook


def site_of(root: Path, desc: Description, site: str, text: str) -> LabFile:
    make_lab(root.parent, desc, root.name, {f"site:site={site}": text})
    rel = desc.kind("site").patterns[0].format(site=site)
    return LabFile(
        rel=rel,
        path=root / desc.lab_dir_subdir / rel,
        kind=desc.kind("site"),
        parts={"site": site},
        shipped=False,
        has_draft=False,
    )


def reply(files: list[dict[str, Any]], block_schema: dict[str, Any] | None = None) -> dict:
    return {"format": 1, "files": files, "block_schema": block_schema}


def entry(path: Path, kind: str = "kt-config") -> dict[str, Any]:
    return {
        "path": str(path),
        "kind": kind,
        "label": "Config",
        "origin": "authored",
        "schema": None,
    }


@pytest.fixture
def setup(tmp_path: Path, description: Description):
    root = tmp_path / "lab1"
    site = site_of(root, description, "s1", "plugins:\n  kt:\n    config: c.yaml\n")
    return lab_of(root, description), site, root


def test_hook_files_hang_off_their_site(setup) -> None:
    lab, site, root = setup
    seen: list[tuple[str, dict]] = []
    target = root / "c.yaml"

    def hook(site_path: str, block: dict) -> dict:
        seen.append((site_path, block))
        return reply([entry(target)], {"type": "object"})

    files, schemas, warnings = plugin_files(lab, [site], {"kt": hook})
    assert warnings == []
    assert seen == [(str(site.path), {"config": "c.yaml"})]
    assert len(files) == 1
    f = files[0]
    assert (f.path, f.kind, f.label, f.origin, f.schema) == (
        target,
        "kt-config",
        "Config",
        "authored",
        None,
    )
    assert (f.plugin, f.site, f.inside_lab) == ("kt", site.path, True)
    assert schemas == {"kt": {"type": "object"}}


def test_block_schema_merged_into_site_schema() -> None:
    base = {"type": "object", "properties": {"name": {"type": "string"}}}
    merged = site_schema_with_blocks(base, {"kt": {"type": "object", "title": "KT"}})
    assert merged["properties"]["plugins"]["properties"]["kt"]["title"] == "KT"
    assert merged["properties"]["name"] == {"type": "string"}
    assert "plugins" not in base["properties"]

    base2 = {"properties": {"plugins": {"type": "object", "properties": {"x": {}}}}}
    merged2 = site_schema_with_blocks(base2, {"kt": {"title": "KT"}})
    assert set(merged2["properties"]["plugins"]["properties"]) == {"x", "kt"}
    assert set(base2["properties"]["plugins"]["properties"]) == {"x"}


def test_raising_hook_is_a_warning(setup) -> None:
    lab, site, _ = setup

    def hook(site_path: str, block: dict) -> dict:
        raise RuntimeError("boom")

    files, schemas, warnings = plugin_files(lab, [site], {"kt": hook})
    assert files == [] and schemas == {}
    assert len(warnings) == 1
    assert "kt" in warnings[0] and site.rel in warnings[0] and "boom" in warnings[0]


@pytest.mark.parametrize(
    "bad",
    [
        "not a dict",
        {"format": 2, "files": [], "block_schema": None},
        {"format": 1, "block_schema": None},
        {"format": 1, "files": [{"path": "/x"}], "block_schema": None},
        reply([{**entry(Path("rel/c.yaml"))}]),
        reply([{**entry(Path("/abs/c.yaml")), "origin": "other"}]),
        reply([entry(Path("/abs/c.yaml"), kind="other-config")]),
        reply([entry(Path("/abs/c.yaml"), kind="kt-")]),
        reply([entry(Path("/abs/nul\0byte.yaml"))]),
        reply([{**entry(Path("/abs/c.yaml")), "schema": {"type": 5}}]),
        reply([], {"type": 5}),
        reply([entry(Path(f"/abs/{i}.yaml")) for i in range(101)]),
    ],
    ids=[
        "notdict",
        "format",
        "nofiles",
        "shortentry",
        "relative",
        "origin",
        "kindprefix",
        "emptykindid",
        "nulpath",
        "badfileschema",
        "badblockschema",
        "toomany",
    ],
)
def test_malformed_reply_is_a_warning(setup, bad: Any) -> None:
    lab, site, _ = setup
    files, schemas, warnings = plugin_files(lab, [site], {"kt": lambda s, b: bad})
    assert files == [] and schemas == {}
    assert len(warnings) == 1 and "kt" in warnings[0] and site.rel in warnings[0]


def test_slow_or_escaping_plugin_is_contained(
    setup, tmp_path: Path, description: Description
) -> None:
    lab, site, root = setup
    outside = tmp_path / "elsewhere.yaml"
    link = root / "link.yaml"
    link.symlink_to(outside)
    site2 = site_of(root, description, "s2", "plugins:\n  slow:\n    x: 1\n")

    def slow(site_path: str, block: dict) -> dict:
        time.sleep(2)
        return reply([])

    def escaping(site_path: str, block: dict) -> dict:
        return reply([entry(outside), entry(link), entry(root / "in.yaml")])

    start = time.monotonic()
    files, _, warnings = plugin_files(
        lab, [site, site2], {"kt": escaping, "slow": slow}, timeout_s=0.2
    )
    assert time.monotonic() - start < 1.5
    assert len(warnings) == 1 and "slow" in warnings[0] and "timed out" in warnings[0]
    by_path = {f.path: f.inside_lab for f in files}
    assert by_path == {outside: False, link: False, root / "in.yaml": True}


def test_dotdot_escape_is_outside(setup) -> None:
    lab, site, root = setup
    path = root / ".." / "x.yaml"
    files, _, warnings = plugin_files(lab, [site], {"kt": lambda s, b: reply([entry(path)])})
    assert warnings == [] and [f.inside_lab for f in files] == [False]


def test_timeout_is_one_deadline_for_all_calls(setup, description: Description) -> None:
    lab, site, root = setup
    site2 = site_of(root, description, "s2", "plugins:\n  slow:\n    x: 1\n")
    site3 = site_of(root, description, "s3", "plugins:\n  slow2:\n    x: 1\n")
    target = root / "c.yaml"

    def quick(site_path: str, block: dict) -> dict:
        time.sleep(0.15)
        return reply([entry(target)])

    def hang(site_path: str, block: dict) -> dict:
        time.sleep(2)
        return reply([])

    start = time.monotonic()
    files, _, warnings = plugin_files(
        lab, [site, site2, site3], {"kt": quick, "slow": hang, "slow2": hang}, timeout_s=0.2
    )
    assert time.monotonic() - start < 0.5
    assert [f.path for f in files] == [target]
    assert len(warnings) == 2 and all("timed out" in w for w in warnings)


def test_site_without_block_not_called(tmp_path: Path, description: Description) -> None:
    root = tmp_path / "lab1"
    plain = site_of(root, description, "s1", "name: s1\n")
    other = site_of(root, description, "s2", "plugins:\n  other:\n    a: 1\n")
    broken = site_of(root, description, "s3", "plugins: [\n")
    listed = site_of(root, description, "s4", "plugins: [kt]\n")
    null = site_of(root, description, "s5", "plugins:\n  kt:\n")
    calls: list[str] = []

    def hook(site_path: str, block: dict) -> dict:
        calls.append(site_path)
        return reply([])

    files, _, warnings = plugin_files(
        lab_of(root, description), [plain, other, broken, listed, null], {"kt": hook}
    )
    assert calls == [] and files == [] and warnings == []


def test_discover_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(group: str) -> list[FakeEntry]:
        assert group == "fabricgym.site_files"
        return [FakeEntry("ok", lambda s, b: {}), FakeEntry("bad", error=ImportError("nope"))]

    monkeypatch.setattr(plugins_mod, "entry_points", fake)
    hooks, warnings = discover_hooks()
    assert list(hooks) == ["ok"]
    assert len(warnings) == 1 and "bad" in warnings[0] and "nope" in warnings[0]
