"""The design tokens (static/tokens.css) meet the language's contrast rules in both
themes, and the stylesheet (static/app.css) writes no literal colour, length, radius,
shadow or duration: those live only in tokens.css (docs/designs/design-language.md#foundations)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "fabricgym_studio" / "static"
TOKENS = STATIC / "tokens.css"
APP_CSS = STATIC / "app.css"

SURFACES = (
    "--surface-page",
    "--surface-raised",
    "--surface-sunken",
    "--surface-overlay",
    "--surface-hover",
)
TONES = ("success", "warning", "danger", "info")
EFFECTS = ("local", "reads", "changes", "teardown")

_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_HEX = re.compile(r"#[0-9a-fA-F]{6}")
_VAR = re.compile(r"var\(\s*(--[\w-]+)\s*\)")
_MIX = re.compile(r"color-mix\(\s*in\s+srgb\s*,\s*(.+?)\s+([\d.]+)%\s*,\s*(.+?)\s*\)$")


def _strip_comments(css: str) -> str:
    return _COMMENT.sub("", css)


def _top_level_blocks(css: str) -> list[tuple[str, str]]:
    """``(selector, body)`` for each top-level rule; nested rules (``@media``) keep
    their inner braces in ``body``."""
    blocks, depth, start, sel_start = [], 0, 0, 0
    for i, ch in enumerate(css):
        if ch == "{":
            if depth == 0:
                start = i + 1
                selector = css[sel_start:i]
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                blocks.append((" ".join(selector.split()), css[start:i]))
                sel_start = i + 1
    return blocks


def _declarations(body: str) -> dict[str, str]:
    out = {}
    for decl in body.split(";"):
        name, sep, value = decl.partition(":")
        if sep and name.strip().startswith("--"):
            out[name.strip()] = " ".join(value.split())
    return out


def _hex(value: str) -> str:
    return value.lower() if _HEX.fullmatch(value) else value


def mix(a: str, b: str, percent: float) -> str:
    """``color-mix(in srgb, a percent%, b)`` for two ``#rrggbb`` colours."""
    p = percent / 100
    channels = [
        round(int(a[i : i + 2], 16) * p + int(b[i : i + 2], 16) * (1 - p)) for i in (1, 3, 5)
    ]
    return "#" + "".join(f"{c:02x}" for c in channels)


def _resolve(value: str, theme: dict[str, str]) -> str:
    def one(v: str) -> str:
        m = _VAR.fullmatch(v.strip())
        return theme.get(m.group(1), v) if m else v.strip()

    m = _MIX.fullmatch(value)
    if m:
        a, b = _hex(one(m.group(1))), _hex(one(m.group(3)))
        if _HEX.fullmatch(a) and _HEX.fullmatch(b):
            return mix(a, b, float(m.group(2)))
        return value
    return _hex(one(value))


def parse_tokens(css: str) -> dict[str, dict[str, str]]:
    """``{"light": {...}, "dark": {...}}``. Dark is the light block overlaid with the
    dark block; ``var(--x)`` resolves one level and ``color-mix(in srgb, ...)`` to hex."""
    light: dict[str, str] = {}
    dark_only: dict[str, str] = {}
    for selector, body in _top_level_blocks(_strip_comments(css)):
        if selector == ':root, [data-theme="light"]':
            light.update(_declarations(body))
        elif selector == '[data-theme="dark"]':
            dark_only.update(_declarations(body))
    themes = {"light": dict(light), "dark": {**light, **dark_only}}
    return {
        name: {k: _resolve(v, theme) for k, v in theme.items()} for name, theme in themes.items()
    }


def _luminance(colour: str) -> float:
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(int(colour[i : i + 2], 16) / 255) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio of two ``#rrggbb`` colours."""
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _tint(effect: str) -> str:
    return f"color-mix(in srgb, var(--effect-{effect}) 14%, var(--surface-raised))"


def _pairs() -> list[tuple[str, str, float]]:
    """``(foreground, background, minimum)``; a background is a token or ``_tint``."""
    text = []
    for fg in ("--text", "--text-muted", "--link"):
        text += [(fg, s) for s in SURFACES]
    for tone in TONES:
        text += [
            (f"--{tone}-fg", f"--{tone}-tint"),  # badges, banner icons
            (f"--{tone}-fg", "--surface-raised"),  # inline status, form errors
            (f"--{tone}-fg", "--surface-overlay"),  # toasts and dialogs
            ("--text", f"--{tone}-tint"),  # a banner's body text
            ("--link", f"--{tone}-tint"),  # and its links
        ]
    # Not checked: tone fg on --surface-sunken / --surface-hover. Light --success-fg is
    # 4.37:1 / 4.45:1 there; the palette is fixed (controller ruling R10, reported to the
    # user), so nothing may draw a tone's text on those surfaces until it changes.
    text += [
        ("--text-muted", "--surface-sunken"),  # the neutral badge
        ("--on-accent", "--accent"),
        ("--on-accent", "--accent-hover"),
        ("--on-danger", "--danger-fg"),  # the danger button
        ("--on-danger", "--danger-hover"),
        ("--text", "--selection"),  # selected text in the SQL editor
    ]
    for effect in EFFECTS:
        text += [
            (f"--effect-{effect}-ink", f"--effect-{effect}"),
            ("--text", _tint(effect)),  # the quiet command button's label
        ]
    edges = [
        ("--border-strong", s) for s in ("--surface-page", "--surface-raised", "--surface-overlay")
    ]
    edges += [("--focus-ring", s) for s in SURFACES]
    for effect in EFFECTS:
        edges += [
            (f"--effect-{effect}", "--surface-raised"),
            (f"--effect-{effect}", _tint(effect)),
        ]
    # --text-subtle is for placeholders and disabled text only, which WCAG exempts from
    # 4.5:1; it is held to 3:1 so it still reads as text.
    edges += [("--text-subtle", s) for s in SURFACES]
    unique = list(dict.fromkeys(text))
    return [(fg, bg, 4.5) for fg, bg in unique] + [(fg, bg, 3.0) for fg, bg in edges]


def contrast_failures(tokens: dict[str, dict[str, str]]) -> list[str]:
    failures = []
    for theme_name, theme in tokens.items():
        for fg_name, bg_name, minimum in _pairs():
            fg = theme.get(fg_name, "")
            bg = (
                _resolve(bg_name, theme)
                if bg_name.startswith("color-mix")
                else theme.get(bg_name, "")
            )
            where = f"{theme_name}: {fg_name} on {bg_name}"
            if not (_HEX.fullmatch(fg) and _HEX.fullmatch(bg)):
                failures.append(f"{where}: not a hex colour ({fg!r} on {bg!r})")
                continue
            ratio = contrast(fg, bg)
            if ratio < minimum:
                failures.append(f"{where}: {ratio:.2f} < {minimum}")
    return failures


def test_contrast_of_known_pairs():
    assert round(contrast("#ffffff", "#000000"), 2) == 21.0
    assert round(contrast("#767676", "#ffffff"), 2) == 4.54
    assert mix("#ffffff", "#000000", 14) == "#242424"


def test_palette_meets_contrast():
    assert contrast_failures(parse_tokens(TOKENS.read_text())) == []


def _nudge(css: str, old: str, new: str) -> str:
    assert css.count(old) == 1, old
    return css.replace(old, new)


def test_contrast_check_catches_a_nudged_token():
    css = TOKENS.read_text()
    # A nudged token can fail several pairs; every failure is the nudge's.
    muted = contrast_failures(
        parse_tokens(_nudge(css, "--text-muted: #5c6370", "--text-muted: #9aa0aa"))
    )
    assert muted
    assert all("light: --text-muted on" in f for f in muted), muted
    ring = contrast_failures(
        parse_tokens(_nudge(css, "--focus-ring: #7ab0f5", "--focus-ring: #2f6fd6"))
    )
    assert ring
    assert all("dark: --focus-ring on" in f for f in ring), ring
    assert any("--surface-overlay" in f for f in ring), ring


