"""A lab's files classified by the installation description and linked into pipelines.

A pipeline is one bound file with the files it was made from (found by shared name parts),
the deployed files made from it (found by name, then by recorded hash) and the shared files
(credentials and the like) that its files reference. Nothing here spells core's layout:
kinds are named by their description ids and paths come from the description's patterns.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, NamedTuple

import yaml
from fabricgym.fabric import BoundTopology, DeployedTopology
from pydantic import ValidationError

from fabricgym_studio.lab.description import Description, Kind
from fabricgym_studio.lab.drafts import draft_path
from fabricgym_studio.lab.labs import Lab

SPEC = "fabric-spec"
SITE = "site"
DISCOVERED = "site-discovered"
BOUND = "bound-topology"
DEPLOYED = "deployed-topology"
DESTROYED = "destroyed"


@dataclass(frozen=True)
class LabFile:
    rel: str
    path: Path
    kind: Kind | None
    parts: Mapping[str, str]
    shipped: bool
    has_draft: bool

    @property
    def origin(self) -> str:
        return self.kind.origin if self.kind is not None else "authored"


@dataclass(frozen=True)
class DeployedLink:
    file: LabFile
    linked_by: Literal["parts", "hash"]
    stale: bool
    destroyed: bool
    state: str = "deployed"
    """The file's ``state`` as core records it: ``deployed``, ``failed`` or ``destroyed``.
    Anything but destroyed is a live deploy, which Deploy will not go over (Cleanup first)."""


@dataclass(frozen=True)
class Pipeline:
    fabric: str
    site: str
    label: str
    spec: LabFile | None
    site_file: LabFile | None
    discovered: LabFile | None
    bound: LabFile | None
    deployed: list[DeployedLink] = field(default_factory=list)
    shared: list[LabFile] = field(default_factory=list)


class Unlinked(NamedTuple):
    """A deployed file no pipeline claims: why, and whether it is already destroyed (False when
    it cannot be read, so Cleanup is still offered and core's plan explains)."""

    file: LabFile
    reason: str
    destroyed: bool


@dataclass(frozen=True)
class LabView:
    """A lab's files arranged for its page.

    A file appears once as a pipeline's bound file, in ``unpaired``, in ``other`` or in
    ``unlinked_deployed``. Files a pipeline is made from or references are repeated under every
    pipeline they belong to: a site or spec file under each pipeline whose parts match it, a
    shared file (credentials and the like) under each pipeline that references it.

    ``unpaired`` is every classified file that is in no pipeline and is not a deployed file:
    specs and sites nothing was built from, plus shared files no pipeline references. They are
    listed rather than dropped, so nothing in the directory is hidden. ``other`` holds files of
    no kind; ``unlinked_deployed`` holds each deployed file that could not be linked, with why.
    """

    pipelines: list[Pipeline]
    unpaired: list[LabFile]
    other: list[LabFile]
    unlinked_deployed: list[Unlinked]


def _inside(path: Path, root: Path) -> bool:
    return Path(os.path.realpath(path)).is_relative_to(root)


def scan(lab: Lab, desc: Description) -> list[LabFile]:
    """Every file under the lab's fabric directory, classified, in path order.

    Dot-led segments are skipped, and so is any symlink (file or directory) whose target
    leaves the lab root, so nothing outside the lab is listed, read or offered for writing.
    """
    root = Path(os.path.realpath(lab.root))
    base = lab.fabric_dir
    if not base.is_dir() or not _inside(base, root):
        return []
    prefix = f"{desc.lab_dir_subdir}/"
    files: list[LabFile] = []
    seen_dirs: set[Path] = set()
    for dirpath, dirnames, filenames in os.walk(base, followlinks=True):
        here = Path(dirpath)
        real = Path(os.path.realpath(here))
        if real in seen_dirs:
            dirnames[:] = []
            continue
        seen_dirs.add(real)
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and _inside(here / d, root)
        )
        for name in sorted(filenames):
            path = here / name
            if name.startswith(".") or not _inside(path, root) or not path.is_file():
                continue
            rel = path.relative_to(base).as_posix()
            hit = desc.classify(rel)
            files.append(
                LabFile(
                    rel=rel,
                    path=path,
                    kind=hit[0] if hit else None,
                    parts=hit[1] if hit else {},
                    shipped=lab.is_workspace and f"{prefix}{rel}" in desc.shipped,
                    has_draft=draft_path(path).exists(),
                )
            )
    return sorted(files, key=lambda f: f.rel)


