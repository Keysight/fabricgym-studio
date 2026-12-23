"""Every template keeps to the component and token discipline (docs/designs/
ui-refinement.md#verification): controls, chips, badges and cards come from the
``_ui.html`` macros, nothing writes an inline style or a literal colour, and no
template or ``lab/effects.py`` uses an emoji or Unicode pictograph (icons are Lucide,
from the sprite). Nothing of the old pipeline chart comes back (its arrow SVGs and grid
classes), and no control carries its reason in a ``title`` (a reason is a tip). The
scripts (``static/*.js``) build no component markup and write no literal colour: they
clone what the server drew."""

from __future__ import annotations

import html
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "fabricgym_studio" / "templates"
EFFECTS = ROOT / "fabricgym_studio" / "lab" / "effects.py"

# Where the macros live: the one template that may write the raw elements.
MACROS = "_ui.html"
# The Keysight wordmark carries the brand red, the only colour that is not a token
# ("Brand red appears only in the Keysight wordmark", design-language.md).
BRAND = {"_keysight_logo.html": {"#e90029"}}

_PICTOGRAPHS = (
    (0x2190, 0x21FF),  # arrows
    (0x2300, 0x23FF),  # miscellaneous technical
    (0x25A0, 0x25FF),  # geometric shapes
    (0x2600, 0x27BF),  # miscellaneous symbols, dingbats
    (0x2B00, 0x2BFF),  # miscellaneous symbols and arrows
    (0x1F000, 0x1FAFF),  # emoji and pictographs
    (0xFE0F, 0xFE0F),  # emoji presentation selector
)
_BUTTON = re.compile(r"<button\b", re.I)
_CLASS = re.compile(r"""\bclass\s*=\s*(["'])(.*?)\1""", re.I | re.S)
_COMPONENT_CLASSES = frozenset({"chip", "badge", "card"})
_STYLE = re.compile(r"(?<![\w-])style\s*=", re.I)
# The same, handed to a macro: ``attrs={"class": "chip"}`` joins the emitted class, and
# ``attrs={"style": ...}`` passes through xmlattr.
_ATTRS_CLASS = re.compile(r"""(["'])class\1\s*:\s*(["'])(.*?)\2""", re.S)
_ATTRS_STYLE = re.compile(r"""(["'])style\1\s*:""")
# A hex colour (not an entity such as ``&#123;``, nor an id such as ``#add-lab``), or a
# colour function. ``attr`` names the attribute a value opens, so a fragment reference
# (``href="#fed"``, ``hx-target="#bad"``) is not read as a colour.
_COLOUR = re.compile(
    r"""(?:(?P<attr>[\w:-]+)\s*=\s*["']\s*)?"""
    r"(?P<colour>(?<![&\w])#(?:[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})(?![\w-])"
    r"|\b(?:rgba?|hsla?)\()",
    re.I,
)
_REFERENCES = ("href", "xlink:href", "for", "form", "list")
# The old pipeline chart (before the vertical stages, ui-refinement.md#lab-page): a grid of
# cells ("cell in", "cell out") joined by arrows and elbows. None of it may come back.
_OLD_CHART_CLASSES = frozenset({"chart", "cell", "join", "elbow"})
_ARROW_SVG = re.compile(r"""<svg\b[^>]*?\bclass\s*=\s*(["'])arrow(?![\w-])""", re.I | re.S)
# A reason is a tip: a real element, read as the description and opened on hover and focus
# (design-language.md#tooltips). A title is neither, so no element carries one and no macro
# is handed one in its attrs, with two exceptions where nothing else describes the element
# and nothing needed to act is in it: a link's native fallback and a numeric cell's exact
# size (``<td class="num">``).
_TAG = re.compile(r"<([a-z][\w-]*)\b([^>]*)>", re.I | re.S)
_TITLE_ATTR = re.compile(r"(?<![\w-])title\s*=", re.I)
_ATTRS_TITLE = re.compile(r"""(["'])title\1\s*:""")


def _is_pictograph(ch: str) -> bool:
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _PICTOGRAPHS)


def _pictographs(where: str, text: str) -> list[str]:
    return [
        f"{where}:{n}: pictograph U+{ord(ch):04X} {ch!r}"
        for n, line in enumerate(text.splitlines(), 1)
        for ch in line
        if _is_pictograph(ch)
    ]