def test_every_language_token_is_defined_in_both_themes():
    tokens = parse_tokens(TOKENS.read_text())
    colour = [
        *SURFACES,
        "--border", "--border-subtle", "--border-strong",
        "--text", "--text-muted", "--text-subtle", "--link",
        "--accent", "--accent-hover", "--on-accent", "--focus-ring", "--on-danger",
        "--danger-hover", "--selection", "--backdrop", "--tok-type",
        "--accent-pressed", "--danger-pressed", "--hover-overlay", "--pressed-overlay",
        *(f"--{t}-{k}" for t in TONES for k in ("fg", "tint")),
        *(f"--effect-{e}{k}" for e in EFFECTS for k in ("", "-ink")),
    ]  # fmt: skip
    other = [
        "--font-sans", "--font-mono", "--fw-regular", "--fw-medium", "--fw-semibold",
        *(f"--{p}-{s}" for p in ("fs", "lh") for s in (
            "title", "heading", "subheading", "body", "small", "caption", "code", "output")),
        *(f"--space-{n}" for n in range(1, 8)),
        "--control-md", "--control-sm", "--icon-md", "--icon-sm", "--row", "--row-dense",
        "--topbar", "--content-max", "--dialog-sm", "--dialog-md", "--dialog-lg", "--bar", "--line",
        *(f"--radius-{s}" for s in ("sm", "md", "lg", "xl", "full")),
        "--shadow-floating", "--shadow-modal", "--dur-fast", "--dur-base", "--dur-slow", "--ease",
    ]  # fmt: skip
    for theme in tokens.values():
        missing = [t for t in colour + other if t not in theme]
        assert not missing, missing


def test_non_colour_tokens_are_only_in_the_first_block():
    blocks = dict(_top_level_blocks(_strip_comments(TOKENS.read_text())))
    dark = _declarations(blocks['[data-theme="dark"]'])
    assert not [t for t in dark if re.match(r"--(space|fs|lh|fw|font|radius|dur|size|control)", t)]


# Literal discipline ------------------------------------------------------------

