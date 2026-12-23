"""The Lucide sprite holds exactly the icons the build script lists, and every icon the
templates and Python mappings name is in it."""

from __future__ import annotations

import importlib.util
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
SPRITE = ROOT / "fabricgym_studio" / "static" / "vendor" / "lucide" / "sprite.svg"
SCRIPT = ROOT / "scripts" / "build_icon_sprite.py"
TEMPLATES = ROOT / "fabricgym_studio" / "templates"

SVG_NS = "{http://www.w3.org/2000/svg}"
# icon("name"), icon('name'), icon='name', icon="name"; not data-icon= or my_icon(.
TEMPLATE_ICON = re.compile(r"""(?<![\w-])icon\s*(?:\(\s*|=\s*)(["'])([^"']+)\1""")

EYE_SVG = """<!-- @license lucide-static v1.61.0 - ISC -->
<svg
  class="lucide lucide-eye"
  xmlns="http://www.w3.org/2000/svg"
  width="24"
  height="24"
  viewBox="0 0 24 24"
  fill="none"
  stroke="currentColor"
  stroke-width="2"
  stroke-linecap="round"
  stroke-linejoin="round"
>
  <path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0" />
  <circle cx="12" cy="12" r="3" />
</svg>
"""


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_icon_sprite", SCRIPT)
    assert spec is not None and spec.loader is not None, SCRIPT
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


def sprite_ids() -> set[str]:
    root = ET.parse(SPRITE).getroot()
    return {s.attrib["id"] for s in root.iter(f"{SVG_NS}symbol")}


def _template_icon_names() -> set[str]:
    names: set[str] = set()
    for path in TEMPLATES.rglob("*.html"):
        names.update(m.group(2) for m in TEMPLATE_ICON.finditer(path.read_text()))
    return names


def _python_icon_names() -> set[str]:
    from fabricgym_studio import ui
    from fabricgym_studio.lab.effects import EFFECTS

    return {icon for icon, _phrase in EFFECTS.values()} | set(ui.TONE_ICONS.values())


def used_icon_names() -> set[str]:
    """Every icon name the templates and the Python icon mappings refer to."""
    return _template_icon_names() | _python_icon_names()


def missing_icons(used: set[str], available: set[str]) -> set[str]:
    return used - available


def test_sprite_holds_exactly_the_script_icons():
    assert sprite_ids() == set(_script().ICONS)


def test_every_used_icon_is_in_the_sprite():
    missing = missing_icons(used_icon_names(), sprite_ids())
    assert not missing, f"icons not in the sprite: {sorted(missing)}"


def test_missing_icon_is_reported(monkeypatch):
    assert missing_icons({"eye", "no-such-icon"}, {"eye"}) == {"no-such-icon"}
    real = _template_icon_names
    monkeypatch.setattr(
        sys.modules[__name__], "_template_icon_names", lambda: real() | {"no-such-icon"}
    )
    with pytest.raises(AssertionError, match="no-such-icon"):
        test_every_used_icon_is_in_the_sprite()


def test_build_sprite_strips_presentation_attributes():
    sprite = _script().build_sprite({"eye": EYE_SVG})
    assert '<symbol id="eye" viewBox="0 0 24 24">' in sprite
    for banned in ("stroke-width", "class=", "<!--"):
        assert banned not in sprite, banned


def test_template_icon_pattern_counts_only_the_macro():
    found = [
        m.group(2)
        for m in TEMPLATE_ICON.finditer(
            """{{ ui.icon("eye") }} {{ ui.button("A", icon='copy') }} data-icon="x" my_icon("y")"""
        )
    ]
    assert found == ["eye", "copy"]


_FILE_KIND_ICON = re.compile(
    r"""(?:\bicon\s*=\s*|["']icon["']\s*:\s*|\#)["']?(file(?:-text)?)["']"""
    r"""|\bicon\s*=\s*["'][\w-]+["']\s+if\b[^\n]*?\belse\s+["'](file(?:-text)?)["']"""
    r"""|\b(?:_svg|icon|icon_tip)\(\s*["'](file(?:-text)?)["']"""
)


_FILE_NODE_MACRO = re.compile(r"\{%-?\s*macro\s+file_node\b.*?\{%-?\s*endmacro\b", re.S)


def _without_file_node(text: str) -> list[str]:
    """The text's lines with the body of _ui.html's file_node macro blanked (the lines
    stay, so the numbers still match): only that macro may draw the file-kind icons."""
    m = _FILE_NODE_MACRO.search(text)
    if m:
        text = text[: m.start()] + re.sub(r"[^\n]", "", m.group()) + text[m.end() :]
    return text.splitlines()


def file_kind_icon_uses(paths: list[Path]) -> list[str]:
    """Every place outside ui.file_node that draws ``file-text`` or ``file`` as an icon: an
    ``icon=`` argument, an ``"icon":`` key, a sprite reference, a conditional icon's
    branch, or the name given to _svg, icon or icon_tip. The route segment ``"file"`` and
    the CSS class ``file-text`` are not icons."""
    out = []
    for path in paths:
        for n, line in enumerate(_without_file_node(path.read_text()), 1):
            for m in _FILE_KIND_ICON.finditer(line):
                out.append(f"{path.name}:{n}: {m.group(1) or m.group(2) or m.group(3)}")
    return out


def test_file_kind_icons_are_the_file_nodes_alone():
    """R-F2-9 (DL 3.6, an icon means one thing): file-text is a written file and file a
    generated one, drawn by ui.file_node only; nothing else borrows them (the Rendering
    Reports panel is chart-column, the file viewer's Raw is code). The rest of _ui.html is
    scanned too: only file_node's body is left out."""
    pkg = Path(__file__).resolve().parents[1] / "fabricgym_studio"
    paths = [*sorted(pkg.rglob("*.py")), *sorted((pkg / "templates").glob("*.html"))]
    assert file_kind_icon_uses(paths) == []


def test_file_kind_icon_scan_catches_each_form(tmp_path):
    f = tmp_path / "t.html"
    f.write_text(
        '{{ ui.link_button("Raw", "/x", icon="file-text") }}\n'
        'TaskView(icon="file")\n'
        '{"icon": "file-text"}\n'
        '<use href="sprite.svg#file"></use>\n'
        'x(icon="file-text" if steps else "eye")\n'
        'x(icon="eye" if steps else "file")\n'
        '<pre class="file-text">\n'
        '_href(lab_id, "file")\n'
        '{{ _svg("file", size="sm") }}\n'
        '{{ ui.icon("file-text") }}\n'
        '{{ ui.icon_tip("file", "Generated", "tip") }}\n'
    )
    assert [u.split(": ")[1] for u in file_kind_icon_uses([f])] == [
        "file-text", "file", "file-text", "file", "file-text", "file", "file", "file-text",
        "file",
    ]  # fmt: skip


def test_file_kind_icon_scan_leaves_out_file_node_body_only(tmp_path):
    f = tmp_path / "_ui.html"
    f.write_text(
        '{% macro chip(x) -%}{{ _svg("file") if x }}{%- endmacro %}\n'
        "{% macro file_node(name) -%}\n"
        '{%- call truncated(name, icon="file-text") %}{% endcall -%}\n'
        "{%- endmacro %}\n"
        '{% macro other() -%}{{ button("Raw", icon="file-text") }}{%- endmacro %}\n'
    )
    assert file_kind_icon_uses([f]) == ["_ui.html:1: file", "_ui.html:5: file-text"]
