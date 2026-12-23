"""Read rendered HTML the way assistive technology does: by role, accessible name and
visible text, so page tests do not depend on class names or exact markup.

``parse(html)`` builds a tree with the standard library's ``HTMLParser``. It tolerates
void elements (``<br>``, ``<input>``), self-closed SVG (``<use/>``) and stray end tags.
"""

from __future__ import annotations

from collections.abc import Iterator
from html.parser import HTMLParser

VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_HEADINGS = frozenset(f"h{n}" for n in range(1, 7))
_SIMPLE_ROLES = {
    "button": "button",
    "nav": "navigation",
    "dialog": "dialog",
    "progress": "progressbar",
    "table": "table",
    "img": "img",
    "ol": "list",
    "ul": "list",
    "li": "listitem",
    "article": "article",
}


class Node:
    """One element (or the document, ``tag == "#document"``)."""

    def __init__(self, tag: str, attrs: dict[str, str], parent: Node | None) -> None:
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list[Node | str] = []

    def __repr__(self) -> str:
        return f"<{self.tag} {self.attrs!r}>"

    # Tree ----------------------------------------------------------------

    def iter(self) -> Iterator[Node]:
        """Every element below this one, in document order (not this one)."""
        for child in self.children:
            if isinstance(child, Node):
                yield child
                yield from child.iter()

    def _shown(self) -> Iterator[Node]:
        """Every element below this one that is not inside a hidden one (as the
        accessibility tree has them), in document order (not this one)."""
        for child in self.children:
            if isinstance(child, Node) and not child.hidden:
                yield child
                yield from child._shown()

    @property
    def root(self) -> Node:
        node = self
        while node.parent is not None:
            node = node.parent
        return node

    def by_id(self, id_: str) -> Node | None:
        return next((n for n in self.root.iter() if n.attrs.get("id") == id_), None)

    # Reading -------------------------------------------------------------

    @property
    def hidden(self) -> bool:
        """Not shown to anyone: ``hidden`` or ``aria-hidden="true"`` on this element."""
        return "hidden" in self.attrs or self.attrs.get("aria-hidden") == "true"

    def _texts(self, *, skip_hidden: bool) -> Iterator[str]:
        for child in self.children:
            if isinstance(child, str):
                yield child
            elif not (skip_hidden and child.hidden):
                yield from child._texts(skip_hidden=skip_hidden)

    @property
    def text(self) -> str:
        """The text the user is shown, whitespace collapsed: hidden and ``aria-hidden``
        subtrees left out, and nothing at all inside a hidden ancestor."""
        node: Node | None = self
        while node is not None:
            if node.hidden:
                return ""
            node = node.parent
        return " ".join("".join(self._texts(skip_hidden=True)).split())

    @property
    def raw_text(self) -> str:
        """All text in the markup below this element, hidden or not, whitespace collapsed:
        for a test that checks hidden markup on purpose (a tip's words)."""
        return " ".join("".join(self._texts(skip_hidden=False)).split())

    @property
    def role(self) -> str | None:
        explicit = self.attrs.get("role")
        if explicit:
            return explicit
        if self.tag == "a" and "href" in self.attrs:
            return "link"
        if self.tag in _HEADINGS:
            return "heading"
        if self.tag == "input" and self.attrs.get("type") == "checkbox":
            return "checkbox"
        if self.tag == "section" and (
            "aria-label" in self.attrs or "aria-labelledby" in self.attrs
        ):
            return "region"  # a section is a region only once it has a name
        return _SIMPLE_ROLES.get(self.tag)

    @property
    def name(self) -> str:
        """The accessible name: ``aria-label``, else all the text of the ``aria-labelledby``
        targets (hidden or not: accname reads a node referenced by id in full), else the text content (hidden and ``aria-hidden`` parts left out)."""
        label = self.attrs.get("aria-label")
        if label is not None:
            return " ".join(label.split())
        labelledby = self.attrs.get("aria-labelledby")
        if labelledby:
            parts = [n.raw_text for i in labelledby.split() if (n := self.by_id(i)) is not None]
            return " ".join(" ".join(parts).split())
        return " ".join("".join(self._texts(skip_hidden=True)).split())

    @property
    def description(self) -> str:
        """All the text of the ``aria-describedby`` targets, hidden or not (as for a name)."""
        ids = self.attrs.get("aria-describedby", "").split()
        parts = [n.raw_text for i in ids if (n := self.by_id(i)) is not None]
        return " ".join(" ".join(parts).split())

    def find_all(
        self,
        tag: str | None = None,
        role: str | None = None,
        name: str | None = None,
        text: str | None = None,
    ) -> list[Node]:
        """Elements below this one matching every given criterion; ``name`` and
        ``text`` compare exactly, after whitespace is collapsed. A ``role`` is only in the
        accessibility tree, so a search by role skips hidden elements below this one (the
        shell's hidden failure banner is no alert); search from a hidden element to reach
        what it holds."""
        return [
            n
            for n in (self.iter() if role is None else self._shown())
            if (tag is None or n.tag == tag)
            and (role is None or n.role == role)
            and (name is None or n.name == name)
            and (text is None or n.text == text)
        ]

    def find(self, **criteria: str) -> Node:
        """The one element matching ``criteria``; fails unless there is exactly one."""
        found = self.find_all(**criteria)
        assert len(found) == 1, f"{len(found)} elements match {criteria}: {found}"
        return found[0]


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.document = Node("#document", {}, None)
        self.current = self.document

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag, {k: v if v is not None else "" for k, v in attrs}, self.current)
        self.current.children.append(node)
        if tag not in VOID:
            self.current = node

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag, {k: v if v is not None else "" for k, v in attrs}, self.current)
        self.current.children.append(node)

    def handle_endtag(self, tag: str) -> None:
        node: Node | None = self.current
        while node is not None and node.tag != tag:
            node = node.parent
        if node is not None and node.parent is not None:
            self.current = node.parent  # closes anything left open inside it

    def handle_data(self, data: str) -> None:
        self.current.children.append(data)


def table_rows(table: Node) -> list[dict[str, Node]]:
    """Each body row of ``table`` as {column header text: cell}. Headers come from the
    first row of ``thead``; a header with no visible text is keyed by its accessible name
    (a visually hidden label), so it stays readable."""
    (head,) = [n for n in table.iter() if n.tag == "thead"]
    first = next(n for n in head.iter() if n.tag == "tr")
    headers = [c.text or c.name for c in first.children if isinstance(c, Node) and c.tag == "th"]
    rows = []
    for body in (n for n in table.iter() if n.tag == "tbody"):
        for tr in (c for c in body.children if isinstance(c, Node) and c.tag == "tr"):
            cells = [c for c in tr.children if isinstance(c, Node) and c.tag in ("td", "th")]
            rows.append(dict(zip(headers, cells, strict=False)))
    return rows


def field_label(field: Node) -> str:
    """The text of the one label naming ``field``: a ``<label for>`` or the label around it,
    less the field's own text (a select's options)."""
    tied = [
        n
        for n in field.root.iter()
        if n.tag == "label" and n.attrs.get("for") == field.attrs.get("id")
    ]
    around = [a for a in ancestors(field) if a.tag == "label"]
    (label,) = [n for n in tied if field.attrs.get("id")] + around
    return label.text.replace(field.text, "").strip()


def ancestors(node: Node) -> Iterator[Node]:
    """Each element above ``node``, nearest first."""
    while node.parent is not None:
        node = node.parent
        yield node


def parse(html: str) -> Node:
    builder = _Builder()
    builder.feed(html)
    builder.close()
    return builder.document