_STRING = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'")
_COLOUR = re.compile(
    r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\(|\b(?:white|black|red|green|blue|gray|grey)\b", re.I
)
_LENGTH = re.compile(r"(?<![\w-])(-?\d*\.?\d+)(px|rem|em)\b")
_VIEWPORT = re.compile(r"(?<![\w-])(\d*\.?\d+)(vh|vw|vmin|vmax|dvh|svh|lvh)\b")
_DURATION = re.compile(r"(?<![\w-])\d*\.?\d+m?s\b")
_VAR_ONLY = re.compile(r"var\(--[\w-]+\)")
# 1 px and 2 px are edges: a border, an outline and its offset, a shadow's spread.
_SIDES = ("top", "right", "bottom", "left")
_EDGE_PROPS = frozenset(
    ("border", "border-width", *(f"border-{s}" for s in _SIDES),
     *(f"border-{s}-width" for s in _SIDES),
     "outline", "outline-width", "outline-offset", "box-shadow")
)  # fmt: skip
# --hairline is one pixel for an edge; elsewhere only where a rule needs exactly one pixel
# and says why in tokens.css: a visually hidden box, a tab overlapping its bar's border.
_HAIRLINE_EXCEPTIONS = frozenset(
    {(".visually-hidden", "width"), (".visually-hidden", "height"),
     (".visually-hidden", "margin"), (".topbar-links", "margin"),
     (".page-tabs", "background-size")}
)  # fmt: skip


def literal_violations(css: str) -> list[str]:
    """Every literal colour, length, duration, radius, shadow, stroke or opacity in
    ``css``'s declarations. ``0`` is the only literal length allowed anywhere; ``1px``
    and ``2px`` only on an edge (``border*``, ``outline*``, ``box-shadow``), so no gap,
    padding, margin or nudge is off the space scale. ``var(--hairline)`` follows the same
    rule (bar ``_HAIRLINE_EXCEPTIONS``). A viewport length is the whole viewport
    (``100vh``), never a fraction of it, and an opacity is ``0`` or ``1``."""
    out = []
    body = _strip_comments(css)
    for rule in re.finditer(r"([^{}]*)\{([^{}]*)\}", body):
        selector = " ".join(rule.group(1).split())
        for decl in rule.group(2).split(";"):
            prop, sep, value = decl.partition(":")
            if not sep:
                continue
            prop = prop.strip().lower()
            value = _STRING.sub('""', " ".join(value.split()))
            where = f"{selector} {{ {prop}: {value} }}"
            if _COLOUR.search(value):
                out.append(f"colour: {where}")
            edge = prop in _EDGE_PROPS
            if (
                "var(--hairline)" in value
                and not edge
                and (selector, prop) not in _HAIRLINE_EXCEPTIONS
            ):
                out.append(f"hairline: {where}")
            for number, unit in _LENGTH.findall(value):
                hairline = f"{number.lstrip('-')}{unit}" in ("1px", "2px")
                if float(number) != 0 and not (hairline and edge):
                    out.append(f"length {number}{unit}: {where}")
            for number, unit in _VIEWPORT.findall(value):
                if float(number) != 100:
                    out.append(f"length {number}{unit}: {where}")
            if _DURATION.search(value):
                out.append(f"duration: {where}")
            plain = value.replace("!important", "").strip()
            if prop == "border-radius" and not (
                _VAR_ONLY.fullmatch(plain) or plain in ("0", "50%")
            ):
                out.append(f"radius: {where}")
            if prop == "box-shadow" and not (_VAR_ONLY.fullmatch(plain) or plain == "none"):
                out.append(f"shadow: {where}")
            if prop == "stroke-width" and not _VAR_ONLY.fullmatch(plain):
                out.append(f"stroke: {where}")
            if prop == "opacity" and not (_VAR_ONLY.fullmatch(plain) or plain in ("0", "1")):
                out.append(f"opacity: {where}")
    return out


def test_stylesheet_has_no_literals():
    assert literal_violations(APP_CSS.read_text()) == []


def test_literal_check_catches_each_kind():
    for css in (
        "a{color:#fff}",
        "a{padding:10px}",
        "a{transition:color 100ms}",
        "a{border-radius:3px}",
        "a{box-shadow:0 0 1px #000}",
        "a{background:rgb(0 0 0 / 0.5)}",
        "a{color:white}",
        "a{margin:0.5rem}",
        "a{max-height:85vh}",
        "a{stroke-width:1.5}",
        "a{opacity:.35}",
    ):
        assert literal_violations(css), css
    assert literal_violations("a{padding:var(--space-2);border:1px solid var(--border)}") == []
    # Selectors, strings, comments and unit-free or relative values are not literals.
    ok = '#fade-btn{content:"\\25B2 10px";width:100vw;flex:1 1 50%;opacity:0;columns:3 4ch}/* #fff 3px */'
    assert literal_violations(ok) == []


def test_hairline_lengths_are_only_for_edges():
    """1 px and 2 px are an edge's width, never a step of the space scale."""
    for css in (
        "a{padding:2px 0}",
        "a{margin-top:2px}",
        "a{gap:1px}",
        "a{transform:translateY(1px)}",
        "a{width:1px}",
        "a{border-spacing:2px}",
        "a{border-image-width:1px}",
        "a{padding:var(--hairline)}",
        ".visually-hidden{padding:var(--hairline)}",
    ):
        assert literal_violations(css), css
    edges = (
        "a{border:1px solid var(--border);border-bottom:2px solid transparent;"
        "border-left-width:1px;outline:2px solid var(--focus-ring);outline-offset:-2px;"
        "border-top:var(--hairline) solid var(--border)}"
        ".topbar-links{margin:0 0 calc(-1 * var(--hairline))}"
        ".visually-hidden{width:var(--hairline);margin:calc(-1 * var(--hairline))}"
    )
    assert literal_violations(edges) == []


def test_tokens_load_before_the_stylesheet(make_client):
    client = make_client()
    page = client.get("/").text
    assert page.index("/static/tokens.css?v=") < page.index("/static/app.css?v=")
    # The SQL page's CodeMirror CSS comes first, so app.css's dark overrides win.
    page = client.get("/sql").text
    codemirror = page.index("/static/vendor/codemirror.min.css")
    tokens = page.index("/static/tokens.css?v=")
    app = page.index("/static/app.css?v=")
    assert codemirror < tokens < app
    css = client.get("/static/tokens.css")
    assert css.status_code == 200
    assert "--surface-page" in css.text


def token_use_violations(css: str, defined: set[str]) -> list[str]:
    """Tokens ``css`` uses that tokens.css does not define, and design tokens it
    re-declares. A component may alias tokens under a local name (``--fx:
    var(--effect-local)``), but a local name is never a token's: ``--accent:
    var(--danger-fg)`` in app.css would silently override the token everywhere."""
    css = _strip_comments(css)
    used = set(re.findall(r"var\(\s*(--[\w-]+)", css))
    local = set(re.findall(r"(--[\w-]+)\s*:", css))
    return [f"undefined: {t}" for t in sorted(used - defined - local)] + [
        f"re-declares a token: {t}" for t in sorted(local & defined)
    ]


def test_every_token_the_stylesheet_uses_is_defined():
    defined = set(parse_tokens(TOKENS.read_text())["light"])
    assert token_use_violations(APP_CSS.read_text(), defined) == []


def test_token_use_check_catches_an_override_and_an_unknown():
    defined = set(parse_tokens(TOKENS.read_text())["light"])
    ok = ".x { --fx: var(--effect-local); color: var(--fx); background: var(--accent); }"
    assert token_use_violations(ok, defined) == []
    override = ".x { --accent: var(--danger-fg); } .y { color: var(--accent); }"
    assert token_use_violations(override, defined) == ["re-declares a token: --accent"]
    assert token_use_violations(".x { color: var(--nope); }", defined) == ["undefined: --nope"]


# Focus rings -------------------------------------------------------------------

_RULE = re.compile(r"([^{}]*)\{([^{}]*)\}")
_FOCUS = re.compile(r"^(?P<base>.*?):focus-visible$")


def _split_selectors(text: str) -> list[str]:
    """A selector list split on its top-level commas (not those inside ``:is(...)``)."""
    out, depth, cur = [], 0, ""
    for ch in text:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return [re.sub(r"\s*,\s*", ", ", " ".join(s.split())) for s in out + [cur] if s.strip()]


def _rules(css: str) -> list[tuple[list[str], dict[str, str]]]:
    """``(selectors, {property: value})`` for every innermost rule of ``css``, the
    selector list split as CSS does (``:is(a, b)`` stays one selector)."""
    out = []
    for m in _RULE.finditer(_strip_comments(css)):
        selectors = _split_selectors(m.group(1))
        decls = {}
        for decl in m.group(2).split(";"):
            prop, sep, value = decl.partition(":")
            if sep:
                decls[prop.strip().lower()] = " ".join(value.split())
        out.append((selectors, decls))
    return out


def test_rules_split_selector_lists_only_on_top_level_commas():
    css = ":is(.a,.b) > .c, .d:not([x], [y]) { margin: 0 }"
    assert _rules(css) == [([":is(.a, .b) > .c", ".d:not([x], [y])"], {"margin": "0"})]


def _selector_rules(css: str) -> list[tuple[str, dict[str, str]]]:
    """``(selector, {property: value})`` for each selector of every rule of ``css``."""
    return [(sel, decls) for selectors, decls in _rules(css) for sel in selectors]


def inset_ring_violations(css: str) -> list[str]:
    """Each ``:focus-visible`` rule that draws its ring inset (a negative outline-offset)
    on an element some rule fills: an inset ring sits on that fill, and on the accent fill
    the light ring (the accent itself) vanishes. An inset ring is only for an element that
    is never filled (a tab, a top bar link), inside a scroller that would clip it outside."""
    rules = _rules(css)
    out = []
    for selectors, decls in rules:
        if not decls.get("outline-offset", "").startswith("-"):
            continue
        for sel in selectors:
            m = _FOCUS.match(sel)
            if not m:
                continue
            base = m.group("base")
            for other, other_decls in rules:
                fill = other_decls.get("background") or other_decls.get("background-color")
                if fill in (None, "transparent", "none"):
                    continue
                for o in other:
                    rest = o[len(base) :]
                    if o.startswith(base) and (rest == "" or rest[0] in ":[."):
                        out.append(f"{sel}: inset ring over {o} {{ background: {fill} }}")
    return out


def test_focus_rings_are_never_inset_on_a_fill():
    assert inset_ring_violations(APP_CSS.read_text()) == []


def test_inset_ring_check_catches_a_filled_item():
    css = (
        '.seg[aria-pressed="true"] { background: var(--accent); }'
        " .seg:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: -2px; }"
        " .tab:focus-visible { outline-offset: -2px; } .tab:hover { color: var(--text); }"
        " .tabs { background: var(--surface-raised); }"
    )
    (hit,) = inset_ring_violations(css)
    assert hit.startswith(".seg:focus-visible: inset ring over .seg[aria-pressed")


# Links ------------------------------------------------------------------------


def test_a_link_shows_the_token_focus_ring():
    """DL §3.4 (m1): a plain link (a table's run id, a breadcrumb-less page link) takes the
    token ring, not the UA's. Its selector weighs less than any class (a:where(), 0-0-1),
    so a chip's, a button's or a tab's own rules, base and focus, still win: a chip keeps
    its radius and its offset on focus."""
    rules = [
        (s, d) for s, d in _selector_rules(APP_CSS.read_text()) if s == "a:where(:focus-visible)"
    ]
    assert [d for _, d in rules] == [
        {
            "outline": "2px solid var(--focus-ring)",
            "outline-offset": "2px",
            "border-radius": "var(--radius-sm)",
        }
    ]


# Tabular figures ---------------------------------------------------------------

TABULAR_COMPONENTS = (
    ".badge", ".badge-reason", ".chip-meta", ".page-meta", ".kv-list dd",
    ".table td", ".table th", ".tip", ".pager-text", ".result-summary", ".section-count",
)  # fmt: skip


def tabular_selectors(css: str) -> set[str]:
    """Selectors of every rule in ``css`` that sets tabular figures."""
    return {
        sel
        for selectors, decls in _rules(css)
        if decls.get("font-variant-numeric") == "tabular-nums"
        for sel in selectors
    }


def test_number_bearing_components_use_tabular_figures():
    """Durations, counts and timestamps use tabular figures, but not on body: Inter's
    tnum widens the hyphen too, which spaces out prose and run ids."""
    css = APP_CSS.read_text()
    selectors = tabular_selectors(css)
    assert "body" not in selectors
    assert [c for c in TABULAR_COMPONENTS if c not in selectors] == []
    tabular_rules = [s for s, d in _rules(css) if d.get("font-variant-numeric")]
    assert len(tabular_rules) == 1, tabular_rules  # one shared list, not local rules


# Fields --------------------------------------------------------------------------

_FIELD_TAGS = ("input", "select", "textarea")


def field_violations(css: str) -> list[str]:
    """Every field is on the standard (DL §3.1, §3.3, §3.4; F1 M4, S5, R-F1-6): one base
    rule for input, select and textarea at 32 px with a ``--border-strong`` edge; a 28 px
    ``.field-sm``; hover, disabled, read-only and invalid rules; and a focus that is the
    2 px ``--focus-ring`` outline at 2 px offset, never a shadow, and leaves the border
    alone so an invalid field keeps its danger edge under the ring."""
    rules = _selector_rules(css)
    out = []
    # The base rule may name the three tags in one selector (:where(input, select,
    # textarea)) or across its list (input, select, textarea): read the whole list.
    base = [
        (s, d)
        for s, d in ((", ".join(sels), d) for sels, d in _rules(css))
        if all(t in s for t in _FIELD_TAGS)
        and not any(c in s for c in ".#>~+")
        and not any(p in s for p in (":hover", ":focus", ":disabled", "[readonly]", "[aria-"))
    ]
    if len(base) != 1:
        out.append(f"expected one base field rule for input, select and textarea, got {base}")
    else:
        sel, decls = base[0]
        if "checkbox" not in sel or "radio" not in sel:
            out.append(f"{sel}: the base field rule must leave checkbox and radio alone")
        if decls.get("height") != "var(--control-md)":
            out.append(f"{sel}: height is {decls.get('height')}, not var(--control-md)")
        edge = decls.get("border-color") or decls.get("border", "")
        if "var(--border-strong)" not in edge:
            out.append(f"{sel}: the edge is {edge!r}, not var(--border-strong)")

    def has(pred, what: str, **want: str) -> None:
        found = [d for s, d in rules if pred(s)]
        if not any(all(d.get(k) == v for k, v in want.items()) for d in found):
            out.append(f"no {what} rule with {want}")

    has(
        lambda s: s.endswith(".field-sm"),
        "small field",
        height="var(--control-sm)",
    )
    has(
        lambda s: ":hover" in s and "select" in s,
        "field hover",
        **{"border-color": "var(--text-muted)"},
    )
    has(
        lambda s: ":disabled" in s and "select" in s,
        "disabled field",
        opacity="var(--opacity-disabled)",
    )
    has(
        lambda s: "[readonly]" in s or ":read-only" in s,
        "read-only field",
        background="var(--surface-sunken)",
    )
    has(
        lambda s: '[aria-invalid="true"]' in s,
        "aria-invalid field",
        **{"border-color": "var(--danger-fg)"},
    )
    has(lambda s: ".is-invalid" in s, "invalid form row", **{"border-color": "var(--danger-fg)"})

    ring = {"outline": "2px solid var(--focus-ring)", "outline-offset": "2px"}

    def focuses_a_field(sel: str) -> bool:  # the rule styles the focused field itself
        return sel.endswith((".CodeMirror-focused", "#file-editor:focus-within")) or (
            sel.endswith((":focus", ":focus-visible")) and any(t in sel for t in _FIELD_TAGS)
        )

    field_focus = [(s, d) for s, d in rules if focuses_a_field(s)]
    if not field_focus:
        out.append("no field focus rule")
    for sel, decls in field_focus:
        if "box-shadow" in decls:
            out.append(f"{sel}: a field's focus ring is an outline, not a box-shadow")
        if any(k.startswith("border") for k in decls):
            out.append(f"{sel}: focus must not recolour the edge (an invalid field keeps it)")
        if any(decls.get(k) != v for k, v in ring.items()):
            out.append(f"{sel}: focus is not {ring}")
    return out


def test_every_field_is_on_the_standard_with_its_states():
    assert field_violations(APP_CSS.read_text()) == []


def test_both_code_editors_show_the_focus_ring():
    """The SQL page's CodeMirror and the file page's Monaco are fields (DL §3.4): each rings
    its frame while it holds focus. CodeMirror marks its wrapper .CodeMirror-focused;
    Monaco focuses a textarea deep inside #file-editor, so the frame rings on
    :focus-within. Without it a keyboard user only finds focus by the caret."""
    sels = {s for s, _ in _selector_rules(APP_CSS.read_text())}
    assert ".CodeMirror-focused" in sels
    assert "#file-editor:focus-within" in sels


def test_an_inline_field_box_carries_the_fields_look():
    """A select with its label inside its box (ui.inline_field, M4): the box is the field
    a user sees, so it has the field's edge, height, hover, ring, disabled and invalid
    looks; the select inside draws no edge of its own and no ring of its own (the global
    focus rule leaves it out and it turns the browser's off, so the ring is drawn once, on
    the box)."""
    rules = _rules(APP_CSS.read_text())

    def decls(sel: str) -> dict[str, str]:
        (found,) = [d for sels, d in rules if sel in sels]
        return found

    box = decls(".inline-field")
    assert box["height"] == "var(--control-md)"
    assert box["border"] == "1px solid var(--border-strong)"
    assert box["border-radius"] == "var(--radius-md)"
    assert decls(".inline-field:hover")["border-color"] == "var(--text-muted)"
    ring = decls(".inline-field:has(> select:focus-visible)")
    assert ring["outline"] == "2px solid var(--focus-ring)" and ring["outline-offset"] == "2px"
    (sels,) = [sels for sels, _ in rules if ".inline-field:has(> select:focus-visible)" in sels]
    assert ".inline-field.is-focus" in sels  # the gallery's forced focus is the same rule
    assert decls(".inline-field:has(> select:disabled)")["opacity"] == "var(--opacity-disabled)"
    invalid = decls('.inline-field:has(> select[aria-invalid="true"])')
    assert invalid["border-color"] == "var(--danger-fg)"
    inner = decls(".inline-field > select")
    assert inner["border"] == "0" and inner["height"] == "100%"
    assert inner["outline"] == "none"  # nor the browser's own ring: one ring, on the box
    focus = [s for sels, d in rules for s in sels if s.endswith(":focus-visible") and "select" in s]
    assert focus and all(":not(.inline-field > select)" in s for s in focus), focus


def test_field_check_catches_the_old_form_row_only_fields():
    old = (
        "select, input, textarea { border: 1px solid var(--border); padding: var(--space-2) var(--space-3); }"
        " .form-controls > :is(input, select) { height: var(--control-md); border-color: var(--border-strong); }"
        " .form-controls > :is(input, select, textarea):focus-visible { outline: none;"
        " border-color: var(--focus-ring); box-shadow: var(--shadow-field-focus); }"
        " .form-row.is-invalid .form-controls > :is(input, select, textarea) { border-color: var(--danger-fg); }"
    )
    problems = "\n".join(field_violations(old))
    for expected in (
        "checkbox and radio",
        "not var(--control-md)",
        "not var(--border-strong)",
        "small field",
        "field hover",
        "disabled field",
        "read-only field",
        "aria-invalid field",
        "not a box-shadow",
        "must not recolour",
    ):
        assert expected in problems, (expected, problems)


# Interaction states ------------------------------------------------------------


def pressed_motion_violations(css: str) -> list[str]:
    """Every ``:active`` rule that moves its element: pressed is a colour, never a nudge
    (DL §2.6 "Nothing jumps"; F1 S6)."""
    return [
        f"{sel} {{ {prop}: {decls[prop]} }}"
        for selectors, decls in _rules(css)
        for sel in selectors
        if ":active" in sel
        for prop in ("transform", "translate", "top", "margin-top")
        if prop in decls and decls[prop] not in ("none", "0")
    ]


def test_pressed_never_moves():
    assert pressed_motion_violations(APP_CSS.read_text()) == []


def test_pressed_motion_check_catches_a_nudge():
    css = ".btn:active:not(:disabled) { transform: translateY(var(--press-offset)); }"
    assert pressed_motion_violations(css) == [
        ".btn:active:not(:disabled) { transform: translateY(var(--press-offset)) }"
    ]
    assert (
        pressed_motion_violations(".btn:hover { transform: none; } .x:active { color: red; }") == []
    )


def _overlay(name: str, css: str, theme: str) -> tuple[str, float]:
    """The colour and percentage of an overlay token, ``color-mix(in srgb, var(--x) N%,
    transparent)``, with ``--x`` resolved in ``theme``."""
    raw = {}
    for selector, body in _top_level_blocks(_strip_comments(css)):
        if selector == ':root, [data-theme="light"]' or (
            theme == "dark" and selector == '[data-theme="dark"]'
        ):
            raw.update(_declarations(body))
    m = _MIX.fullmatch(raw[name])
    assert m and m.group(3) == "transparent", raw[name]
    colour = parse_tokens(css)[theme][_VAR.fullmatch(m.group(1)).group(1)]
    return colour, float(m.group(2))


# Where a quiet control's hover overlay lands: a card, a dialog, a well, a hovered row,
# and a banner's tint.
OVERLAY_GROUNDS = (
    "--surface-raised", "--surface-overlay", "--surface-sunken", "--surface-hover",
    *(f"--{t}-tint" for t in TONES),
)  # fmt: skip


def overlay_failures(css: str, minimum: float = 1.1) -> list[str]:
    """Each ground where the hover overlay (and the pressed one) shows by less than
    ``minimum``:1 against the ground itself. Not a WCAG pair: hover is a perceptual cue on
    a control the user is already pointing at, so the language holds it to a visible step
    (F1 M8), not to 3:1."""
    out = []
    for theme_name in ("light", "dark"):
        theme = parse_tokens(css)[theme_name]
        for token in ("--hover-overlay", "--pressed-overlay"):
            colour, percent = _overlay(token, css, theme_name)
            for ground in OVERLAY_GROUNDS:
                ratio = contrast(mix(colour, theme[ground], percent), theme[ground])
                if ratio < minimum:
                    out.append(f"{theme_name}: {token} over {ground}: {ratio:.3f} < {minimum}")
    return out


def test_hover_overlays_show_on_every_ground():
    assert overlay_failures(TOKENS.read_text()) == []


def test_overlay_check_catches_a_faint_overlay():
    css = _nudge(
        TOKENS.read_text(),
        "--hover-overlay: color-mix(in srgb, var(--text) 8%, transparent)",
        "--hover-overlay: color-mix(in srgb, var(--text) 2%, transparent)",
    )
    failures = overlay_failures(css)
    assert failures and all("--hover-overlay" in f for f in failures), failures
    assert any("--surface-sunken" in f for f in failures), failures


def test_pressed_and_phrase_colours_keep_their_contrast():
    """A pressed fill keeps its text at 4.5:1, and so does a solid command button's phrase,
    its ink at --opacity-phrase over the effect fill (R-F1-4)."""
    css = TOKENS.read_text()
    for name, theme in parse_tokens(css).items():
        for ink, fill in (("--on-accent", "--accent-pressed"), ("--on-danger", "--danger-pressed")):
            assert contrast(theme[ink], theme[fill]) >= 4.5, (name, ink, fill)
        opacity = float(theme["--opacity-phrase"]) * 100
        for effect in EFFECTS:
            fill = theme[f"--effect-{effect}"]
            phrase = mix(theme[f"--effect-{effect}-ink"], fill, opacity)
            assert contrast(phrase, fill) >= 4.5, (name, effect, contrast(phrase, fill))


def state_violations(css: str) -> list[str]:
    """The interaction states F1 measured broken (M1, M2, M8, P2, P8), as rules:
    - a tooltip is position: fixed (app.js places it against the window) and opens only
      from the script's classes, never from :hover or :focus, which would show it unplaced;
      hover waits --delay-tip and focus does not;
    - a busy button keeps its label (DL §5.1), with or without an icon: nothing hides a
      .btn-label, and the spinner of a button without an icon sits in the row beside the
      label, not laid over it (a quiet button has no edge, so a lone spinner is all it
      would show);
    - quiet hover is the overlay, not a surface;
    - only rows that do something hover."""
    rules = _selector_rules(css)
    out = []
    positions = {d["position"] for s, d in rules if s == ".tip" and "position" in d}
    if positions != {"fixed"}:
        out.append(f".tip is not position: fixed ({positions})")
    for sel, decls in rules:
        if re.search(r":(hover|focus|focus-visible|focus-within)\b[^,]*\.tip\b", sel) and (
            decls.get("opacity") == "1" or decls.get("visibility") == "visible"
        ):
            out.append(f"{sel}: a tip opened by CSS, not placed by app.js")
    delayed = [s for s, d in rules if d.get("transition-delay") == "var(--delay-tip)"]
    if not delayed or any("tip-focus" in s and ":not(.tip-focus)" not in s for s in delayed):
        out.append(f"hover tips do not wait --delay-tip, or focus ones do: {delayed}")
    for sel, decls in rules:
        if ".btn-label" in sel and (
            decls.get("opacity") == "0" or decls.get("visibility") == "hidden"
        ):
            out.append(f"{sel}: hides a button's label")
        if ".btn-spinner" in sel and decls.get("position") == "absolute":
            out.append(f"{sel}: lays the spinner over the label")
    quiet = [d for s, d in rules if s == '.btn-quiet:hover:not(:disabled, [aria-disabled="true"])']
    if not quiet or "var(--hover-overlay)" not in (
        quiet[0].get("background-color") or quiet[0].get("background", "")
    ):
        out.append("quiet hover is not --hover-overlay")
    # A press is a hover too, so each pressed look must win over its hover look on its
    # own: it comes later (as layout_violations orders the gaps), the hover does not use
    # the background shorthand that resets a pressed overlay's background-image, and
    # neither ties the chosen segment's rule, which would then hold only by its order.
    selectors = [s for s, _ in rules]
    for i, (sel, decls) in enumerate(rules):
        pressed = sel.replace(":hover", ":active")
        if pressed == sel or pressed not in selectors:
            continue
        j = selectors.index(pressed)
        if j < i:
            out.append(f"{pressed}: pressed before hover ({sel}), so a press shows the hover")
        if "background-image" in rules[j][1] and "background" in decls:
            out.append(f"{sel}: the background shorthand resets {pressed}'s background-image")
    unchosen = ':not([aria-pressed="true"], [aria-current="page"])'
    for sel in selectors:
        if (
            sel.startswith(".segmented-item")
            and re.search(r":(hover|active)\b|\.is-(hover|pressed)\b", sel)
            and unchosen not in sel
        ):
            out.append(f"{sel}: ties the chosen segment's rule; add {unchosen}")
    for sel, _decls in rules:
        if (
            sel.startswith(".table")
            and sel.endswith("tr:hover")
            and ":has(" not in sel
            and ".table-hover" not in sel
        ):
            out.append(f"{sel}: every row hovers, not only rows that do something")
    return out


def test_interaction_states_are_on_the_standard():
    assert state_violations(APP_CSS.read_text()) == []


def test_state_check_catches_states_that_hold_only_by_order():
    base = ".tip { position: fixed; } .t.tip-hover:not(.tip-focus) > .tip { transition-delay: var(--delay-tip); }"
    base += ' .btn-quiet:hover:not(:disabled, [aria-disabled="true"]) { background-color: var(--hover-overlay); }'
    assert state_violations(base) == []
    # A busy button without an icon hides its label, or lays its spinner over it.
    hidden = base + " .btn.is-busy:not(.btn-has-icon) .btn-label { opacity: 0; }"
    assert any("hides a button's label" in v for v in state_violations(hidden))
    over = base + " .btn:not(.btn-has-icon) .btn-spinner { position: absolute; inset: 0; }"
    assert any("lays the spinner over the label" in v for v in state_violations(over))
    # Pressed before hover: a press shows the hover look.
    swapped = base + " .b:active { color: red; } .b:hover { color: blue; }"
    assert any("pressed before hover" in v for v in state_violations(swapped))
    # A hover shorthand resets the pressed overlay's background-image.
    reset = base + " .b:hover { background: red; } .b:active { background-image: x; }"
    assert any("shorthand" in v for v in state_violations(reset))
    # The chosen segment ties hover and pressed, so they must not match it.
    tie = base + " .segmented-item:hover { background-color: x; }"
    assert any("chosen" in v for v in state_violations(tie))
    spared = (
        base
        + ' .segmented-item:hover:not([aria-pressed="true"], [aria-current="page"]) { color: x; }'
    )
    assert state_violations(spared) == []


def _px(value: str, tokens: dict[str, str]) -> float:
    """A length in px: a literal ``Npx`` or ``0``, or ``var(--x)`` holding one."""
    m = _VAR.fullmatch(value)
    value = tokens[m.group(1)] if m else value
    return 0.0 if value == "0" else float(value.removesuffix("px"))


def chosen_ring_violations(css: str, tokens_css: str) -> list[str]:
    """The chosen segment's focus ring must clear its accent edge (the box-shadow's spread):
    in light the ring is the accent too, so a ring touching that edge reads as one shape
    with the fill (DL §3.4)."""
    out = []
    for theme_name, tokens in parse_tokens(tokens_css).items():
        rules = _selector_rules(css)
        chosen = [
            d.get("box-shadow")
            for s, d in rules
            if s == '.segmented-item[aria-pressed="true"]' and "box-shadow" in d
        ]
        if not chosen:
            return ["no chosen segment box-shadow"]
        shadow = chosen[0]
        m = _VAR.fullmatch(shadow)
        parts = (tokens[m.group(1)] if m else shadow).split()
        spread = _px(parts[3], tokens)
        rings = [
            d["outline-offset"]
            for s, d in rules
            if s.endswith(":focus-visible") and "aria-pressed" in s and "outline-offset" in d
        ] or [  # no rule of its own: the chosen item takes every item's
            d["outline-offset"]
            for s, d in rules
            if s == ".segmented-item:focus-visible" and "outline-offset" in d
        ]
        if not rings:
            out.append(f"{theme_name}: no focus rule for the chosen segment")
        for ring in rings:
            if _px(ring, tokens) <= spread:
                out.append(
                    f"{theme_name}: chosen focus offset {ring} does not clear the {spread}px edge"
                )
    return out


def test_chosen_segment_ring_clears_its_edge():
    assert chosen_ring_violations(APP_CSS.read_text(), TOKENS.read_text()) == []


def test_chosen_ring_check_catches_a_touching_ring():
    css = (
        '.segmented-item[aria-pressed="true"] { box-shadow: var(--shadow-segment-chosen); }'
        " .segmented-item:focus-visible { outline-offset: 1px; }"
    )
    assert len(chosen_ring_violations(css, TOKENS.read_text())) == 2  # light and dark
    fixed = css + ' .segmented-item[aria-pressed="true"]:focus-visible { outline-offset: 2px; }'
    assert chosen_ring_violations(fixed, TOKENS.read_text()) == []


# Tooltip placement --------------------------------------------------------------

APP_JS = STATIC / "app.js"
_TIP_PX = re.compile(r"""tipPx\(\s*["'](--[\w-]+)["']\s*,\s*(\d+)\s*\)""")


def tip_px_violations(js: str, tokens_css: str) -> list[str]:
    """app.js places tips with the space tokens read as px (``tipPx(name, fallback)``),
    falling back to ``fallback`` if one is not px. Each token it reads must be px in
    both themes, and its fallback the token's value, so the fallback never applies and
    could not differ if it did."""
    calls = _TIP_PX.findall(js)
    if not calls:
        return ["app.js reads no space token through tipPx"]
    out = []
    for theme_name, tokens in parse_tokens(tokens_css).items():
        for name, fallback in calls:
            value = tokens.get(name, "")
            if not re.fullmatch(r"\d+px", value):
                out.append(f"{theme_name}: {name} is {value!r}, not px")
            elif value != f"{fallback}px":
                out.append(f"{theme_name}: tipPx({name}) falls back to {fallback}, not {value}")
    return out


def test_tip_placement_reads_px_space_tokens():
    assert tip_px_violations(APP_JS.read_text(), TOKENS.read_text()) == []


def test_tip_px_check_catches_a_rem_token_and_a_stale_fallback():
    tokens = TOKENS.read_text()
    js = 'tipPx("--space-1", 4); tipPx("--space-2", 8);'
    assert tip_px_violations(js, _nudge(tokens, "--space-1: 4px", "--space-1: 0.25rem"))
    assert tip_px_violations('tipPx("--space-2", 6);', tokens)
    assert tip_px_violations("", tokens)
    assert tip_px_violations(js, tokens) == []


# Layout rhythm and component geometry (F1 M5-M7, S1-S4, S12, P3, P4, P7) ---------

# The root class of each macro in _ui.html: what a page places, so what must carry no
# outer margin of its own (R-F1-8: containers own the gaps).
COMPONENT_ROOTS = frozenset(
    {
        "btn", "command-btn", "tip-host", "effect-legend", "badge", "badge-with-reason",
        "tag", "chip", "icon-tip", "banner", "card", "empty-state", "well", "skeleton",
        "inline-status", "page-header", "section-header", "page-tabs", "segmented",
        "form-grid", "form-row", "kv-list", "pager", "table-wrap", "dialog", "truncate", "toast",
    }
)  # fmt: skip
_CLASS_TOKEN = re.compile(r"\.([\w-]+)")
_COMBINATOR = re.compile(r"[\s>+~]")


def components_section(css: str) -> str:
    """The stylesheet's "Components" section: from the end of its banner comment to the
    gallery's block."""
    start = css.index("*/", css.index("Components: one block per macro")) + 2
    return css[start : css.index("The component gallery (/design")]


def _top_level_words(value: str) -> list[str]:
    """``value`` split on its top-level spaces: ``0 calc(-1 * x)`` is two values."""
    out, depth, cur = [], 0, ""
    for ch in value:
        depth += (ch == "(") - (ch == ")")
        if ch.isspace() and depth == 0:
            if cur:
                out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur] if cur else out


