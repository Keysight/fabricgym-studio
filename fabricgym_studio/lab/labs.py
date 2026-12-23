"""The installation's labs, and Add Lab.

Which file lists the labs, under which key, relative to what, and which rules a new entry
must obey all come from the installation description; nothing here spells core's layout.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from ruamel.yaml import YAML, YAMLError
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from fabricgym_studio.lab.description import Description, LabList

ProblemKind = Literal["missing", "incomplete", "duplicate"]
"""What a lab's problem is (``Lab.problem_kind``); each has its badge (ui.py BADGES)."""


def lab_file_href(lab_id: str, path: str) -> str:
    """The file page (Task 10) of ``path``, relative to the lab's fabric directory."""
    return f"/labs/{lab_id}/file?path={quote(path, safe='/')}"


WORKSPACE_ID = "workspace"
WORKSPACE_NAME = "Workspace"


class LabError(Exception):
    """A lab cannot be added; the message says why and names the file at fault."""


@dataclass(frozen=True)
class Lab:
    id: str
    name: str
    root: Path
    fabric_dir: Path
    is_workspace: bool
    problem: str | None
    problem_kind: ProblemKind | None = None
    """What ``problem`` is, for its badge: ``missing`` (no directory), ``incomplete`` (no
    required subdirectory) or ``duplicate`` (a second entry for a listed root). Set exactly
    when ``problem`` is."""

    def __post_init__(self) -> None:
        if (self.problem is None) != (self.problem_kind is None):
            raise ValueError("a lab's problem and its kind go together")


def _lab_list(desc: Description) -> LabList:
    lab_list = desc.labs_file().lab_list
    if lab_list is None:
        raise LabError("the installation description does not say how labs are listed")
    return lab_list


def _labs_path(workspace: Path, desc: Description) -> Path:
    return workspace / desc.labs_file().path


def _expand(entry: str, workspace: Path, lab_list: LabList) -> Path:
    path = Path(entry)
    if lab_list.expand_user:
        path = path.expanduser()
    if not path.is_absolute():
        path = workspace / path
    return path


def _resolve(entry: str, workspace: Path, lab_list: LabList) -> Path:
    return Path(os.path.realpath(_expand(entry, workspace, lab_list)))


def _lab_id(root: Path) -> str:
    return hashlib.sha256(str(root).encode()).hexdigest()[:12]


def _problem(root: Path, lab_list: LabList) -> tuple[str | None, ProblemKind | None]:
    """The lab's problem and its kind (``Lab.problem_kind``), or (None, None)."""
    if not root.is_dir():
        return f"{root} does not exist", "missing"
    sub = lab_list.requires_subdir
    if sub is not None and not (root / sub).is_dir():
        return f"{root} has no {sub}/ subdirectory", "incomplete"
    return None, None


def _make_lab(root: Path, desc: Description, lab_list: LabList, name: str) -> Lab:
    problem, kind = _problem(root, lab_list)
    return Lab(
        id=_lab_id(root),
        name=name,
        root=root,
        fabric_dir=root / desc.lab_dir_subdir,
        is_workspace=False,
        problem=problem,
        problem_kind=kind,
    )


def _yaml() -> YAML:
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 4096
    return yaml


def _load(path: Path, key: str) -> tuple[str, list[str]]:
    """The file's text and the list under ``key``; ``LabError`` (naming ``path``) on failure."""
    try:
        text = path.read_text()
    except OSError as exc:
        raise LabError(f"cannot read {path}: {exc}") from exc
    try:
        data = _yaml().load(text)
    except YAMLError as exc:
        raise LabError(f"{path} does not parse as YAML: {exc}") from exc
    return text, _entries_of(data, path, key)


def _entries_of(data: Any, path: Path, key: str) -> list[str]:
    if data is None:
        return []
    if not isinstance(data, dict):
        raise LabError(f"{path} must hold a mapping with a '{key}' list")
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise LabError(f"{path}: '{key}' must be a list of paths")
    return [str(v) for v in value]


def _unique_names(roots: list[Path]) -> list[str]:
    names = [r.name for r in roots]
    return [f"{r.parent.name}/{r.name}" if names.count(r.name) > 1 else r.name for r in roots]