LOAD_ERRORS = (OSError, ValueError, yaml.YAMLError, ValidationError)

_MAX_PROBLEMS = 3


def describe_load_error(exc: BaseException) -> str:
    """One short line saying why a file failed to load, for showing beside it.

    A validation error lists each distinct problem once, with the list positions it occurs at
    folded into ranges (``nodes[0-11].control_address: Field required``), at most
    ``_MAX_PROBLEMS`` of them; a YAML error gives its line and column; anything else keeps its
    first line.
    """
    if isinstance(exc, ValidationError):
        return _describe_validation(exc)
    if isinstance(exc, yaml.MarkedYAMLError) and exc.problem_mark is not None:
        mark = exc.problem_mark
        return f"line {mark.line + 1}, column {mark.column + 1}: {exc.problem or exc.context}"
    text = str(exc).strip()
    return text.splitlines()[0] if text else type(exc).__name__


def _describe_validation(exc: ValidationError) -> str:
    groups: dict[tuple[tuple[str | None, ...], str], list[tuple[int, ...]]] = {}
    for err in exc.errors(include_url=False):
        names = tuple(None if isinstance(p, int) else str(p) for p in err["loc"])
        indices = tuple(p for p in err["loc"] if isinstance(p, int))
        groups.setdefault((names, err["msg"]), []).append(indices)
    problems = [f"{_path(names, at)}: {msg}" for (names, msg), at in groups.items()]
    shown = problems[:_MAX_PROBLEMS]
    if len(problems) > _MAX_PROBLEMS:
        shown.append(f"and {len(problems) - _MAX_PROBLEMS} more")
    return "; ".join(shown)


def _path(names: tuple[str | None, ...], at: list[tuple[int, ...]]) -> str:
    """``names`` joined with dots, each list position (None) shown as the ranges of indices it
    took across ``at``."""
    out = ""
    position = 0
    for name in names:
        if name is None:
            out += f"[{_ranges(sorted({idx[position] for idx in at}))}]"
            position += 1
        else:
            out += f".{name}" if out else name
    return out or "file"


def _ranges(values: list[int]) -> str:
    spans: list[list[int]] = []
    for v in values:
        if spans and v == spans[-1][1] + 1:
            spans[-1][1] = v
        else:
            spans.append([v, v])
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


def _label(parts: Mapping[str, str], default_site: str | None) -> str:
    """``fabric`` for the default (local) site, else ``fabric@site``; from the parts alone."""
    fabric, site = parts.get("fabric", ""), parts.get("site", "")
    return fabric if not site or site == default_site else f"{fabric}@{site}"


def file_label(f: LabFile, desc: Description) -> str:
    """The label a file's fabric and site parts give it (``fabric``, or ``fabric@site``)."""
    return _label(f.parts, default_site(desc))


def default_site(desc: Description) -> str | None:
    """The site a bound file's name may leave out (its pattern's default), or None."""
    for pattern in desc.kind(BOUND).patterns:
        if "site" in pattern.defaults:
            return pattern.defaults["site"]
    return None