_NAMES_NO_ROOT = re.compile(r":(?:not|has)\((?:[^()]|\([^()]*\))*\)")


def _vertical_margins(decls: dict[str, str]) -> list[str]:
    """The non-zero top or bottom margins a rule sets, as ``prop: value``."""
    out = []
    for prop in ("margin-top", "margin-bottom", "margin-block", "margin-block-start",
                 "margin-block-end"):  # fmt: skip
        if decls.get(prop, "0") != "0":
            out.append(f"{prop}: {decls[prop]}")
    parts = _top_level_words(decls.get("margin", "0"))
    if parts:
        top = parts[0]
        bottom = parts[2] if len(parts) > 2 else top
        if top != "0" or bottom != "0":
            out.append(f"margin: {decls['margin']}")
    return out


def component_margin_violations(css: str) -> list[str]:
    """In the components section, a component's own rule (one compound selector naming a
    root class, no combinator) sets no top or bottom margin: the gap belongs to the
    container it sits in (R-F1-8), never to the component."""
    out = []
    for sel, decls in _selector_rules(components_section(css)):
        # :not(.x) and :has(.x) name no root; :is(.x, .y) and :where(.x) name theirs.
        bare = re.sub(r"\s*,\s*", ",", _NAMES_NO_ROOT.sub("", sel))
        if _COMBINATOR.search(bare.strip()):
            continue
        if COMPONENT_ROOTS & set(_CLASS_TOKEN.findall(bare)):
            out += [f"{sel} {{ {m} }}" for m in _vertical_margins(decls)]
    return out


