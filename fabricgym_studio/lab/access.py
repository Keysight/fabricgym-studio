"""What the studio may read and write: the one allow-list every file route goes through.

Each path is canonicalised ONCE with ``os.path.realpath`` of the raw path (no lexical
normalisation first, so ``link/../x`` lands where the kernel would put it), and both
containment and classification are decided on that real path. Routes must pass the Path that
``resolve_writable`` / ``resolve_readable`` return to ``save``, ``draft_path`` and file reads,
never the raw one. Which files are authored comes from the installation description; nothing
here spells the layout. A file's draft is allowed exactly when the file is.

Experiment records live in the results tree, outside every lab and the workspace. They are
admitted only by exact real path, from ``records``: the caller lists the records of
experiments that may still change (no run yet), as it lists plugin files.

On a case-insensitive volume (macOS) realpath keeps the case it is given, so a path is also
checked against the disk: every existing component below the lab root, fabric directory or
workspace must be spelled exactly as ``os.listdir`` of its parent spells it, else AccessError.
Components that do not exist yet are not checked. On a case-sensitive filesystem this is a no-op.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

from fabricgym_studio.lab.description import Description
from fabricgym_studio.lab.drafts import DRAFT_SUFFIX
from fabricgym_studio.lab.labs import Lab
from fabricgym_studio.lab.plugins import PluginFile


class AccessError(Exception):
    """The path is outside what the studio may read or write."""


def _real(path: Path) -> Path:
    return Path(os.path.realpath(path))


CASE_MISMATCH = "path case does not match the file on disk"


def _case_matches(real: Path, labs: list[Lab], workspace: Path, desc: Description) -> bool:
    """Whether each existing component of ``real`` below its root is spelled as on disk."""
    roots = [_real(workspace)]
    roots += [_real((workspace / f.path).parent) for f in desc.installation_files]
    for lab in labs:
        roots += [_real(lab.root), _real(lab.fabric_dir)]
    covering = [r for r in roots if real.is_relative_to(r)]
    if not covering:
        return True
    current = max(covering, key=lambda r: len(r.parts))
    for part in real.relative_to(current).parts:
        try:
            names = os.listdir(current)
        except OSError:
            return True  # not a directory (or unreadable): nothing below it exists to compare
        if part not in names:
            if os.path.lexists(current / part):
                return False  # the filesystem found it under another spelling
            return True  # a new component; everything below it is new too
        current = current / part
    return True


def _owner_of_draft(real: Path) -> Path | None:
    """The file a draft's real path belongs to, or None when it is not a draft's name."""
    name = real.name
    if name.startswith(".") and name.endswith(DRAFT_SUFFIX) and len(name) > 1 + len(DRAFT_SUFFIX):
        return real.with_name(name[1 : -len(DRAFT_SUFFIX)])
    return None


def _is_record(real: Path, records: Iterable[Path]) -> bool:
    return any(real == _real(r) for r in records)


def _writable_real(
    real: Path,
    labs: list[Lab],
    workspace: Path,
    desc: Description,
    plugin_files: list[PluginFile],
    records: Iterable[Path] = (),
) -> bool:
    if _is_record(real, records):
        return True
    real_workspace = _real(workspace)
    for f in desc.installation_files:
        if real == _real(workspace / f.path):
            return real.is_relative_to(real_workspace)
    for lab in labs:
        base = _real(lab.fabric_dir)
        if real.is_relative_to(base):
            hit = desc.classify(real.relative_to(base).as_posix())
            if hit is not None:
                if hit[0].origin == "authored":
                    return True
                return False  # a generated classification wins over a plugin's claim
    for pf in plugin_files:
        if real == _real(pf.path) and pf.origin == "authored" and pf.inside_lab:
            return any(real.is_relative_to(_real(lab.root)) for lab in labs)
    return False


def _readable_real(
    real: Path,
    labs: list[Lab],
    workspace: Path,
    desc: Description,
    plugin_files: list[PluginFile],
    records: Iterable[Path] = (),
) -> bool:
    if _is_record(real, records):
        return True
    if any(real.is_relative_to(_real(lab.root)) for lab in labs):
        return True
    for f in desc.installation_files:
        if real.is_relative_to(_real((workspace / f.path).parent)):
            return True
    return any(real == _real(pf.path) for pf in plugin_files)


def resolve_writable(
    path: Path,
    labs: list[Lab],
    workspace: Path,
    desc: Description,
    plugin_files: list[PluginFile],
    records: Iterable[Path] = (),
) -> Path:
    """The real path of ``path`` when it may be written (or its draft may), else AccessError."""
    real = _real(path)
    owner = _owner_of_draft(real)
    records = tuple(records)
    if (
        owner is not None
        and _writable_real(_real(owner), labs, workspace, desc, plugin_files, records)
    ) or _writable_real(real, labs, workspace, desc, plugin_files, records):
        if not all(_case_matches(p, labs, workspace, desc) for p in (real, owner or real)):
            raise AccessError(CASE_MISMATCH)
        return real
    raise AccessError(f"{path} is not a file the studio may write")


def _generated_in_lab(real: Path, labs: list[Lab], desc: Description) -> bool:
    """Whether ``real`` is a file of a generated kind in a lab's fabric directory."""
    for lab in labs:
        base = _real(lab.fabric_dir)
        if real.is_relative_to(base):
            hit = desc.classify(real.relative_to(base).as_posix())
            return hit is not None and hit[0].origin == "generated"
    return False


def resolve_overridable(path: Path, labs: list[Lab], workspace: Path, desc: Description) -> Path:
    """The real path of ``path`` when the editor's override may write it (or its draft): a
    file of a generated kind in a lab, which ``resolve_writable`` refuses. Nothing else: not
    an authored file (it needs no override), a plugin's, a config file or one of no kind."""
    real = _real(path)
    owner = _owner_of_draft(real)
    if _generated_in_lab(_real(owner) if owner is not None else real, labs, desc):
        if not all(_case_matches(p, labs, workspace, desc) for p in (real, owner or real)):
            raise AccessError(CASE_MISMATCH)
        return real
    raise AccessError(f"{path} is not a generated file the override may write")


def resolve_readable(
    path: Path,
    labs: list[Lab],
    workspace: Path,
    desc: Description,
    plugin_files: list[PluginFile],
    records: Iterable[Path] = (),
) -> Path:
    real = _real(path)
    owner = _owner_of_draft(real)
    records = tuple(records)
    if (
        owner is not None
        and _readable_real(_real(owner), labs, workspace, desc, plugin_files, records)
    ) or _readable_real(real, labs, workspace, desc, plugin_files, records):
        if not all(_case_matches(p, labs, workspace, desc) for p in (real, owner or real)):
            raise AccessError(CASE_MISMATCH)
        return real
    raise AccessError(f"{path} is not a file the studio may read")


def writable(
    path: Path,
    labs: list[Lab],
    workspace: Path,
    desc: Description,
    plugin_files: list[PluginFile],
    records: Iterable[Path] = (),
) -> bool:
    try:
        resolve_writable(path, labs, workspace, desc, plugin_files, records)
    except AccessError:
        return False
    return True


def readable(
    path: Path,
    labs: list[Lab],
    workspace: Path,
    desc: Description,
    plugin_files: list[PluginFile],
) -> bool:
    try:
        resolve_readable(path, labs, workspace, desc, plugin_files)
    except AccessError:
        return False
    return True
