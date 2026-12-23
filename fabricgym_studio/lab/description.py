"""Read core's installation description (``fabricgym-schema.json``, format 2).

The description is the only place the studio learns core's lab layout from: kinds, path
patterns, producers and the installation's config files. Nothing here spells a path.
"""

from __future__ import annotations

import importlib.metadata
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

DESCRIPTION_FILE = "fabricgym-schema.json"
SUPPORTED_FORMAT = 2

ArgvItem = str | tuple[str, ...]


class DescriptionError(Exception):
    """The installation description is missing, of another format, or malformed."""


@dataclass(frozen=True)
class Pattern:
    path: str
    defaults: Mapping[str, str]
    _regex: re.Pattern[str] = field(repr=False, compare=False)

    def match(self, rel: str) -> dict[str, str] | None:
        """Return the parts of ``rel`` (defaults filled in), or None when it does not match."""
        m = self._regex.fullmatch(rel)
        if m is None:
            return None
        return {**self.defaults, **m.groupdict()}

    def format(self, **parts: str) -> str:
        return self.path.format(**parts)


def _compile_pattern(path: str, defaults: Mapping[str, str], part_pattern: str) -> Pattern:
    out: list[str] = []
    for i, chunk in enumerate(re.split(r"\{(\w+)\}", path)):
        out.append(f"(?P<{chunk}>{part_pattern})" if i % 2 else re.escape(chunk))
    return Pattern(path, dict(defaults), re.compile("".join(out)))


@dataclass(frozen=True)
class Placeholder:
    name: str
    source: Literal["field", "user"]
    kind: str | None
    field: str | None
    label: str | None
    pattern: str | None
    optional: bool


@dataclass(frozen=True)
class Acceptance:
    exit_code: int
    add_argv: tuple[str, ...]


@dataclass(frozen=True)
class Command:
    argv: tuple[ArgvItem, ...]
    effect: Literal["local", "reads-lab", "changes-lab", "tears-down"]
    placeholders: Mapping[str, Placeholder]
    needs_acceptance: Acceptance | None
    plan: tuple[str, ...] | None


@dataclass(frozen=True)
class Input:
    kind: str
    by: Literal["parts", "hash"]
    field: str | None
    optional: bool


@dataclass(frozen=True)
class Reference:
    """A field of a file naming another kind's file (or, with ``entry_of``, an entry in a
    field of that file). ``path`` is slash-separated; ``*`` stands for any key or index."""

    kind: str
    path: str
    entry_of: str | None


@dataclass(frozen=True)
class Choice:
    """A field of a file whose value is picked from ``source``'s list. A source this studio
    does not know is kept; its picker is simply not drawn."""

    path: str
    source: str


@dataclass(frozen=True)
class Staleness:
    argv: tuple[str, ...] | None
    batch: bool
    by: str | None
    field: str | None


def kind_words(kind: str) -> list[str]:
    """A kind's name as its words, as written: fabric-spec is ["fabric", "spec"]. Prose
    joins them as they are; ui.kind_title cases them for a page."""
    return kind.replace("-", " ").replace("_", " ").split()


@dataclass(frozen=True)
class Kind:
    kind: str
    origin: str
    #: Shared setup (credentials, profiles, platforms, config templates): a file a lab may
    #: keep in the workspace for every lab to use. A pipeline's own files belong in a lab.
    shared: bool
    schema: str | None
    patterns: tuple[Pattern, ...]
    inputs: tuple[Input, ...]
    references: tuple[Reference, ...]
    choices: tuple[Choice, ...]
    producer: Command | None
    preview: Command | None
    scaffold: Command | None
    teardown: Command | None
    forget: Command | None
    """The deployed kind's forget: marks a deployed file destroyed and touches nothing else,
    for a deploy its teardown cannot remove. Its plan is what is then left as it is."""
    staleness: Staleness | None
    secrets: tuple[str, ...]


@dataclass(frozen=True)
class LabList:
    key: str
    relative_to: str
    expand_user: bool
    requires_subdir: str | None
    refuses: tuple[str, ...]


@dataclass(frozen=True)
class InstallationFile:
    id: str
    path: str
    schema: str | None
    lab_list: LabList | None