def test_components_carry_no_outer_margin():
    assert component_margin_violations(APP_CSS.read_text()) == []


def test_component_margin_check_catches_a_margin_and_spares_a_container():
    head = "/* Components: one block per macro */"
    tail = "/* The component gallery (/design) */"
    css = head + " .card { margin: 12px 0; } .banner-title { margin: 0; } " + tail
    assert component_margin_violations(css) == [".card { margin: 12px 0 }"]
    spared = head + " .card { margin: 0; } .stack > .card { margin-top: 16px; } " + tail
    assert component_margin_violations(spared) == []
    assert component_margin_violations(head + " nav.pager { margin-top: 8px; } " + tail)
    # A shorthand splits on its top-level spaces only, so a calc() is one value.
    calc = head + " .chip { margin: 0 calc(-1 * var(--space-1)); } " + tail
    assert component_margin_violations(calc) == []
    # A root class inside :is() or :where() is still the component's own rule.
    hidden = (
        head + " :is(.card, .banner) { margin-top: 8px; } :where(.tag) { margin: 4px 0; } " + tail
    )
    assert component_margin_violations(hidden) == [
        ":is(.card, .banner) { margin-top: 8px }",
        ":where(.tag) { margin: 4px 0 }",
    ]
    assert component_margin_violations(head + " .card:not(.x, .y) { margin: 0; } " + tail) == []


