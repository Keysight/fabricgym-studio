"""Run-agnostic file viewing: what kind a file is, how big, and how to show its text.

Nothing here knows about runs, the catalog or the workspace, so the same code
can serve any folder. File contents are data: every token is escaped here
before it becomes ``Markup``.
"""

from __future__ import annotations

import codecs
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
import yaml
from markupsafe import Markup, escape
from pygments.lexers import TextLexer, get_lexer_by_name, get_lexer_for_filename
from pygments.token import STANDARD_TYPES, Token, _TokenType
from pygments.util import ClassNotFound

Kind = Literal["json", "jsonl", "yaml", "table", "log", "text", "html", "binary"]

KIND_LABELS: dict[Kind, str] = {
    "json": "JSON tree",
    "jsonl": "JSON lines",
    "yaml": "YAML tree",
    "table": "Table",
    "log": "Log",
    "text": "Text",
    "html": "HTML",
    "binary": "Download only",
}

PREVIEW_ROWS = 100
VIEW_PARSE_MAX = 8 * 1024 * 1024
VIEW_TEXT_MAX = 1024 * 1024
# Tree nodes built before giving up: guards YAML alias expansion and very wide files.
VIEW_NODE_MAX = 50_000
_TREE_DEPTH_MAX = 200
_LINK_MAX = 4096
# libyaml when built with it: same safe construction rules, several times faster
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_TREE_NOT_UTF8 = "Not valid UTF-8"

_SUFFIX_KINDS: dict[str, Kind] = {
    ".json": "json",
    ".jsonl": "jsonl",
    ".ndjson": "jsonl",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".csv": "table",
    ".tsv": "table",
    ".parquet": "table",
    ".log": "log",
    ".out": "log",
    ".err": "log",
    ".html": "html",
    ".htm": "html",
    **dict.fromkeys(
        (".txt", ".md", ".ini", ".toml", ".cfg", ".sh", ".py", ".xml"),
        "text",
    ),
}

_SNIFF_BYTES = 8 * 1024
_LEVEL = re.compile(r"\b(ERROR|WARN(?:ING)?|INFO|DEBUG)\b")
_LEVEL_CLASS = {"ERROR": "lvl-error", "WARN": "lvl-warn", "WARNING": "lvl-warn",
                "INFO": "lvl-info", "DEBUG": "lvl-debug"}  # fmt: skip


def kind_of(path: Path) -> Kind:
    """How ``path`` opens, by lower-cased suffix. A file with no suffix is text
    when its first 8 KiB has no NUL and decodes as UTF-8, otherwise binary."""
    suffix = path.suffix.lower()
    if suffix:
        return _SUFFIX_KINDS.get(suffix, "binary")
    try:
        with path.open("rb") as fh:
            head = fh.read(_SNIFF_BYTES)
    except OSError:
        return "binary"
    if b"\x00" in head:
        return "binary"
    try:
        # final=False: a multibyte character cut at the boundary is not an error
        codecs.getincrementaldecoder("utf-8")().decode(head, final=False)
    except UnicodeDecodeError:
        return "binary"
    return "text"


def human_size(n: int) -> str:
    """``512 B``, ``1.5 KB``, ``18 KB``: base 1024, one decimal below 10."""
    if n < 1024:
        return f"{n} B"
    value = float(n)
    for unit in ("KB", "MB", "GB"):
        value /= 1024
        if value < 1024 or unit == "GB":
            break
    return f"{value:.1f} {unit}" if value < 10 else f"{value:.0f} {unit}"


def safe_path(root: Path, rel: str, *, resolved_root: Path | None = None) -> Path | None:
    """``root / rel`` resolved, or None when it is not a file under ``root``
    (symlinks included). A caller probing many paths passes ``root.resolve()``
    as ``resolved_root`` to resolve it once."""
    try:
        if resolved_root is None:
            resolved_root = root.resolve()
        target = (resolved_root / rel).resolve()
        ok = target.is_relative_to(resolved_root) and target.is_file()
    except (ValueError, OSError):  # a NUL byte, an over-long name, a loop
        return None
    return target if ok else None


def lexer_for(path: Path, kind: Kind) -> str | None:
    """The Pygments lexer alias for ``path``, or None for plain text."""
    if kind in ("json", "jsonl"):
        return "json"
    if kind == "yaml":
        return "yaml"
    if kind != "text":
        return None
    try:
        alias: str = get_lexer_for_filename(path.name).aliases[0]
        return alias
    except ClassNotFound:
        return None


def _token_class(ttype: _TokenType) -> str:
    """The short class of the nearest ancestor (or self) in ``STANDARD_TYPES``."""
    while ttype is not None:
        cls: str | None = STANDARD_TYPES.get(ttype)
        if cls:
            return cls
        ttype = ttype.parent
    return ""


