"""The compare render cache under ``<results root>/.fabricgym-studio/compare/``.

A render is keyed by the ordered run ids, each run's catalog fingerprint,
the FabricGym version and the registered report ids (spec "Compare
reports"). This module is the only code that writes there; run directories
are never written.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from fabricgym import __version__
from fabricgym.runs import RunEntry

STUDIO_DIRNAME = ".fabricgym-studio"
CACHE_DIRNAME = "compare"
STAGING_DIRNAME = ".staging"
INDEX_FILE = "index.json"
KEY_FILE = "key.json"
OPENED_FILE = "last-opened"
TOUCH_INTERVAL_S = 3600


def cache_root(results_root: Path) -> Path:
    """Compare renders: ``.fabricgym-studio/compare`` in the results root. The
    studio owns that directory; core's old ``reports/_compare`` is never read."""
    return Path(results_root) / STUDIO_DIRNAME / CACHE_DIRNAME


@dataclass(frozen=True)
class RenderKey:
    run_ids: tuple[str, ...]
    fingerprints: tuple[tuple[str, str, int | None], ...]
    version: str
    report_ids: tuple[str, ...]
    # The plugin packages the server loaded, as sorted (name, version) pairs: a
    # report rendered without a plugin must not be served once it is installed.
    plugins: tuple[tuple[str, str], ...] = ()
    # The viewer's "Show findings" choice: a page rendered with findings must
    # not be served to a viewer who hid them, nor the other way round.
    show_findings: bool = True

    def to_json(self) -> dict:
        data: dict = {
            "run_ids": list(self.run_ids),
            "fingerprints": [list(f) for f in self.fingerprints],
            "version": self.version,
            "report_ids": list(self.report_ids),
            "plugins": [list(p) for p in self.plugins],
        }
        # Written only when off, so renders cached before the setting keep their digest.
        if not self.show_findings:
            data["show_findings"] = False
        return data

    @classmethod
    def from_json(cls, data: dict) -> RenderKey:
        return cls(
            run_ids=tuple(data["run_ids"]),
            fingerprints=tuple((f[0], f[1], f[2]) for f in data["fingerprints"]),
            version=data["version"],
            report_ids=tuple(data["report_ids"]),
            plugins=tuple((p[0], p[1]) for p in data.get("plugins", ())),
            show_findings=data.get("show_findings", True),
        )

    def digest(self) -> str:
        canonical = json.dumps(self.to_json(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def make_key(
    entries: Sequence[RunEntry],
    report_ids: Iterable[str],
    plugins: Mapping[str, str] | None = None,
    *,
    show_findings: bool = True,
) -> RenderKey:
    return RenderKey(
        run_ids=tuple(e.run_id for e in entries),
        fingerprints=tuple(e.fingerprint for e in entries),
        version=__version__,
        report_ids=tuple(sorted(set(report_ids))),
        plugins=tuple(sorted((plugins or {}).items())),
        show_findings=show_findings,
    )


@dataclass(frozen=True)
class ReportOutcome:
    id: str
    title: str
    status: Literal["rendered", "refused", "error"]
    html: str | None
    verdict: str | None
    reasons: tuple[str, ...]
    error: str | None

    def to_json(self) -> dict:
        data = asdict(self)
        data["reasons"] = list(self.reasons)
        return data

    @classmethod
    def from_json(cls, data: dict) -> ReportOutcome:
        return cls(**{**data, "reasons": tuple(data.get("reasons", ()))})


def write_index(directory: Path, outcomes: Sequence[ReportOutcome]) -> None:
    (directory / INDEX_FILE).write_text(json.dumps([o.to_json() for o in outcomes], indent=1))


def read_index(directory: Path) -> list[ReportOutcome] | None:
    try:
        return [
            ReportOutcome.from_json(d) for d in json.loads((directory / INDEX_FILE).read_text())
        ]
    except (OSError, ValueError, TypeError, KeyError):
        return None


def load(root: Path, key: RenderKey) -> list[ReportOutcome] | None:
    """The cached outcomes for ``key``, or None for any miss or damage."""
    directory = root / key.digest()
    try:
        if RenderKey.from_json(json.loads((directory / KEY_FILE).read_text())) != key:
            return None
    except (OSError, ValueError, TypeError, KeyError):
        return None
    outcomes = read_index(directory)
    if outcomes is None:
        return None
    for o in outcomes:
        if o.status == "rendered" and not (o.html and (directory / o.html).is_file()):
            return None
    return outcomes


def promote(staging_dir: Path, root: Path, key: RenderKey) -> Path:
    """Make ``staging_dir`` the cached render for ``key``, atomically."""
    (staging_dir / KEY_FILE).write_text(json.dumps(key.to_json(), indent=1))
    target = root / key.digest()
    root.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(staging_dir, target)
    except OSError:
        if not target.is_dir():
            raise
        if load(root, key) is not None:
            # Another job promoted a valid render for this key first; keep it.
            shutil.rmtree(staging_dir, ignore_errors=True)
            return target
        # The existing render is damaged (load rejected it): replace it.
        shutil.rmtree(target)
        os.rename(staging_dir, target)
    return target


def touch_opened(directory: Path, now: float) -> None:
    path = directory / OPENED_FILE
    try:
        if now - float(path.read_text()) < TOUCH_INTERVAL_S:
            return
    except (OSError, ValueError):
        pass
    try:
        path.write_text(repr(now))
    except OSError:
        # Best effort: a read-only cache or a removed directory must not fail a hit.
        pass


def last_opened(directory: Path) -> float:
    try:
        return float((directory / OPENED_FILE).read_text())
    except (OSError, ValueError):
        return directory.stat().st_mtime


def clear_staging(root: Path) -> None:
    shutil.rmtree(root / STAGING_DIRNAME, ignore_errors=True)


_SIZE = re.compile(r"(\d+)(B|KB|MB|GB|TB)", re.IGNORECASE)
_SIZE_UNITS = {"B": 1, "KB": 10**3, "MB": 10**6, "GB": 10**9, "TB": 10**12}
_AGE = re.compile(r"(\d+)([hdw])")
_AGE_UNITS = {"h": 3600, "d": 86_400, "w": 604_800}


def parse_size(text: str) -> int:
    m = _SIZE.fullmatch(text.strip())
    if not m:
        raise ValueError(f"size {text!r}: use a whole number and B, KB, MB, GB or TB, e.g. 2GB")
    return int(m.group(1)) * _SIZE_UNITS[m.group(2).upper()]


def parse_age(text: str) -> float:
    m = _AGE.fullmatch(text.strip())
    if not m:
        raise ValueError(f"age {text!r}: use a whole number and h, d or w, e.g. 30d")
    return float(int(m.group(1)) * _AGE_UNITS[m.group(2)])


@dataclass(frozen=True)
class Render:
    path: Path
    size: int
    opened: float
    run_ids: tuple[str, ...] | None


def _size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def list_renders(root: Path) -> list[Render]:
    if not root.is_dir():
        return []
    out = []
    for child in sorted(root.iterdir()):
        if child.name == STAGING_DIRNAME or not child.is_dir():
            continue
        try:
            run_ids: tuple[str, ...] | None = RenderKey.from_json(
                json.loads((child / KEY_FILE).read_text())
            ).run_ids
        except (OSError, ValueError, TypeError, KeyError):
            run_ids = None
        out.append(Render(child, _size(child), last_opened(child), run_ids))
    return out


def plan_prune(
    renders: Sequence[Render],
    *,
    run_exists: Callable[[str], bool],
    unused_for: float | None,
    max_size: int | None,
    now: float,
) -> list[Render]:
    """Renders to delete: orphans first, then stale, then least recently opened to fit."""
    if unused_for is None and max_size is None:
        orphans = [r for r in renders if r.run_ids is None or not all(map(run_exists, r.run_ids))]
        return orphans + [r for r in renders if r not in orphans]
    plan = [r for r in renders if r.run_ids is None or not all(map(run_exists, r.run_ids))]
    if unused_for is not None:
        plan += [r for r in renders if r not in plan and now - r.opened > unused_for]
    if max_size is not None:
        rest = sorted((r for r in renders if r not in plan), key=lambda r: r.opened)
        total = sum(r.size for r in rest)
        for r in rest:
            if total <= max_size:
                break
            plan.append(r)
            total -= r.size
    return plan