def _decl(rules: list[tuple[str, dict[str, str]]], selector: str, prop: str) -> str | None:
    """The last value ``selector``'s own rules give ``prop`` (a shorthand is not read)."""
    found = [d[prop] for s, d in rules if s == selector and prop in d]
    return found[-1] if found else None


# (selector, property, value): each a line of the language's tables F1 measured off it.
GEOMETRY = (
    # M5: cards on the table (DL 3.3), titles Subheading (DL 3.2), 12 px to content (R-F1-1).
    (".card", "padding", "var(--space-4)"),
    (".card-title", "font-size", "var(--fs-subheading)"),
    (".card-title", "line-height", "var(--lh-subheading)"),
    (".card-title", "margin", "0 0 var(--space-3)"),
    # M6: one text size for every control in a row, and a grid that aligns on its boxes.
    (".btn", "font-size", "var(--fs-small)"),
    (".btn", "line-height", "var(--lh-small)"),
    (".form-row", "align-items", "start"),
    (".form-label", "display", "flex"),
    (".form-label", "align-items", "center"),
    (".form-label", "min-height", "var(--control-md)"),
    # M7: dividers on an overlay are --border (dark --border-subtle is the overlay itself).
    (".dialog-header", "border-bottom", "1px solid var(--border)"),
    (".dialog-footer", "border-top", "1px solid var(--border)"),
    # P7: the band header keeps its 1 px edge, transparent, so both headers are 49 px.
    (".dialog-header.is-band", "border-bottom-color", "transparent"),
    # S3: a header is one height with or without its action.
    (".section-header", "min-height", "var(--control-md)"),
    (".page-title-row", "min-height", "var(--control-md)"),
    # S4: key and value rows are dense rows, their contents centred on the line.
    (".kv-list > dt", "display", "flex"),
    (".kv-list > dd", "display", "flex"),
    (".kv-list > dd", "align-items", "center"),
    (".kv-list > dd", "min-height", "var(--row-dense)"),
    (".kv-list code", "line-height", "var(--lh-small)"),
    # S1: skeletons on their own tokens; text lines on the body's 20 px pitch.
    (".skeleton-text", "gap", "0"),
    (".skeleton-text .skeleton-block", "height", "var(--space-3)"),
    (".skeleton-text .skeleton-block", "margin", "var(--space-1) 0"),
    (".skeleton-rows .skeleton-block", "border-bottom", "1px solid var(--border-subtle)"),
    # P3: the well toolbar's edge shows on the sunken well.
    (".well-toolbar", "border-bottom", "1px solid var(--border)"),
    # P4: the empty state's icon is large and subtle.
    (".empty-state > svg.icon", "width", "var(--icon-lg)"),
    (".empty-state > svg.icon", "stroke-width", "var(--stroke-icon-lg)"),
    (".empty-state > svg.icon", "color", "var(--text-subtle)"),
    # S12: truncation with the full text a tip away; a chip never runs wider than a node.
    (".truncate", "min-width", "0"),
    (".truncate", "overflow", "hidden"),
    (".truncate", "text-overflow", "ellipsis"),
    (".truncate", "white-space", "nowrap"),
    (".truncate-host > .chip", "max-width", "var(--size-node-max)"),
    # A title inside a card's own markup or a dialog block is the card title's (R-F1-10).
    (".block-title", "font-size", "var(--fs-subheading)"),
    (".block-title", "margin", "0 0 var(--space-3)"),
    # R-F1-5: the attention dot centres on its button's corner.
    (".attention-dot", "top", "var(--offset-attention)"),
    (".attention-dot", "right", "var(--offset-attention)"),
    # Options of the component, never a page's restyle of it (ui-refinement.md#page-rules):
    # a button whose label wraps (a file's issue list), a table whose cells hold two lines
    # (the Labs list's name over its path).
    (".btn-wrap", "height", "auto"),
    (".btn-wrap", "white-space", "normal"),
    (".btn-wrap", "text-align", "left"),
    (".btn-wrap.btn-sm", "min-height", "var(--control-sm)"),
    (".table-multiline td", "padding-block", "var(--space-2)"),
)