class Parsed:
    """Each file's YAML, and each bound file's hash, parsed at most once per view."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._errors: dict[str, str] = {}
        self._hashes: dict[str, str | None] = {}

    def _load(self, f: LabFile) -> None:
        if f.rel not in self._data:
            try:
                self._data[f.rel] = yaml.safe_load(f.path.read_text())
                self._errors.pop(f.rel, None)
            except LOAD_ERRORS as exc:
                self._data[f.rel] = None
                self._errors[f.rel] = describe_load_error(exc)

    def raw_field(self, f: LabFile, name: str) -> Any:
        """The value of ``name`` (None when absent). Raises ValueError when the file is unreadable
        or is not a mapping, so a caller can tell that from a missing key."""
        self._load(f)
        if f.rel in self._errors:
            raise ValueError(f"cannot read {f.rel}: {self._errors[f.rel]}")
        data = self._data[f.rel]
        if data is None:
            return None
        if not isinstance(data, dict):
            raise ValueError(f"{f.rel} is not a mapping")
        return data.get(name)

    def field(self, f: LabFile, name: str) -> str | None:
        self._load(f)
        data = self._data[f.rel]
        value = data.get(name) if isinstance(data, dict) else None
        return value if isinstance(value, str) else None

    def bound_hash(self, f: LabFile) -> str | None:
        """The bound file's ``content_hash()``, or None when it cannot be loaded."""
        if f.rel not in self._hashes:
            try:
                self._hashes[f.rel] = BoundTopology.load_yaml(f.path).content_hash()
            except LOAD_ERRORS:
                self._hashes[f.rel] = None
        return self._hashes[f.rel]


def _input_match(bound: LabFile, other: LabFile) -> bool:
    shared = bound.parts.keys() & other.parts.keys()
    return bool(shared) and all(bound.parts[k] == other.parts[k] for k in shared)


def build_view(files: list[LabFile], desc: Description) -> LabView:
    by_kind: dict[str, list[LabFile]] = {}
    other: list[LabFile] = []
    for f in files:
        if f.kind is None:
            other.append(f)
        else:
            by_kind.setdefault(f.kind.kind, []).append(f)

    bounds = by_kind.get(BOUND, [])
    parsed = Parsed()
    default = default_site(desc)
    hash_field = next(
        (i.field for i in desc.kind(DEPLOYED).inputs if i.by == "hash" and i.field), None
    )
    pipelines: list[Pipeline] = []
    attached: set[str] = set()
    for b in bounds:
        slots: dict[str, LabFile | None] = {SPEC: None, SITE: None, DISCOVERED: None}
        for inp in desc.kind(BOUND).inputs:
            if inp.by != "parts" or inp.kind not in slots:
                continue
            slots[inp.kind] = next(
                (f for f in by_kind.get(inp.kind, []) if _input_match(b, f)), None
            )
        pipeline = Pipeline(
            fabric=b.parts.get("fabric", ""),
            site=b.parts.get("site", ""),
            label=_label(b.parts, default),
            spec=slots[SPEC],
            site_file=slots[SITE],
            discovered=slots[DISCOVERED],
            bound=b,
        )
        pipelines.append(pipeline)
        attached.update(f.rel for f in (b, *(s for s in slots.values() if s is not None)))

    unlinked: list[Unlinked] = []
    for d in by_kind.get(DEPLOYED, []):
        link = _link_deployed(d, pipelines, parsed, hash_field, default)
        if isinstance(link, Unlinked):
            unlinked.append(link)
        else:
            target, deployed_link = link
            target.deployed.append(deployed_link)

    for pipeline in pipelines:
        _attach_shared(pipeline, by_kind, attached, parsed)

    deployed_rels = {d.rel for d in by_kind.get(DEPLOYED, [])}
    unpaired = [
        f
        for f in files
        if f.kind is not None and f.rel not in attached and f.rel not in deployed_rels
    ]
    return LabView(pipelines, unpaired, other, unlinked)