def highlight_lines(text: str, lexer_name: str | None) -> tuple[Markup, ...]:
    """``text`` as one ``Markup`` per line, tokens wrapped in ``tok-*`` spans.

    A token that spans lines is closed and reopened at each break, so every
    line is balanced on its own."""
    lexer = (
        get_lexer_by_name(lexer_name, stripnl=False, ensurenl=False)
        if lexer_name
        else TextLexer(stripnl=False, ensurenl=False)
    )
    lines: list[list[str]] = []
    current: list[str] = []
    for ttype, value in lexer.get_tokens(text):
        cls = _token_class(ttype)
        for i, piece in enumerate(value.split("\n")):
            if i:
                lines.append(current)
                current = []
            if piece:
                esc = str(escape(piece))
                # whitespace needs no span (they would inflate a text body ~12x)
                bare = not cls or ttype in Token.Text.Whitespace
                current.append(esc if bare else f'<span class="tok-{cls}">{esc}</span>')
    lines.append(current)
    if not lines[-1]:  # the file's final newline
        lines.pop()
    return tuple(Markup("".join(parts)) for parts in lines)


@dataclass(frozen=True)
class TextBody:
    """The lines to show and how much of the file they cover."""

    lines: tuple[Markup, ...]
    shown_bytes: int
    total_bytes: int
    truncated: bool


def _mark_level(line: str) -> Markup:
    m = _LEVEL.search(line)
    if m is None:
        return Markup(escape(line))
    cls = _LEVEL_CLASS[m.group(1)]
    return Markup(
        f'{escape(line[: m.start()])}<span class="{cls}">{m.group(1)}</span>{escape(line[m.end() :])}'
    )


def text_body(target: Path, *, lexer_name: str | None, log: bool) -> tuple[TextBody, list[str]]:
    """Read at most ``VIEW_TEXT_MAX`` bytes of ``target`` as text lines.

    Returns the body and notices for the page. Bytes that are not UTF-8 become
    replacement characters, with a notice."""
    total = target.stat().st_size
    with target.open("rb") as fh:
        data = fh.read(VIEW_TEXT_MAX)
    truncated = total > len(data)
    notices: list[str] = []
    # final=False when cut: a character split at the limit is not bad data
    decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
    try:
        text = decoder.decode(data, final=not truncated)
    except UnicodeDecodeError:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        text = decoder.decode(data, final=not truncated)
        notices.append("This file is not valid UTF-8; undecodable bytes are shown as �.")
    if log:
        # Pygments normalises line endings itself; the log path must too
        raw = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if raw and raw[-1] == "":
            raw.pop()
        lines = tuple(_mark_level(line) for line in raw)
    else:
        lines = highlight_lines(text, lexer_name)
    return TextBody(lines, len(data), total, truncated), notices


@dataclass(frozen=True)
class FileLinks:
    """Where the caller's routes for a file live, as functions of its relative path."""

    view: Callable[[str], str]
    raw: Callable[[str], str]
    download: Callable[[str], str]
    root_label: str
    root_href: str


@dataclass(frozen=True)
class Node:
    """One value in a tree. ``text`` is the display form of a scalar."""

    kind: Literal["object", "array", "string", "number", "bool", "null"]
    key: str | None
    text: str
    children: tuple[Node, ...]
    open: bool
    href: str | None = None
    title: str | None = None


class TooLarge(Exception):
    """The value has more than ``VIEW_NODE_MAX`` nodes or nests deeper than 200."""


def resolve_link(
    root: Path, current: str, value: str, *, resolved_root: Path | None = None
) -> str | None:
    """The path, relative to ``root``, of the file that ``value`` names, or None.

    Tried in order: relative to ``root``; relative to the directory of
    ``current``; for an absolute value, the part after its last segment equal
    to the root's own name. Every candidate must pass ``safe_path``.
    ``resolved_root`` is ``root.resolve()`` when the caller already has it."""
    if not value or len(value) > _LINK_MAX or "\x00" in value or "\n" in value:
        return None
    if resolved_root is None:
        resolved_root = root.resolve()
    candidates = [value]
    beside = (PurePosixPath(current).parent / value).as_posix()
    if beside != value:  # a file at the root's top level: both rules are the same probe
        candidates.append(beside)
    if value.startswith("/"):
        parts = PurePosixPath(value).parts
        name = resolved_root.name
        for i in range(len(parts) - 1, 0, -1):
            if parts[i] == name:
                rest = parts[i + 1 :]
                if rest:
                    candidates.append(PurePosixPath(*rest).as_posix())
                break
    for rel in candidates:
        if rel.startswith("/"):
            continue  # an absolute value is only ever tried through rule 3
        target = safe_path(root, rel, resolved_root=resolved_root)
        if target is not None:
            return target.relative_to(resolved_root).as_posix()
    return None