def geometry_violations(css: str) -> list[str]:
    rules = _selector_rules(css)
    out = []
    for selector, prop, want in GEOMETRY:
        got = _decl(rules, selector, prop)
        if got != want:
            out.append(f"{selector} {{ {prop}: {got} }}, want {want}")
    # One control text size (M6, R-F1-4): nothing sizes a button's text again.
    for sel, decls in rules:
        if re.search(r"\.(btn-sm|command-solid|command-quiet)$", sel) and "font-size" in decls:
            out.append(f"{sel} sets its own font-size ({decls['font-size']})")
    if any(s == ".chip" and "max-width" in d for s, d in rules):
        out.append(".chip caps every chip, so a long untruncated label wraps in its pill")
    skeleton = [d["background"] for s, d in rules if s == ".skeleton-block" and "background" in d]
    if not skeleton or not all(t in skeleton[-1] for t in ("--skeleton)", "--skeleton-sheen")):
        out.append(f".skeleton-block is not drawn in --skeleton and --skeleton-sheen: {skeleton}")
    return out


def test_component_geometry_is_on_the_language_tables():
    assert geometry_violations(APP_CSS.read_text()) == []


def test_geometry_check_catches_the_f1_values():
    old = ".card { padding: var(--space-3) var(--space-4); } .btn { font-size: var(--fs-body); }"
    found = geometry_violations(old)
    assert ".card { padding: var(--space-3) var(--space-4) }, want var(--space-4)" in found
    assert ".btn { font-size: var(--fs-body) }, want var(--fs-small)" in found
    assert any("btn-sm sets" in f for f in geometry_violations(".btn-sm { font-size: 1px; }"))