@dataclass(frozen=True)
class Description:
    root: Path
    format: int
    fabricgym_version: str
    part_pattern: str
    lab_dir_subdir: str
    lab_dir_create: tuple[str, ...]
    installation_files: tuple[InstallationFile, ...]
    kinds: tuple[Kind, ...]
    shipped: frozenset[str]
    lab_commands: Mapping[str, Command] = field(default_factory=dict)
    plugin_namespace_changed_exit: int | None = None
    """The exit code a ``fabricgym`` command ends with when a plugin package's namespace
    changed (``exit_codes.plugin_namespace_changed``); None in a description that
    publishes no exit codes."""
    _schemas: dict[str, dict[str, Any]] = field(
        default_factory=dict, repr=False, compare=False, hash=False
    )

    def classify(self, rel: str) -> tuple[Kind, dict[str, str]] | None:
        """First kind whose pattern matches ``rel``; paths with a dot-led segment never match."""
        if any(seg.startswith(".") for seg in rel.split("/")):
            return None
        for kind in self.kinds:
            for pattern in kind.patterns:
                parts = pattern.match(rel)
                if parts is not None:
                    return kind, parts
        return None

    def kind(self, name: str) -> Kind:
        for k in self.kinds:
            if k.kind == name:
                return k
        raise KeyError(name)

    def schema(self, path_in_description: str) -> dict[str, Any]:
        """Load a JSON schema named by the description, relative to its root (cached)."""
        if path_in_description not in self._schemas:
            text = (self.root / path_in_description).read_text()
            self._schemas[path_in_description] = json.loads(text)
        return self._schemas[path_in_description]

    def labs_file(self) -> InstallationFile:
        for f in self.installation_files:
            if f.id == "labs":
                return f
        raise KeyError("labs")


def _argv(items: list[Any]) -> tuple[ArgvItem, ...]:
    return tuple(tuple(i) if isinstance(i, list) else i for i in items)


EFFECTS = ("local", "reads-lab", "changes-lab", "tears-down")
SOURCES = ("field", "user")
INPUT_BYS = ("parts", "hash")
ORIGINS = ("authored", "generated")


def _choice(value: Any, allowed: tuple[str, ...], what: str, kind: str) -> Any:
    if value not in allowed:
        raise DescriptionError(
            f"kind {kind!r}: unknown {what} {value!r}; expected one of {', '.join(allowed)}"
        )
    return value


def _flag(value: Any, what: str, kind: str) -> bool:
    if not isinstance(value, bool):
        raise DescriptionError(f"kind {kind!r}: {what} must be true or false, not {value!r}")
    return value


def _placeholder(name: str, raw: Mapping[str, Any], kind: str) -> Placeholder:
    return Placeholder(
        name=name,
        source=_choice(raw["from"], SOURCES, "placeholder source", kind),
        kind=raw.get("kind"),
        field=raw.get("field"),
        label=raw.get("label"),
        pattern=raw.get("pattern"),
        optional=bool(raw.get("optional", False)),
    )


def _command(raw: Mapping[str, Any] | None, kind: str) -> Command | None:
    if raw is None:
        return None
    acceptance = raw.get("needs_acceptance")
    plan = raw.get("plan")
    if acceptance:
        code = acceptance["exit_code"]
        if isinstance(code, bool) or not isinstance(code, int) or code <= 0:
            raise DescriptionError(
                f"kind {kind!r}: needs_acceptance exit_code must be a positive integer, got {code!r}"
            )
    return Command(
        argv=_argv(raw["argv"]),
        effect=_choice(raw["effect"], EFFECTS, "effect", kind),
        placeholders={n: _placeholder(n, p, kind) for n, p in raw.get("placeholders", {}).items()},
        needs_acceptance=(
            Acceptance(acceptance["exit_code"], tuple(acceptance["add_argv"]))
            if acceptance
            else None
        ),
        plan=tuple(plan) if plan else None,
    )


def _staleness(raw: Mapping[str, Any] | None) -> Staleness | None:
    if raw is None:
        return None
    argv = raw.get("argv")
    return Staleness(
        argv=tuple(argv) if argv else None,
        batch=bool(raw.get("batch", False)),
        by=raw.get("by"),
        field=raw.get("field"),
    )