def _link_deployed(
    d: LabFile,
    pipelines: list[Pipeline],
    parsed: Parsed,
    hash_field: str | None,
    default_site: str | None,
) -> tuple[Pipeline, DeployedLink] | Unlinked:
    """Link ``d`` to a pipeline, or say why it cannot be linked.

    ``stale`` is True only when both hashes are known and differ, so it is also False when
    the bound file failed to load (its hash is unknown).
    """
    name = _label(d.parts, default_site)
    if hash_field is not None and hash_field not in DeployedTopology.model_fields:
        why = (
            f"{name}: the installation description says deployed files record their bound "
            f"file's hash in {hash_field}, which a deployed topology does not have"
        )
        return Unlinked(d, why, False)
    try:
        deployed = DeployedTopology.load_yaml(d.path)
    except LOAD_ERRORS as exc:
        why = (
            f"{name} could not be read as a deployed topology "
            f"({describe_load_error(exc)}), so it cannot be linked"
        )
        return Unlinked(d, why, False)
    recorded = getattr(deployed, hash_field, None) if hash_field else None
    destroyed = deployed.state.value == DESTROYED
    target = next((p for p in pipelines if p.bound and _input_match(p.bound, d)), None)
    how: Literal["parts", "hash"] = "parts"
    if target is None and recorded:
        how = "hash"
        target = next(
            (p for p in pipelines if p.bound and parsed.bound_hash(p.bound) == recorded), None
        )
    if target is None or target.bound is None:
        hash_name = hash_field or "recorded hash"
        why = (
            f"no bound file pairs with {name} and none matches its {hash_name}"
            if recorded
            else f"no bound file pairs with {name} and it records no {hash_name}"
        )
        return Unlinked(d, why, destroyed)
    current = parsed.bound_hash(target.bound)
    stale = bool(recorded and current and recorded != current)
    return target, DeployedLink(d, how, stale, destroyed, deployed.state.value)


def _names(f: LabFile) -> set[str]:
    """The names a reference may use for ``f``: its path with its kind's pattern's fixed text
    around the placeholders removed (``creds`` for ``<dir>/{label}.<ext>``; ``a@b`` for
    ``<dir>/{x}@{y}.<ext>``), the way a field naming a file is written."""
    if f.kind is None:
        return set()
    names: set[str] = set()
    for pattern in f.kind.patterns:
        head = pattern.path.partition("{")[0]
        tail = pattern.path.rpartition("}")[2]
        if f.rel.startswith(head) and f.rel.endswith(tail) and len(f.rel) > len(head + tail):
            names.add(f.rel[len(head) : len(f.rel) - len(tail)])
    return names


def _attach_shared(
    pipeline: Pipeline,
    by_kind: Mapping[str, list[LabFile]],
    attached: set[str],
    parsed: Parsed,
) -> None:
    members = [pipeline.spec, pipeline.site_file, pipeline.discovered, pipeline.bound]
    for member in members:
        if member is None or member.kind is None:
            continue
        for ref in member.kind.references:
            if ref.entry_of is not None or "/" in ref.path:
                continue  # names an entry inside a file, or a nested field: not a whole file
            value = parsed.field(member, ref.path)
            if value is None:
                continue
            for candidate in by_kind.get(ref.kind, []):
                if value in _names(candidate) and candidate not in pipeline.shared:
                    pipeline.shared.append(candidate)
                    attached.add(candidate.rel)


def new_pipeline_choices(view: LabView) -> list[tuple[str, str]]:
    """(spec, site) pairs with a spec file and a site file that are not yet built together."""
    specs = {p.spec.parts["fabric"] for p in view.pipelines if p.spec and "fabric" in p.spec.parts}
    sites = {
        p.site_file.parts["site"]
        for p in view.pipelines
        if p.site_file and "site" in p.site_file.parts
    }
    for f in view.unpaired:
        if f.kind is None:
            continue
        if f.kind.kind == SPEC and "fabric" in f.parts:
            specs.add(f.parts["fabric"])
        elif f.kind.kind == SITE and "site" in f.parts:
            sites.add(f.parts["site"])
    built = {(p.fabric, p.site) for p in view.pipelines if p.bound is not None}
    return [(s, t) for s in sorted(specs) for t in sorted(sites) if (s, t) not in built]