# R-F1-8's container primitives: the content column, a .stack and a .section stack their
# children 16 apart; a section header has its content 12 below; a section starts 32
# below what precedes it; the page header, and tabs that close it, are 24 above whatever
# follows (DL 4.1 lists the tabs in the header).
FLOW = ":is(main.content, .stack, .section)"
LAYOUT = (
    (f"{FLOW} > * + *", "margin-top", "var(--space-4)"),
    (".stack-sm > * + *", "margin-top", "var(--space-3)"),
    (f"{FLOW} > .section-header + *", "margin-top", "var(--space-3)"),
    (f"{FLOW} > * + :is(.section, .section-header)", "margin-top", "var(--space-6)"),
    (f"{FLOW} > :is(.page-header, .page-tabs) + *", "margin-top", "var(--space-5)"),
)


def layout_violations(css: str) -> list[str]:
    """The primitives exist with their steps, in an order where the more specific gap
    wins (a section after the page header is 24 below it, not 32), and no page rule
    re-adds the gap to a component inside them."""
    rules = _selector_rules(css)
    selectors = [s for s, _ in rules]
    out = []
    for selector, prop, want in LAYOUT:
        got = _decl(rules, selector, prop)
        if got != want:
            out.append(f"{selector} {{ {prop}: {got} }}, want {want}")
    order = [selectors.index(s) if s in selectors else -1 for s, _, _ in LAYOUT]
    if -1 not in order and not order[2] < order[3] < order[4]:
        out.append(f"the section and page header gaps are not in the order that wins: {order}")
    return out


def test_containers_own_the_vertical_rhythm():
    assert layout_violations(APP_CSS.read_text()) == []


def test_layout_check_catches_a_missing_primitive_and_a_wrong_order():
    assert layout_violations("") != []
    ordered = " ".join(f"{s} {{ {p}: {v}; }}" for s, p, v in LAYOUT)
    assert layout_violations(ordered) == []
    swapped = " ".join(f"{s} {{ {p}: {v}; }}" for s, p, v in reversed(LAYOUT))
    assert any("order" in f for f in layout_violations(swapped))


def test_attention_and_icon_sizes():
    """R-F1-5: the attention dot is 12 px, 8 px of it colour inside its 2 px ring. P4:
    the large icon is 24 px, drawn at 1.5 px like the others (1.5 x 24 / 24)."""
    tokens = parse_tokens(TOKENS.read_text())["light"]
    assert tokens["--size-attention"] == "12px"
    # centred on the corner: half the dot outside it, past the button's 1 px edge
    assert tokens["--offset-attention"] == "calc(var(--size-attention) / -2 - 1px)"
    assert tokens["--icon-lg"] == "24px"
    assert float(tokens["--stroke-icon-lg"]) == 1.5 * 24 / 24


def test_skeleton_tokens_show_in_both_themes():
    """S1: a skeleton's block and its sheen differ visibly, and in dark the block is
    lighter than the card it sits on, like every other raised thing."""
    themes = parse_tokens(TOKENS.read_text())
    for name, theme in themes.items():
        assert contrast(theme["--skeleton"], theme["--skeleton-sheen"]) >= 1.1, name
    dark = themes["dark"]
    assert _luminance(dark["--skeleton"]) > _luminance(dark["--surface-raised"])


_FORCED = {":hover": ".is-hover", ":active": ".is-pressed", ":focus-visible": ".is-focus"}
# The interactive components the gallery draws in each state (F1 M9).
_STATEFUL = re.compile(
    r"^(\.btn|\.command-|\.chip|\.tab(?![\w-])|\.topbar-link|\.segmented-item"
    r"|\.breadcrumb a|\.tip-host(?![\w-])"
    r"|:where\((input|\.segmented-item)|\.table(-hover)? tbody tr)"
)


def forced_state_violations(css: str) -> list[str]:
    """Each state rule of an interactive component that the gallery cannot draw: its
    selector list lacks the twin carrying the gallery class (``.btn:hover`` needs
    ``.btn.is-hover`` in the same rule), so a forced state is the real rule, never a look
    of its own (M9)."""
    out = []
    for selectors, _decls in _rules(css):
        for sel in selectors:
            if not _STATEFUL.match(sel):
                continue
            for pseudo, cls in _FORCED.items():
                if pseudo in sel and sel.replace(pseudo, cls) not in selectors:
                    out.append(f"{sel}: no {sel.replace(pseudo, cls)} beside it")
    return out


def test_every_state_can_be_forced_in_the_gallery():
    assert forced_state_violations(APP_CSS.read_text()) == []


def test_forced_state_check_catches_a_missing_twin():
    assert forced_state_violations(".btn:focus-visible { outline: 0; }") == [
        ".btn:focus-visible: no .btn.is-focus beside it"
    ]
    assert forced_state_violations(".tab:hover, .tab.is-hover { color: red; }") == []
    assert forced_state_violations(".table:hover, .card:focus-visible { color: red; }") == []
    assert forced_state_violations(".tip-host:focus-visible { outline: 0; }") == [
        ".tip-host:focus-visible: no .tip-host.is-focus beside it"
    ]
    assert forced_state_violations(".breadcrumb a:hover { color: red; }") == [
        ".breadcrumb a:hover: no .breadcrumb a.is-hover beside it"
    ]
    hit = ":where(input, select):hover { color: red; }"
    assert forced_state_violations(hit) == [
        ":where(input, select):hover: no :where(input, select).is-hover beside it"
    ]


# The editor's themes (scripts/editor-bundle/entry.js) take their colours from the page's
# custom properties at run time: THEME_COLOURS for Monaco's surfaces, TOKEN_COLOURS for the
# YAML tokens. A name missing from a theme block reads as no colour there, and Monaco
# falls back to its own, so each must be defined in both blocks of tokens.css.
ENTRY_JS = ROOT / "scripts" / "editor-bundle" / "entry.js"
_THEME_BLOCKS = {"light": ':root, [data-theme="light"]', "dark": '[data-theme="dark"]'}


def editor_colour_names(js: str) -> list[str]:
    """The custom properties entry.js's THEME_COLOURS and TOKEN_COLOURS name, in order."""
    names: list[str] = []
    for const in ("THEME_COLOURS", "TOKEN_COLOURS"):
        m = re.search(rf"const {const} = \{{(.*?)\}};", js, re.S)
        assert m, f"entry.js has no {const}"
        names += re.findall(r"""["'](--[\w-]+)["']""", m.group(1))
    return names


def undefined_editor_colours(css: str, js: str) -> list[str]:
    """Each ``theme: --name`` the editor reads that the theme's own block does not define."""
    blocks = dict(_top_level_blocks(_strip_comments(css)))
    return [
        f"{theme}: {name}"
        for theme, selector in _THEME_BLOCKS.items()
        for name in dict.fromkeys(editor_colour_names(js))
        if name not in _declarations(blocks[selector])
    ]


def test_editor_colours_are_defined_in_both_themes():
    js = ENTRY_JS.read_text()
    assert len(editor_colour_names(js)) >= 10  # both maps were read
    assert undefined_editor_colours(TOKENS.read_text(), js) == []


def test_editor_colour_check_catches_a_missing_name():
    css, js = TOKENS.read_text(), ENTRY_JS.read_text()
    # A name dropped from the dark block only, and a name no block defines.
    blocks = dict(_top_level_blocks(_strip_comments(css)))
    dark = blocks[_THEME_BLOCKS["dark"]]
    (line,) = [d for d in dark.split(";") if d.strip().startswith("--tok-key:")]
    assert undefined_editor_colours(css.replace(line + ";", ""), js) == ["dark: --tok-key"]
    seeded = js.replace('type: "--tok-key",', 'type: "--tok-key",\n  tag: "--tok-nope",')
    assert undefined_editor_colours(css, seeded) == ["light: --tok-nope", "dark: --tok-nope"]
