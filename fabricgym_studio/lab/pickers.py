"""The editor's pickers: a kind's
``choices`` paths from the description, with the values core's ``lab choices`` returned for
each path's source, as the lab file page's editor draws them.

A source core did not answer (one this studio, or this core, does not know) draws no picker:
its path is left out. ``files:<kind>`` sources end their menu with Create new when the kind
has a scaffold Studio can run. ``entries:<kind>`` sources (the logins of a credential store)
offer the entries of the store the file itself names, in the field the kind's reference with
``entry_of`` points at. A choice path at or under one of the kind's secret fields draws no
picker.

A file that is no lab's (an experiment's record) draws pickers from its JSON Schema instead:
``schema_choices`` gives one for each field the schema lists an ``enum`` of strings for.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

import yaml

from fabricgym_studio.lab.description import Kind

FILES = "files:"
ENTRIES = "entries:"
ENUM = "enum:"


def _rows(raw: Any) -> list[dict[str, str]]:
    """Core's rows, as the menu draws them: value, description, origin (all strings)."""
    if not isinstance(raw, list):
        return []
    return [
        {
            "value": r["value"],
            "description": str(r.get("description") or ""),
            "origin": str(r.get("origin") or ""),
        }
        for r in raw
        if isinstance(r, dict) and isinstance(r.get("value"), str)
    ]


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _field(text: str, path: str) -> str | None:
    """The string at slash path ``path`` of the YAML ``text``, or None (no such field, not a
    string, or text that does not parse)."""
    try:
        node: Any = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    for seg in (s for s in path.split("/") if s):
        if not isinstance(node, dict):
            return None
        node = node.get(seg)
    return node if isinstance(node, str) else None


def _segs(path: str) -> list[str]:
    return [s for s in path.split("/") if s]


def at_or_under_secret(path: str, secrets: Iterable[str]) -> bool:
    """Whether choice ``path`` names a secret field, or a field under one, for any key a ``*``
    on either side may stand for: such a field gets no picker (a chip would draw its value,
    and a menu would offer values for a secret)."""
    mine = _segs(path)
    for secret in secrets:
        theirs = _segs(secret)
        if len(mine) >= len(theirs) and all(
            a == b or "*" in (a, b) for a, b in zip(mine, theirs, strict=False)
        ):
            return True
    return False


def store_field(kind: Kind, entries_kind: str) -> str | None:
    """The field of ``kind``'s files that names the ``entries_kind`` file its entries come
    from (a site's ``credentials``), from the kind's references; None when none says."""
    return next(
        (r.entry_of for r in kind.references if r.kind == entries_kind and r.entry_of), None
    )


def picker_choices(
    kind: Kind,
    raw: Mapping[str, Any],
    text: str,
    *,
    create_kinds: Iterable[str],
    read_only: bool,
) -> dict[str, Any]:
    """What the editor's ``LabEditor.create(..., {choices})`` takes, for a file of ``kind``
    holding ``text``, from core's ``lab choices`` output ``raw``. ``create_kinds`` are the
    kinds Create new may scaffold here (none on a read-only page)."""
    sources = _dict(raw.get("sources"))
    entries_raw = _dict(raw.get("entries"))
    paths: list[dict[str, str]] = []
    values: dict[str, list[dict[str, str]]] = {}
    entries: dict[str, list[dict[str, str]]] = {}
    for choice in kind.choices:
        src = choice.source
        if at_or_under_secret(choice.path, kind.secrets):
            continue
        if src.startswith(ENTRIES):
            ekind = src.removeprefix(ENTRIES)
            stores = entries_raw.get(ekind)
            if not isinstance(stores, dict):
                continue  # core answers no entries of this kind: no picker
            if ekind not in entries:
                where = store_field(kind, ekind)
                store = _field(text, where) if where else None
                entries[ekind] = _rows(stores.get(store)) if store else []
        elif src in sources:
            values.setdefault(src, _rows(sources[src]))
        else:
            continue
        paths.append({"path": choice.path, "source": src})
    allowed = set() if read_only else set(create_kinds)
    create = sorted(s for s in values if s.startswith(FILES) and s.removeprefix(FILES) in allowed)
    return {
        "paths": paths,
        "values": values,
        "entries": entries,
        "create": create,
        "readOnly": read_only,
    }


def _enum(prop: Any) -> list[str] | None:
    """The strings a field's schema allows, from its own ``enum`` or the one branch of an
    ``anyOf`` that has one (a field that may also be left unset), or None."""
    if not isinstance(prop, dict):
        return None
    for branch in prop.get("anyOf", [prop]):
        found = branch.get("enum") if isinstance(branch, dict) else None
        if isinstance(found, list) and found and all(isinstance(v, str) for v in found):
            return list(found)
    return None


def schema_choices(schema: Mapping[str, Any] | None, *, read_only: bool) -> dict[str, Any] | None:
    """The editor's pickers for a file checked by ``schema``: one for each field, at any depth
    of nested ``properties``, whose schema lists an ``enum`` of strings, in the shape
    ``picker_choices`` returns (no entries, no Create new). None when no field has one."""
    paths: list[dict[str, str]] = []
    values: dict[str, list[dict[str, str]]] = {}

    def walk(node: Mapping[str, Any], prefix: str) -> None:
        for name, prop in _dict(node.get("properties")).items():
            path = f"{prefix}/{name}" if prefix else name
            enum = _enum(prop)
            if enum is not None:
                source = ENUM + path
                paths.append({"path": path, "source": source})
                values[source] = [{"value": v, "description": "", "origin": ""} for v in enum]
            elif isinstance(prop, dict):
                walk(prop, path)

    walk(schema or {}, "")
    if not paths:
        return None
    return {"paths": paths, "values": values, "entries": {}, "create": [], "readOnly": read_only}