def list_labs(workspace: Path, desc: Description) -> tuple[list[Lab], str | None]:
    """The Workspace lab, then the listed labs in file order, plus a parse error or None."""
    lab_list = _lab_list(desc)
    workspace_root = Path(os.path.realpath(workspace))
    sub = lab_list.requires_subdir
    complete = sub is None or (workspace_root / sub).is_dir()
    workspace_lab = Lab(
        id=WORKSPACE_ID,
        name=WORKSPACE_NAME,
        root=workspace,
        fabric_dir=workspace / desc.lab_dir_subdir,
        is_workspace=True,
        problem=None if complete else f"{workspace} has no {sub}/ subdirectory",
        problem_kind=None if complete else "incomplete",
    )
    path = _labs_path(workspace, desc)
    if not path.exists():
        return [workspace_lab], None
    try:
        _, entries = _load(path, lab_list.key)
    except LabError as exc:
        return [workspace_lab], str(exc)
    roots = [_resolve(e, workspace, lab_list) for e in entries]
    names = _unique_names(roots)
    labs: list[Lab] = []
    first_entry: dict[Path, str] = {}
    for entry, root, name in zip(entries, roots, names, strict=True):
        lab = _make_lab(root, desc, lab_list, name)
        if root in first_entry:
            lab = replace(
                lab, problem=f"duplicate of {first_entry[root]}", problem_kind="duplicate"
            )
        else:
            first_entry[root] = entry
        labs.append(lab)
    return [workspace_lab, *labs], None


def find_lab(labs: list[Lab], lab_id: str) -> Lab:
    for lab in labs:
        if lab.id == lab_id:
            return lab
    raise KeyError(lab_id)


def _check_new_root(
    root: Path, typed: str, workspace: Path, listed: list[Path], lab_list: LabList
) -> None:
    # A dangling symlink resolves to a missing target, so test the typed path itself too.
    if root.exists() or os.path.lexists(_expand(typed, workspace, lab_list)):
        raise LabError(f"{root} exists; Add Lab only creates new directories")
    workspace_root = Path(os.path.realpath(workspace))
    if "duplicates" in lab_list.refuses and root in listed:
        raise LabError(f"{typed} is already listed")
    if "nesting" in lab_list.refuses:
        for other, label in [(workspace_root, "the workspace"), *((r, str(r)) for r in listed)]:
            if root == other and label == "the workspace":
                raise LabError(f"{typed} is the workspace itself")
            if root.is_relative_to(other) or other.is_relative_to(root):
                raise LabError(
                    f"{typed} would nest with {label}; labs must not contain each other "
                    f"or the workspace"
                )


_COMMENT = re.compile(r"(?:^|(?<=\s))#[^\n]*", re.MULTILINE)
_SEQ_LINE = re.compile(r"^(?P<dash_col> *)-(?P<gap> +)\S", re.MULTILINE)


def _indent_candidates(text: str) -> list[tuple[int, int, int]]:
    """(mapping, sequence, offset) settings to try, the file's own sequence layout first."""
    found: list[tuple[int, int, int]] = []
    m = _SEQ_LINE.search(text)
    if m is not None:
        offset = len(m["dash_col"])
        found.append((2, offset + 1 + len(m["gap"]), offset))
    found += [(2, 2, 0), (2, 4, 2)]
    return list(dict.fromkeys(found))


def _dump(yaml: YAML, data: Any) -> str:
    out = io.StringIO()
    yaml.dump(data, out)
    return out.getvalue()