@dataclass
class _Ctx:
    """State shared across one file's trees: the node count and a link cache
    (a repeated string, as an alias expands to, costs one filesystem probe)."""

    root: Path
    current: str
    links: FileLinks
    count: int = 0
    resolved: dict[str, str | None] = field(default_factory=dict)
    resolved_root: Path = field(init=False)

    def __post_init__(self) -> None:
        self.resolved_root = self.root.resolve()  # once per parse, not once per string

    def link(self, text: str) -> str | None:
        if text not in self.resolved:
            self.resolved[text] = resolve_link(
                self.root, self.current, text, resolved_root=self.resolved_root
            )
        return self.resolved[text]


def _build(value: object, key: str | None, depth: int, ctx: _Ctx) -> Node:
    ctx.count += 1
    if ctx.count > VIEW_NODE_MAX or depth > _TREE_DEPTH_MAX:
        raise TooLarge
    if isinstance(value, dict | list):
        items = value.items() if isinstance(value, dict) else enumerate(value)
        is_dict = isinstance(value, dict)
        children = tuple(_build(v, str(k) if is_dict else None, depth + 1, ctx) for k, v in items)
        return Node(
            "object" if is_dict else "array",
            key,
            "",
            children,
            depth <= 1 or len(children) <= 8,
        )
    if value is None:
        return Node("null", key, "null", (), False)
    if isinstance(value, bool):
        return Node("bool", key, "true" if value else "false", (), False)
    if isinstance(value, int | float):
        return Node("number", key, json.dumps(value), (), False)
    text = value if isinstance(value, str) else str(value)  # YAML dates and the like
    rel = ctx.link(text)
    return Node(
        "string",
        key,
        json.dumps(text, ensure_ascii=False),
        (),
        False,
        href=ctx.links.view(rel) if rel is not None else None,
        title=rel,
    )


def build_tree(value: object, *, root: Path, current: str, links: FileLinks) -> Node:
    """``value`` as a tree. Containers start open at depth 0 and 1, deeper only
    when they hold at most 8 items. String values naming a file under ``root``
    carry a link. Raises ``TooLarge`` past ``VIEW_NODE_MAX`` nodes."""
    return _build(value, None, 0, _Ctx(root, current, links))