def template_violations(name: str, source: str) -> list[str]:
    """Each place ``source`` (template ``name``) breaks the discipline, as text. The
    rules read the whole source, so an attribute Jinja wraps over lines is still seen."""
    out: list[str] = []

    def hit(pos: int, what: str) -> None:
        out.append(f"{name}:{source.count(chr(10), 0, pos) + 1}: {what}")

    if name != MACROS:
        for m in _BUTTON.finditer(source):
            hit(m.start(), "raw <button>, use ui.button or ui.command_button")
        for m, group in [(m, 2) for m in _CLASS.finditer(source)] + [
            (m, 3) for m in _ATTRS_CLASS.finditer(source)
        ]:
            tokens = _COMPONENT_CLASSES & set(m.group(group).split())
            if tokens:
                hit(m.start(), f"class {sorted(tokens)}, use the ui macro")
        for m in _ATTRS_STYLE.finditer(source):
            hit(m.start(), "style passed to a macro, style it in app.css from tokens")
    for m in _STYLE.finditer(source):
        hit(m.start(), "style attribute, style it in app.css from tokens")
    for m in _ARROW_SVG.finditer(source):
        hit(m.start(), "old pipeline chart: <svg class=arrow>, draw the stages (_pipeline.html)")
    for m, group in [(m, 2) for m in _CLASS.finditer(source)] + [
        (m, 3) for m in _ATTRS_CLASS.finditer(source)
    ]:
        if tokens := _OLD_CHART_CLASSES & set(m.group(group).split()):
            hit(m.start(), f"old pipeline chart: class {sorted(tokens)}, draw the stages")
    for m in _TAG.finditer(source):
        tag, attrs = m.group(1).lower(), m.group(2)
        if not _TITLE_ATTR.search(attrs):
            continue
        cls = _CLASS.search(attrs)
        classes = set(cls.group(2).split()) if cls else set()
        if tag == "a" or (tag == "td" and "num" in classes):
            continue
        if "tip-host" in classes:
            hit(m.start(), "title on a tip host, its tip is the reason")
        else:
            hit(m.start(), f"title on a <{tag}>, give its reason as a tip")
    for m in _ATTRS_TITLE.finditer(source):
        hit(m.start(), "title passed to a macro's attrs, give a reason as its tip")
    for m in _COLOUR.finditer(source):
        attr, colour = (m.group("attr") or "").lower(), m.group("colour")
        if attr in _REFERENCES or attr.startswith(("hx-", "aria-")):
            continue
        if colour.lower() not in BRAND.get(name, set()):
            hit(m.start("colour"), f"literal colour {colour!r}, use a token")
    # Entities name pictographs too (``&#9888;``, ``&rarr;``): read them as characters.
    out += _pictographs(name, html.unescape(source))
    return sorted(out, key=lambda v: int(v.split(":")[1]))


