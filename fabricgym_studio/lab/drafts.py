"""Drafts kept beside each file, schema validation and the Save that is gated on it.

A draft is a hidden sibling of the file it edits (``dir/.<name>.studio-draft``), so the
file's directory is the only place an edit in progress can live and listings never show it.
Save writes the real file only when the disk still holds what the editor started from
(``base_sha``) and the text passes the file's schema.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import yaml
from jsonschema import Draft202012Validator
from jsonschema.validators import validator_for
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import MarkedYAMLError, YAMLError

from fabricgym_studio.lab.secrets import redacted_message, touches_secret

DRAFT_SUFFIX: Final = ".studio-draft"
_NEW_FILE_MODE: Final = 0o644
_NEW_DRAFT_MODE: Final = 0o600


def draft_path(path: Path) -> Path:
    """Where ``path``'s draft lives: ``dir/.<name>.studio-draft``, from the lexical directory."""
    return path.with_name(f".{path.name}{DRAFT_SUFFIX}")


def _atomic_write(target: Path, text: str, mode: int) -> None:
    """Write ``text`` to ``target`` through a temp file in the same directory and ``os.replace``."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_draft(path: Path, text: str) -> None:
    """Write ``path``'s draft with the owner file's permission bits, or 0600 when there is none.

    A draft of a 0600 credentials file must not be readable by anyone the file is not.
    """
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        mode = _NEW_DRAFT_MODE
    _atomic_write(draft_path(path), text, mode)


def read_draft(path: Path) -> str | None:
    try:
        return draft_path(path).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None


def discard_draft(path: Path) -> None:
    draft_path(path).unlink(missing_ok=True)


@dataclass(frozen=True)
class Issue:
    line: int | None
    column: int | None
    message: str


class _KeyCollision(Exception):
    def __init__(self, path: list[Any], key: str) -> None:
        super().__init__(key)
        self.path = path
        self.key = key


def _stringify_keys(node: Any, path: list[Any] | None = None) -> Any:
    """Mapping keys as strings, as JSON has them, so jsonschema never sees an int or a bool key.

    Two keys with the same text once stringified (``1`` and ``"1"``) raise ``_KeyCollision``
    instead of one silently replacing the other.
    """
    here = path or []
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for k, v in node.items():
            key = str(k)
            if key in out:
                raise _KeyCollision(here, key)
            out[key] = _stringify_keys(v, [*here, key])
        return out
    if isinstance(node, list):
        return [_stringify_keys(v, [*here, i]) for i, v in enumerate(node)]
    return node


def _line_of(root: Any, path: list[Any]) -> int | None:
    """The 1-based line of the deepest node on ``path`` that ruamel located (the key's line
    for a mapping entry), or None when not even the first step can be located."""
    line: int | None = None
    node = root
    for step in path:
        try:
            if isinstance(node, CommentedMap):
                step = [k for k in node if k == step or str(k) == step][-1:] or step
                step = step[0] if isinstance(step, list) else step
                if step not in node:
                    return line
                line = node.lc.key(step)[0] + 1
            elif isinstance(node, CommentedSeq) and isinstance(step, int):
                line = node.lc.item(step)[0] + 1
            else:
                return line
            node = node[step]
        except (KeyError, IndexError, TypeError):
            return line
    return line


VALIDATE_MAX_BYTES: Final = 1024 * 1024


def validate(
    text: str,
    schema: dict[str, Any] | None,
    *,
    json_file: bool = False,
    plain: bool = False,
    secrets: Sequence[str] = (),
) -> list[Issue]:
    """Parse errors first (and only those), then schema errors in document order.

    The data the schema sees is what core loads: ``json.loads``, or PyYAML's ``safe_load``
    (YAML 1.1, so ``yes`` is a boolean). ruamel parses the same text only for line numbers
    (and is stricter about duplicate keys). An empty or comment-only YAML document is ``None``
    and goes to the schema as it is. JSON schema errors carry no line: the standard parser
    keeps no positions. Text over 1 MiB and nesting too deep to parse come back as Issues.
    ``plain`` marks text that is neither YAML nor JSON (a config template): nothing to check.
    A schema error at, below or above one of the ``secrets`` pointers gets a message that leaves
    the value out (jsonschema words its messages with the offending value in them).
    """
    if plain:
        return []
    if len(text.encode("utf-8")) > VALIDATE_MAX_BYTES:
        return [Issue(None, None, "file too large to validate")]
    try:
        return _validate(text, schema, json_file, tuple(secrets))
    except RecursionError:
        return [Issue(None, None, "nesting too deep to validate")]


_MAPPING_VALUES = "mapping values are not allowed here"
_KEY_WITH_VALUE = re.compile(r"^\s*([^\s#][^:#]*?):\s+(\S.*?)\s*$")


def _explained(text: str, line: int, problem: str) -> str:
    """``problem`` at ``line`` (1-based), with why when YAML's words alone do not say it.

    "mapping values are not allowed here" on an indented ``key: value`` most often means the
    line it is indented under has a value after its colon (a credential entry's name typed
    after the placeholder's colon: ``name: eos``), so nothing can sit under it. That line is
    named by its key only: its value could be a secret the editor masks."""
    if problem != _MAPPING_VALUES:
        return problem
    lines = text.splitlines()
    if not 1 <= line <= len(lines):
        return problem
    here = lines[line - 1]
    indent = len(here) - len(here.lstrip())
    for number in range(line - 1, 0, -1):
        above = lines[number - 1]
        if not above.strip() or above.lstrip().startswith("#"):
            continue
        if len(above) - len(above.lstrip()) >= indent:
            continue
        m = _KEY_WITH_VALUE.match(above)
        if m is None or m.group(2).startswith(("|", ">", "&", "!", "{", "[")):
            return problem
        return (
            f"{problem}: line {number} ({m.group(1)}:) has a value after its colon, so the lines "
            "indented under it cannot belong to it. A key that holds the lines below it, "
            "such as a credential entry's name, goes before the colon with nothing after it."
        )
    return problem


def _validate(
    text: str, schema: dict[str, Any] | None, json_file: bool, secrets: tuple[str, ...]
) -> list[Issue]:
    located: Any = None
    if json_file:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return [Issue(exc.lineno, exc.colno, exc.msg)]
    else:
        try:
            located = YAML(typ="rt").load(text)
        except MarkedYAMLError as exc:
            mark = exc.problem_mark or exc.context_mark
            problem = exc.problem or exc.context or "invalid YAML"
            if mark is None:
                return [Issue(None, None, str(problem))]
            return [
                Issue(mark.line + 1, mark.column + 1, _explained(text, mark.line + 1, str(problem)))
            ]
        except YAMLError as exc:
            return [Issue(None, None, str(exc))]
        try:
            data = _stringify_keys(yaml.safe_load(text))
        except _KeyCollision as exc:
            line = _line_of(located, [*exc.path, exc.key])
            return [Issue(line, None, f"key {exc.key!r} appears twice once keys are read as text")]
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            problem = getattr(exc, "problem", None) or str(exc)
            if mark is None:
                return [Issue(None, None, str(problem))]
            return [
                Issue(mark.line + 1, mark.column + 1, _explained(text, mark.line + 1, str(problem)))
            ]
    if schema is None:
        return []
    cls = validator_for(schema, default=Draft202012Validator)
    errors = sorted(cls(schema).iter_errors(data), key=lambda e: [str(p) for p in e.absolute_path])
    line_of = (lambda path: _line_of(located, path)) if located is not None else (lambda _p: None)

    def issue(path: list[Any], err: Any) -> Issue:
        if err.validator == "type" and err.instance is None and path:
            # A key with nothing after its colon (a field a picked method added, still to fill):
            # said so, which tells nothing of a secret's value either.
            return Issue(line_of(path), None, f"{path[-1]} is empty")
        message = err.message
        if secrets and touches_secret(path, secrets):
            message = redacted_message(str(err.validator), err.validator_value, message)
        return Issue(line_of(path), None, message)

    issues = []
    for err in errors:
        path = list(err.absolute_path)
        picked = _picked(schema, err)
        if picked is None:
            issues.append(issue(path, err))
            continue
        # One of several kinds picked by a fixed field (a credential entry's `method`): the
        # problem is that field, or the picked kind's own, not "matches none of the forms".
        field, kinds = picked
        value = err.instance.get(field)
        kind = kinds.get(str(value)) if value is not None else None
        if kind is None:
            where = [*path, field] if field in err.instance else path
            issues.append(
                Issue(line_of(where), None, f"{field} must be one of: {', '.join(sorted(kinds))}")
            )
            continue
        sub = {**kind, "$defs": schema.get("$defs", {})}
        for e in cls(sub).iter_errors(err.instance):
            here = [*path, *e.absolute_path]
            if e.validator == "additionalProperties" and isinstance(e.instance, dict):
                # A field the picked kind lacks (left over from another method, or misspelt):
                # flagged on its own line, by name; the loader refuses it too.
                known = set(_resolved(schema, kind).get("properties", {}))
                for extra in e.instance:
                    if extra not in known:
                        issues.append(
                            Issue(
                                line_of([*here, extra]),
                                None,
                                f"{extra} is not a field of {field} {value}: remove it",
                            )
                        )
                continue
            issues.append(issue(here, e))
    issues.sort(key=lambda i: (i.line is None, i.line or 0))
    return issues


def _resolved(root: dict[str, Any], node: Any) -> dict[str, Any]:
    """``node`` with a local ``$ref`` followed (``#/$defs/...``)."""
    for _ in range(32):
        ref = node.get("$ref") if isinstance(node, dict) else None
        if not (isinstance(ref, str) and ref.startswith("#/")):
            break
        node = root
        for seg in ref[2:].split("/"):
            node = node.get(seg, {}) if isinstance(node, dict) else {}
    return node if isinstance(node, dict) else {}


def _picked(root: dict[str, Any], err: Any) -> tuple[str, dict[str, dict[str, Any]]] | None:
    """For a failed ``oneOf`` over a mapping whose branches each fix one shared field with a
    ``const`` (a credential entry's ``method``): that field and each value's branch."""
    if err.validator != "oneOf" or not isinstance(err.instance, dict):
        return None
    if not isinstance(err.validator_value, list) or not err.validator_value:
        return None
    branches = [_resolved(root, b) for b in err.validator_value]
    if not all(isinstance(b.get("properties"), dict) for b in branches):
        return None
    for field in branches[0]["properties"]:
        consts = [_resolved(root, b["properties"].get(field)).get("const") for b in branches]
        if all(c is not None for c in consts):
            return field, {str(c): b for c, b in zip(consts, branches, strict=True)}
    return None


def file_sha(path: Path) -> str:
    """SHA-256 of the file's bytes; ``""`` when it does not exist."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return ""


class ConflictError(Exception):
    """The file on disk is not what the editor started from."""

    def __init__(self, disk_text: str) -> None:
        super().__init__("the file changed on disk")
        self.disk_text = disk_text


class InvalidError(Exception):
    def __init__(self, issues: list[Issue]) -> None:
        super().__init__(f"{len(issues)} schema problem(s)")
        self.issues = issues


@dataclass(frozen=True)
class SaveResult:
    sha: str


def save(
    path: Path,
    text: str,
    *,
    base_sha: str,
    schema: dict[str, Any] | None,
    plain: bool = False,
    secrets: Sequence[str] = (),
) -> SaveResult:
    """Validate then atomically replace ``path``; drop its draft on success.

    ``base_sha`` is the file's ``file_sha`` when the editor opened it (``""`` for a new file).
    A symlinked file is written through to its target, so the link survives. Routes pass
    the real path from ``access.resolve_writable``, never the raw request path. ``plain`` text is
    not parsed (see ``validate``).
    """
    issues = validate(
        text, schema, json_file=path.suffix.lower() == ".json", plain=plain, secrets=secrets
    )
    if issues:
        raise InvalidError(issues)
    # the sha check is last before the write, so the check-to-replace window stays tiny
    target = Path(os.path.realpath(path))
    if file_sha(target) != base_sha:
        try:
            disk = target.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            disk = ""
        raise ConflictError(disk)
    try:
        mode = target.stat().st_mode & 0o7777
    except FileNotFoundError:
        mode = _NEW_FILE_MODE
    _atomic_write(target, text, mode)
    discard_draft(path)
    return SaveResult(file_sha(path))