def _kind(raw: Mapping[str, Any], part_pattern: str) -> Kind:
    return Kind(
        kind=raw["kind"],
        origin=_choice(raw["origin"], ORIGINS, "origin", raw["kind"]),
        shared=_flag(raw["shared"], "shared", raw["kind"]),
        schema=raw.get("schema"),
        patterns=tuple(
            _compile_pattern(p["path"], p.get("defaults", {}), part_pattern)
            for p in raw["patterns"]
        ),
        inputs=tuple(
            Input(
                i["kind"],
                _choice(i["by"], INPUT_BYS, "input source", raw["kind"]),
                i.get("field"),
                bool(i.get("optional", False)),
            )
            for i in raw.get("inputs", [])
        ),
        references=tuple(
            Reference(r["kind"], r["path"], r.get("entry_of")) for r in raw.get("references", [])
        ),
        choices=tuple(Choice(c["path"], c["source"]) for c in raw.get("choices", [])),
        producer=_command(raw.get("producer"), raw["kind"]),
        preview=_command(raw.get("preview"), raw["kind"]),
        scaffold=_command(raw.get("scaffold"), raw["kind"]),
        teardown=_command(raw.get("teardown"), raw["kind"]),
        forget=_command(raw.get("forget"), raw["kind"]),
        staleness=_staleness(raw.get("staleness")),
        secrets=tuple(raw.get("secrets", [])),
    )


def _installation_file(raw: Mapping[str, Any]) -> InstallationFile:
    lab_list = raw.get("lab_list")
    return InstallationFile(
        id=raw["id"],
        path=raw["path"],
        schema=raw.get("schema"),
        lab_list=(
            LabList(
                key=lab_list["key"],
                relative_to=lab_list["relative_to"],
                expand_user=bool(lab_list.get("expand_user", False)),
                requires_subdir=lab_list.get("requires_subdir"),
                refuses=tuple(lab_list.get("refuses", [])),
            )
            if lab_list
            else None
        ),
    )


def _exit_codes(raw: Mapping[str, Any]) -> int | None:
    """The published exit code for a plugin namespace change, or None when ``exit_codes``
    (or the entry) is absent, as in a description written by an older core."""
    codes = raw.get("exit_codes")
    if codes is None:
        return None
    if not isinstance(codes, dict):
        raise DescriptionError("exit_codes must be an object")
    code = codes.get("plugin_namespace_changed")
    if code is None:
        return None
    if isinstance(code, bool) or not isinstance(code, int) or code <= 0:
        raise DescriptionError(
            f"exit_codes.plugin_namespace_changed must be a positive integer, got {code!r}"
        )
    return code


def load_description(workspace: Path) -> Description:
    """Read ``workspace``'s description, raising ``DescriptionError`` when it cannot be used."""
    path = workspace / DESCRIPTION_FILE
    try:
        text = path.read_text()
    except FileNotFoundError:
        raise DescriptionError(
            f"{path} does not exist; run `fabricgym setup` to create this installation's description"
        ) from None
    except OSError as exc:
        raise DescriptionError(f"cannot read {path}: {exc}") from exc
    try:
        raw = json.loads(text)
        if not isinstance(raw, dict):
            raise TypeError("top level is not an object")
        fmt = raw["format"]
        if isinstance(fmt, bool) or fmt != SUPPORTED_FORMAT:
            raise DescriptionError(
                f"this studio reads format {SUPPORTED_FORMAT}; "
                f"this installation's description is format {fmt}; "
                "run `fabricgym setup` to refresh it"
            )
        part_pattern = raw["part_pattern"]
        return Description(
            root=workspace,
            format=fmt,
            fabricgym_version=raw["fabricgym_version"],
            part_pattern=part_pattern,
            lab_dir_subdir=raw["lab_dir"]["fabric_subdir"],
            lab_dir_create=tuple(raw["lab_dir"]["create"]),
            installation_files=tuple(_installation_file(f) for f in raw["installation_files"]),
            kinds=tuple(_kind(k, part_pattern) for k in raw["kinds"]),
            shipped=frozenset(raw["shipped"]),
            lab_commands={
                name: cmd
                for name, c in raw["lab_commands"].items()
                if (cmd := _command(c, name)) is not None
            },
            plugin_namespace_changed_exit=_exit_codes(raw),
        )
    except DescriptionError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, re.error) as exc:
        raise DescriptionError(f"{path} is malformed: {exc!r}") from exc


def version_warning(desc: Description) -> str | None:
    """A message when the description was written by another FabricGym than is installed."""
    installed = importlib.metadata.version("fabricgym")
    if desc.fabricgym_version == installed:
        return None
    return (
        f"the installation description was written by FabricGym {desc.fabricgym_version} "
        f"but FabricGym {installed} is installed; run `fabricgym setup` to refresh it"
    )