def python_pictographs(path: Path) -> list[str]:
    """Rule 4 (no pictographs) for a Python source file."""
    return _pictographs(path.name, path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", sorted(TEMPLATES.glob("*.html")), ids=lambda p: p.name)
def test_templates_follow_the_discipline(path: Path) -> None:
    assert template_violations(path.name, path.read_text(encoding="utf-8")) == []


def test_effects_has_no_pictographs() -> None:
    assert python_pictographs(EFFECTS) == []


# (source, the rule that must fire, whether _ui.html is exempt from it). Rules 1 (raw
# button) and 2 (component class, inline or through a macro) exempt _ui.html; the
# rest bind it too.
_SEEDS = [
    ("<button>Go</button>", "raw <button>", True),
    ('<a class="chip active" href="/">x</a>', "class ['chip']", True),
    ('<span class="badge live">', "class ['badge']", True),
    ('<div class="card warn">', "class ['card']", True),
    ('<div class="x\n  card">', "class ['card']", True),  # wrapped over lines
    ("{{ ui.link_button('Go', '/', attrs={\"class\": \"chip\"}) }}", "class ['chip']", True),
    ("{{ ui.button('Go', attrs={'style': 'color: red'}) }}", "style passed to a macro", True),
    ('<iframe style="width:100%">', "style attribute", False),
    ('<iframe\nstyle="width:100%">', "style attribute", False),
    ("&#9888; Problem", "pictograph U+26A0", False),
    ("Next &rarr;", "pictograph U+2192", False),
    ("\u2600\ufe0f Light", "pictograph U+FE0F", False),
    ('<span class="x" data-c="#1f6feb">', "literal colour '#1f6feb'", False),
    ("<b data-c='rgb(0 0 0)'>", "literal colour 'rgb('", False),
    # The old pipeline chart (a grid of cells joined by arrows) is gone for good.
    ('<svg class="arrow" viewBox="0 0 8 8">', "old pipeline chart: <svg class=arrow>", False),
    (
        "<svg aria-hidden='true' class='arrow right'>",
        "old pipeline chart: <svg class=arrow>",
        False,
    ),
    ('<div class="chart">', "old pipeline chart: class ['chart']", False),
    ('<td class="cell in">', "old pipeline chart: class ['cell']", False),
    ('<span class="join down">', "old pipeline chart: class ['join']", False),
    ('<i class="x elbow">', "old pipeline chart: class ['elbow']", False),
    ("{{ ui.card(attrs={'class': 'chart'}) }}", "old pipeline chart: class ['chart']", False),
    # A reason is a tip (described, reachable by keyboard), never a title on a control.
    ('<button title="A command is running">Go</button>', "title on a <button>", False),
    ('<input name="n"\n  title="letters and digits">', "title on a <input>", False),
    ('<select title="pick one">', "title on a <select>", False),
    ('<span class="tip-host" tabindex="0" title="why">', "title on a tip host", False),
    ('<span role="button" title="why">', "title on a <span>", False),
    # Not only controls: a reason in a status cell's title is hover-only too.
    ('<span class="labs-status" title="why">', "title on a <span>", False),
    ('<div\n  title="why">', "title on a <div>", False),
    ('<td class="number" title="why">', "title on a <td>", False),
    (
        "{{ ui.button('Go', attrs={'title': 'A command is running'}) }}",
        "title passed to a macro",
        False,
    ),
    (
        '{{ ui.command_button("deploy", "Deploy", e, attrs={"title": why}) }}',
        "title passed to a macro",
        False,
    ),
]


@pytest.mark.parametrize(("source", "rule", "macro_exempt"), _SEEDS)
def test_discipline_catches_each_kind(source: str, rule: str, macro_exempt: bool) -> None:
    assert [v for v in template_violations("x.html", source) if rule in v]
    in_macros = [v for v in template_violations(MACROS, source) if rule in v]
    assert bool(in_macros) is not macro_exempt


def test_violations_name_the_line_they_start_on() -> None:
    (hit,) = template_violations("x.html", '<p>\n<div class="x\n card">')
    assert hit.startswith("x.html:2: ")


@pytest.mark.parametrize(
    "source",
    [
        '<a class="chips-list">',  # whole class tokens only
        '<a class="card-title badge-dot">',
        '<a href="#add">',  # fragment references and ids, not colours
        '<div hx-target="#fed" hx-include="#bad">',
        "<p>See #add-lab</p>",
        "&#123;",
        "{{ ui.button('Go') }}",
        "{{ ui.button('Go', attrs={'class': 'chips-list'}) }}",
        '<p data-style="x">',
        # A title on a link (a native fallback), or on an element with no other way to
        # describe itself, is not a control's reason.
        '<a href="/run/x" title="Experiment: 3 runs">x</a>',
        '<td class="num" title="1024 bytes">1 KB</td>',
        "{{ ui.chip(c.label, c.href, title=c.title) }}",
        '{% call ui.card(title="Pipeline") %}',
        '<p data-title="x">',
        # Whole class tokens only: the stages, skeletons and their kin are not the chart.
        '<div class="skeleton skeleton-chart">',
        '<span class="chart-card join-line cells">',
        '<svg class="icon arrow-down">',
    ],
)
def test_discipline_leaves_lookalikes_alone(source: str) -> None:
    assert template_violations("x.html", source) == []


def test_brand_red_only_in_the_wordmark() -> None:
    assert template_violations("_keysight_logo.html", '<path fill="#E90029"/>') == []
    assert template_violations("x.html", '<path fill="#E90029"/>')


def test_python_pictographs_reads_the_file(tmp_path: Path) -> None:
    src = tmp_path / "effects.py"
    src.write_text('"""Changes the lab ⚠."""\n', encoding="utf-8")
    (hit,) = python_pictographs(src)
    assert "effects.py:1" in hit and "U+26A0" in hit


_H3 = re.compile(r"<h3\b([^>]*)>", re.I)
_TITLE_CLASSES = frozenset({"card-title", "block-title"})


def bare_h3s(text: str) -> list[str]:
    """Each ``<h3>`` with no title class: a title inside a card's own markup (a panel, a
    pipeline) or a dialog block is Subheading with 12 px to its content, as a card's
    title is (R-F1-1, R-F1-10), never the bare Heading."""
    out = []
    for m in _H3.finditer(text):
        cls = _CLASS.search(m.group(1))
        if not cls or not _TITLE_CLASSES & set(cls.group(2).split()):
            out.append(m.group(0))
    return out


@pytest.mark.parametrize("path", sorted(TEMPLATES.glob("*.html")), ids=lambda p: p.name)
def test_every_h3_is_a_titled_block(path: Path) -> None:
    assert bare_h3s(path.read_text()) == []


def test_bare_h3_check_catches_a_bare_title() -> None:
    assert bare_h3s("<h3>Panel</h3><h3 class='muted'>x</h3>") == ["<h3>", "<h3 class='muted'>"]
    assert bare_h3s('<h3 class="card-title">Panel</h3>') == []


# The gallery's forced-state classes (static/app.css, the Components banner): a state rule
# also matches .is-hover, .is-pressed or .is-focus so /design can draw that state at rest.
# Only the gallery sets them; anywhere else they would show a state nobody reached.
GALLERY = "design.html"
GALLERY_PY = ROOT / "fabricgym_studio" / "design_routes.py"
_FORCED_STATE = re.compile(r"(?<![\w-])is-(?:hover|pressed|focus)(?![\w-])")


def forced_state_uses(name: str, source: str) -> list[str]:
    """Each place ``source`` (file ``name``) names a gallery forced-state class."""
    return [
        f"{name}:{source.count(chr(10), 0, m.start()) + 1}: {m.group(0)} outside the gallery"
        for m in _FORCED_STATE.finditer(source)
    ]


@pytest.mark.parametrize(
    "path",
    [p for p in sorted(TEMPLATES.glob("*.html")) if p.name != GALLERY]
    + [p for p in sorted((ROOT / "fabricgym_studio").rglob("*.py")) if p != GALLERY_PY],
    ids=lambda p: str(p.relative_to(ROOT)),
)
def test_only_the_gallery_forces_states(path: Path) -> None:
    assert forced_state_uses(path.name, path.read_text(encoding="utf-8")) == []


def test_forced_state_check_catches_each_class() -> None:
    src = '<a class="tab is-hover">\n{{ ui.button("Go", attrs={"class": "is-pressed is-focus"}) }}'
    hits = forced_state_uses("x.html", src)
    assert [h.split(": ")[1] for h in hits] == [
        "is-hover outside the gallery",
        "is-pressed outside the gallery",
        "is-focus outside the gallery",
    ]
    assert hits[1].startswith("x.html:2: ")
    assert forced_state_uses("x.html", '<a class="is-hovered this-is-focus">') == []


# The scripts (static/*.js) keep to it too: a component's markup is drawn by the server,
# from the _ui.html macros, so a script clones a server-drawn <template>, or inserts HTML
# the server sent (a task's badge_html), and never builds a button, badge, card, chip,
# banner or toast itself, nor writes a literal colour.
STATIC = ROOT / "fabricgym_studio" / "static"
SCRIPTS = sorted(STATIC.glob("*.js"))

# A component's base class: each of these, and (for the first set) its variants
# ("btn-primary", "badge-live", "banner-danger"). A state modifier a script toggles on a
# server-drawn component ("is-busy", "well-wrap") is neither.
_JS_COMPONENTS = frozenset({"btn", "badge", "card", "chip", "banner", "toast"})
_JS_COMPONENTS_EXACT = frozenset({"dialog", "well", "skeleton", "inline-status", "task-panel"})
_CLASS_NAME = re.compile(r"""\.className\s*\+?=\s*(["'`])((?:\\.|(?!\1).)*?)\1""", re.S)
_CLASS_LIST = re.compile(r"\.classList\.(?:add|toggle|replace)\(([^)]*)\)", re.S)
_SET_CLASS = re.compile(
    r"""\.setAttribute\(\s*(["'])class\1\s*,\s*(["'`])((?:\\.|(?!\2).)*?)\2""", re.S
)
_MARKUP = re.compile(r"<[a-z]", re.I)
_CREATE_BUTTON = re.compile(r"""createElement\(\s*(["'`])button\1\s*\)""", re.I)
# A selector names an id, which can look like a hex colour ("#fed"): not a colour.
_SELECTOR_CALL = re.compile(r"""(?:querySelector(?:All)?|closest|matches)\(\s*["'`][^"'`]*$""")


# Where a "/" opens a regular expression rather than dividing: after one of these, or at
# the start, or after one of the keywords.
_REGEX_AFTER = frozenset("(,=:[!&|?{};+-*%<>~^")
_REGEX_KEYWORDS = ("return", "typeof", "case", "do", "else", "in", "of", "void", "yield")


def js_literals(source: str) -> tuple[str, list[tuple[int, str]]]:
    """``source`` with its comments and regular expression literals blanked (newlines and
    offsets kept), and each string literal as (offset of its text, text). A quote inside a
    comment or a regular expression opens no string. A template literal's ``${...}`` is
    read as part of its text."""
    code = list(source)
    strings: list[tuple[int, str]] = []
    i, n = 0, len(source)

    def blank(a: int, b: int) -> None:
        for k in range(a, b):
            if code[k] != "\n":
                code[k] = " "

    def regex_allowed(at: int) -> bool:
        j = at - 1
        while j >= 0 and source[j].isspace():
            j -= 1
        if j < 0 or source[j] in _REGEX_AFTER:
            return True
        word = re.search(r"[A-Za-z_$]+$", source[: j + 1])
        return bool(word) and word.group(0) in _REGEX_KEYWORDS

    while i < n:
        ch = source[i]
        if source.startswith("//", i):
            end = source.find("\n", i)
            end = n if end < 0 else end
            blank(i, end)
            i = end
        elif source.startswith("/*", i):
            end = source.find("*/", i + 2)
            end = n if end < 0 else end + 2
            blank(i, end)
            i = end
        elif ch in "\"'`":
            j = i + 1
            while j < n and source[j] != ch:
                j += 2 if source[j] == "\\" else 1
            strings.append((i + 1, source[i + 1 : j]))
            i = j + 1
        elif ch == "/" and regex_allowed(i):
            j, in_class = i + 1, False
            while j < n and source[j] != "\n" and (in_class or source[j] != "/"):
                if source[j] == "\\":
                    j += 1
                elif source[j] in "[]":
                    in_class = source[j] == "["
                j += 1
            j += 1
            while j < n and source[j].isalpha():  # flags
                j += 1
            blank(i, j)
            i = j
        else:
            i += 1
    return "".join(code), strings


def _component_tokens(classes: str) -> list[str]:
    return sorted(
        t
        for t in classes.split()
        if t in _JS_COMPONENTS_EXACT
        or t in _JS_COMPONENTS
        or ("-" in t and t.split("-", 1)[0] in _JS_COMPONENTS)
    )


def script_violations(name: str, source: str) -> list[str]:
    """Each place script ``name``'s ``source`` builds component markup or writes a literal
    colour, as text. Cloning a <template> and inserting a server-sent string pass: neither
    names a component class in a literal."""
    out: list[str] = []
    code, strings = js_literals(source)

    def hit(pos: int, what: str) -> None:
        out.append(f"{name}:{source.count(chr(10), 0, pos) + 1}: {what}")

    for m in _CLASS_NAME.finditer(code):
        if tokens := _component_tokens(m.group(2)):
            hit(m.start(), f"className {tokens}, clone a server-drawn template")
    for m in _CLASS_LIST.finditer(code):
        for at, text in strings:
            if m.start(1) <= at < m.end(1) and (tokens := _component_tokens(text)):
                hit(m.start(), f"classList {tokens}, clone a server-drawn template")
    for m in _SET_CLASS.finditer(code):
        if tokens := _component_tokens(m.group(3)):
            hit(m.start(), f"class attribute {tokens}, clone a server-drawn template")
    # Markup in a string literal, wherever it goes (innerHTML, insertAdjacentHTML,
    # htmx.swap, a DOMParser): a raw button, or a component's class.
    for at, text in strings:
        if not _MARKUP.search(text):
            continue
        for b in _BUTTON.finditer(text):
            hit(at + b.start(), "raw <button> in script markup, clone a template")
        for c in _CLASS.finditer(text):
            if tokens := _component_tokens(c.group(2)):
                hit(at + c.start(), f"markup with class {tokens}, clone a template")
    for m in _CREATE_BUTTON.finditer(code):
        hit(m.start(), "createElement('button'), clone a server-drawn template")
    # Comments are blanked: a colour named in prose paints nothing.
    for m in _COLOUR.finditer(code):
        start = m.start("colour")
        if _SELECTOR_CALL.search(code[max(0, start - 200) : start]):
            continue
        hit(start, f"literal colour {m.group('colour')!r}, use a token")
    return sorted(set(out), key=lambda v: int(v.split(":")[1]))


def test_every_script_is_scanned() -> None:
    assert {p.name for p in SCRIPTS} >= {"app.js", "lab.js", "task.js"}


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_scripts_follow_the_discipline(path: Path) -> None:
    assert script_violations(path.name, path.read_text(encoding="utf-8")) == []


_SCRIPT_SEEDS = [
    ('btn.className = "btn btn-primary";', "className ['btn', 'btn-primary']"),
    ("el.className = 'x card';", "className ['card']"),
    ("el.className += ` chip`;", "className ['chip']"),
    ('el.classList.add("badge", "badge-live");', "classList ['badge']"),
    ('el.classList.add("x", "badge-live");', "classList ['badge-live']"),
    ("el.classList.toggle('toast', on);", "classList ['toast']"),
    ('el.classList.replace("a", "banner-danger");', "classList ['banner-danger']"),
    ('el.setAttribute("class", "banner banner-danger");', "class attribute ['banner'"),
    ("box.innerHTML = '<span class=\"badge live\">x</span>';", "markup with class ['badge']"),
    (
        'box.insertAdjacentHTML("beforeend", `<div class="card">${t}</div>`);',
        "markup with class ['card']",
    ),
    ("htmx.swap(box, \"<p class='well'>x</p>\", {});", "markup with class ['well']"),
    ('box.innerHTML = "<button>Go</button>";', "raw <button> in script markup"),
    ('const b = document.createElement("button");', "createElement('button')"),
    ('el.style.color = "#1f6feb";', "literal colour '#1f6feb'"),
    ("el.style.background = 'rgb(0 0 0)';", "literal colour 'rgb('"),
    ("el.style.borderColor = `hsl(200 50% 50%)`;", "literal colour 'hsl('"),
    # An apostrophe in a comment opens no string that would hide what follows.
    (
        "// the server's toast\nbox.innerHTML = '<span class=\"badge\">x</span>';",
        "markup with class ['badge']",
    ),
    ("/* it's */ el.innerHTML = `<p class=\"card\">`; // don't", "markup with class ['card']"),
    # Nor does a quote in a regular expression literal.
    ("const q = /'/g; el.innerHTML = '<b class=\"chip\">';", "markup with class ['chip']"),
]


@pytest.mark.parametrize(("source", "rule"), _SCRIPT_SEEDS)
def test_script_discipline_catches_each_kind(source: str, rule: str) -> None:
    assert [v for v in script_violations("x.js", source) if rule in v], script_violations(
        "x.js", source
    )


@pytest.mark.parametrize(
    "source",
    [
        # Cloning a server-drawn template, as app.js does for a toast and lab.js for a status.
        "const t = tpl.content.firstElementChild.cloneNode(true); box.replaceChildren(t);",
        "box.replaceChildren(template.content.cloneNode(true));",
        # Inserting HTML the server sent (task.js: a task's badge_html).
        "tpl.innerHTML = doc.badge_html;",
        'htmx.swap(target, html, { swapStyle: "innerHTML" });',
        'box.innerHTML = "";',
        # State modifiers on a server-drawn component, and reading a class.
        'save.classList.toggle("is-busy", on); well.classList.toggle("well-wrap", on);',
        'pick.classList.add("selected"); if (el.classList.contains("badge")) return;',
        'hidden.className = "run-hidden";',
        'el.className = "chips-list badgeish";',
        # Selectors naming ids, and tokens set through a custom property.
        'document.querySelector("#add-lab"); el.closest("#fed");',
        'bar.style.setProperty("--task-fraction", String(f));',
        'const li = document.createElement("li");',
    ],
)
def test_script_discipline_leaves_lookalikes_alone(source: str) -> None:
    assert script_violations("x.js", source) == []


def test_script_violations_name_their_line() -> None:
    (hit,) = script_violations("x.js", 'let a;\nlet b;\nel.className = "badge";')
    assert hit.startswith("x.js:3: ")