def _append_text(path: Path, text: str, key: str, new_entry: str) -> str:
    """``text`` with ``new_entry`` appended to the ``key`` list, or raise ``LabError``.

    Only an edit that provably leaves every other byte of the file alone is returned: the
    parsed-but-unchanged document must dump back to exactly ``text``.
    """
    base = _yaml()
    try:
        data = base.load(text)
    except YAMLError as exc:
        raise LabError(f"{path} does not parse as YAML: {exc}") from exc
    _entries_of(data, path, key)
    if data is None:
        if any(ln.strip() and not ln.lstrip().startswith("#") for ln in text.splitlines()):
            raise LabError(f"{path} holds a bare value, not a mapping with a '{key}' list")
        # Empty or comment-only: keep the text as it is and add the key after it.
        tail = "" if not text or text.endswith("\n") else "\n"
        block = _dump(_yaml(), CommentedMap({key: CommentedSeq([new_entry])}))
        return text + tail + block
    for mapping, sequence, offset in _indent_candidates(text):
        yaml = _yaml()
        yaml.indent(mapping=mapping, sequence=sequence, offset=offset)
        doc = yaml.load(text)
        if _dump(yaml, doc) != text:
            continue
        seq = doc.get(key)
        if seq is None:
            doc[key] = CommentedSeq([new_entry])
        else:
            seq.append(new_entry)
        result = _dump(yaml, doc)
        expected = _entries_of(yaml.load(text), path, key) + [new_entry]
        if _entries_of(_yaml().load(result), path, key) != expected:
            continue
        if _COMMENT.findall(result) != _COMMENT.findall(text):
            continue
        return result
    raise LabError(
        f"cannot add to {path} without reformatting it (its layout is not one the studio can "
        f"round-trip); add {new_entry!r} to '{key}' by hand"
    )


def _first_missing(path: Path) -> Path:
    """The topmost ancestor of ``path`` (or ``path``) that does not exist yet."""
    missing = path
    while not missing.parent.exists():
        missing = missing.parent
    return missing


def check_lab_name(desc: Description, path: str) -> None:
    """Refuse a directory name core's ``lab init`` could not default ``--site-name`` to.

    Core names the lab's site file after the directory (``target.root.name``) and the studio
    does not pass ``--site-name``; so, when the description has ``lab_commands.init``, a
    directory name the description's part pattern rejects would leave a lab that can never get
    a lab type with a site. Raises ``LabError`` before anything is created.
    """
    if "init" not in desc.lab_commands:
        return
    name = Path(path.strip()).name
    if not name:  # blank, '.' or '/': add_lab words its own refusal
        return
    if not re.fullmatch(desc.part_pattern, name):
        raise LabError(f"{name} can't name the lab's site file; choose another directory name.")


def add_lab(workspace: Path, desc: Description, path: str) -> Lab:
    """Create a new lab at ``path`` and append it to the labs file, keeping that file's layout.

    The new file text is staged first; the directories are created only once it is ready, and
    removed again if the final replace fails, so a failed Add Lab leaves nothing behind.
    """
    lab_list = _lab_list(desc)
    typed = path.strip()
    if not typed:
        raise LabError("enter a path for the new lab")
    labs_path = _labs_path(workspace, desc)
    # imported here: access imports Lab from this module
    from fabricgym_studio.lab.access import AccessError, resolve_writable

    try:
        real_labs_path = resolve_writable(labs_path, [], workspace, desc, [])
    except AccessError as exc:
        raise LabError(str(exc)) from exc
    if labs_path.exists():
        existing_text, entries = _load(labs_path, lab_list.key)
    else:
        existing_text, entries = "", []
    listed = [_resolve(e, workspace, lab_list) for e in entries]
    try:
        root = _resolve(typed, workspace, lab_list)
        _check_new_root(root, typed, workspace, listed, lab_list)
    except OSError as exc:  # a name too long for the file system, an unreadable parent
        shown = typed if len(typed) <= 80 else f"{typed[:77]}..."
        raise LabError(f"{shown} cannot be used as a lab path: {exc.strerror or exc}") from exc
    if labs_path.exists():
        updated = _append_text(labs_path, existing_text, lab_list.key, typed)
    else:
        updated = _dump(_yaml(), CommentedMap({lab_list.key: CommentedSeq([typed])}))
    tmp = real_labs_path.with_name(f".{real_labs_path.name}.tmp")
    created = _first_missing(root)
    try:
        real_labs_path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(updated)
        for sub in desc.lab_dir_create:
            (root / desc.lab_dir_subdir / sub).mkdir(parents=True, exist_ok=True)
        tmp.replace(real_labs_path)  # the file a symlink points at, so the link stays
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        if created.exists():
            shutil.rmtree(created, ignore_errors=True)
        raise LabError(f"cannot update {labs_path}: {exc}") from exc
    return _make_lab(root, desc, lab_list, root.name)