def parse_trees(
    target: Path, rel: str, kind: Kind, links: FileLinks, root: Path
) -> tuple[tuple[tuple[str | None, Node], ...], list[str]]:
    """Labelled trees for a JSON, JSONL or YAML file, and notices.

    On any failure the trees are empty and one notice says why, so the caller
    can fall back to the text body."""
    size = target.stat().st_size
    if size > VIEW_PARSE_MAX:
        return (), [
            f"Too large to show as a tree ({human_size(size)}; "
            f"the limit is {human_size(VIEW_PARSE_MAX)})"
        ]
    try:
        text = target.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return (), [_TREE_NOT_UTF8]
    ctx = _Ctx(root, rel, links)  # shared, so the cap covers the whole file

    def tree(value: object) -> Node:
        return _build(value, None, 0, ctx)

    trees: list[tuple[str | None, Node]] = []
    try:
        if kind == "json":
            try:
                trees.append((None, tree(json.loads(text))))
            except json.JSONDecodeError as e:
                return (), [f"Not valid JSON: {e.msg} (line {e.lineno})"]
            except ValueError:  # an integer literal over the 4300-digit limit
                return (), ["Not valid JSON: integer too large"]
        elif kind == "jsonl":
            for n, line in enumerate(text.split("\n"), start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as e:
                    return (), [f"Line {n} is not valid JSON: {e.msg}"]
                except ValueError:
                    return (), [f"Line {n} is not valid JSON: integer too large"]
                trees.append((f"line {n}", tree(value)))
        elif kind == "yaml":
            try:
                docs = list(yaml.load_all(text, Loader=_YAML_LOADER)) or [None]
            except (yaml.YAMLError, ValueError) as e:
                return (), [f"Not valid YAML: {str(e).splitlines()[0] if str(e) else e!r}"]
            for i, doc in enumerate(docs, start=1):
                trees.append((f"document {i}" if len(docs) > 1 else None, tree(doc)))
        else:
            raise ValueError(f"no tree for kind {kind!r}")
    except (TooLarge, RecursionError):
        return (), ["Too many items to show as a tree"]
    return tuple(trees), []


@dataclass(frozen=True)
class TableBody:
    """The first rows of a table file. ``total_rows`` is None when the format
    does not say (CSV, TSV)."""

    columns: tuple[tuple[str, str], ...]  # (name, arrow type)
    rows: tuple[tuple[str, ...], ...]
    total_rows: int | None


def table_body(target: Path) -> TableBody:
    """The first ``PREVIEW_ROWS`` rows of a Parquet, CSV or TSV file, read a
    batch at a time. Raises ``pa.ArrowException`` on a malformed file."""
    rows = PREVIEW_ROWS
    total: int | None = None
    if target.suffix.lower() == ".parquet":
        with pq.ParquetFile(target) as parquet:
            total = parquet.metadata.num_rows
            batch = next(parquet.iter_batches(batch_size=rows), None)
            table = (
                parquet.schema_arrow.empty_table()
                if batch is None
                else pa.Table.from_batches([batch])
            )
    else:
        options = pacsv.ParseOptions(delimiter="\t") if target.suffix.lower() == ".tsv" else None
        batches: list[pa.RecordBatch] = []
        seen = 0
        with pacsv.open_csv(target, parse_options=options) as reader:
            for batch in reader:
                batches.append(batch)
                seen += batch.num_rows
                if seen >= rows:
                    break
            schema = reader.schema
        table = pa.Table.from_batches(batches, schema=schema).slice(0, rows)
    return TableBody(
        tuple((f.name, str(f.type)) for f in table.schema),
        # positional, not table.to_pylist(): dicts collapse duplicate column names
        tuple(
            tuple("" if v is None else str(v) for v in row)
            for row in zip(*(c.to_pylist() for c in table.columns), strict=True)
        ),
        total,
    )


@dataclass(frozen=True)
class FileView:
    """Everything the file body template needs about one file."""

    path: str
    kind: Kind
    size: int
    view: Literal["tree", "text"]
    can_switch: bool
    links: FileLinks
    crumbs: tuple[tuple[str, str | None], ...]
    trees: tuple[tuple[str | None, Node], ...] = ()
    text: TextBody | None = None
    table: TableBody | None = None
    notices: tuple[str, ...] = ()


def _pretty_json_body(target: Path) -> TextBody | None:
    """The JSON file re-indented and highlighted, or None when it is too big,
    does not parse, or the indented form would be cut at ``VIEW_TEXT_MAX``."""
    if target.stat().st_size > VIEW_PARSE_MAX:
        return None
    try:
        value = json.loads(target.read_bytes().decode("utf-8"))
        pretty = json.dumps(value, indent=2, ensure_ascii=False)
    except (ValueError, RecursionError):
        return None
    encoded = len(pretty.encode("utf-8"))
    if encoded > VIEW_TEXT_MAX:
        return None
    return TextBody(highlight_lines(pretty, "json"), encoded, encoded, False)


def view_file(root: Path, rel: str, links: FileLinks, view: str = "tree") -> FileView:
    """The page model for the file at ``rel`` under ``root``.

    Raises ``FileNotFoundError`` when ``rel`` is not a file under ``root`` or
    the file vanishes or cannot be opened while it is read."""
    target = safe_path(root, rel)
    if target is None:
        raise FileNotFoundError(rel)
    clean = target.relative_to(root.resolve()).as_posix()
    try:
        return _view_file(target, clean, root, links, view)
    except OSError as exc:
        raise FileNotFoundError(clean) from exc


def _view_file(target: Path, rel: str, root: Path, links: FileLinks, view: str) -> FileView:
    kind = kind_of(target)
    can_switch = kind in ("json", "jsonl", "yaml")
    want_text = view == "text"
    parts = PurePosixPath(rel).parts
    fields: dict = {
        "path": rel,
        "kind": kind,
        "size": target.stat().st_size,
        "view": "text" if want_text else "tree",
        "can_switch": can_switch,
        "links": links,
        "crumbs": (
            (links.root_label, links.root_href),
            *((d, None) for d in parts[:-1]),
            (parts[-1], None),
        ),
    }
    notices: list[str] = []
    if kind in ("html", "binary"):
        return FileView(**fields)
    if kind == "table":
        try:
            return FileView(**fields, table=table_body(target))
        except pa.ArrowException as exc:
            return FileView(**fields, notices=(f"Cannot read this table: {exc}",))
    if can_switch and not want_text:
        trees, notices = parse_trees(target, rel, kind, links, root)
        if trees:
            return FileView(**fields, trees=trees)
    if kind == "json" and want_text:
        pretty = _pretty_json_body(target)
        if pretty is not None:
            return FileView(**fields, text=pretty)
    body, body_notices = text_body(target, lexer_name=lexer_for(target, kind), log=kind == "log")
    if body_notices:  # the text body says it better than the tree's own notice
        notices = [n for n in notices if n != _TREE_NOT_UTF8]
    return FileView(**fields, text=body, notices=(*notices, *body_notices))
