"""Build the vendored Lucide icon sprite from a pinned lucide-static tarball.

Run ``uv run python scripts/build_icon_sprite.py`` (needs network). It downloads the
tarball, checks its sha256, and writes ``static/vendor/lucide/sprite.svg`` (one
``<symbol>`` per name in ``ICONS``) and ``static/vendor/lucide/LICENSE``. To add an
icon: add its Lucide name to ``ICONS``, run this, and update the sprite's sha256 in
``static/vendor/VERSIONS.md``.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import quoteattr

LUCIDE_VERSION = "1.61.0"
TARBALL_URL = f"https://registry.npmjs.org/lucide-static/-/lucide-static-{LUCIDE_VERSION}.tgz"
TARBALL_SHA256 = "62773cd2ee411ad2e37c1973d1e4c4b49f9a6c57da6b5d5d0abca08756ba75f1"

ICONS: tuple[str, ...] = (
    "file-pen",
    "eye",
    "triangle-alert",
    "trash-2",
    "circle-check",
    "circle-alert",
    "circle-x",
    "info",
    "sun",
    "moon",
    "copy",
    "check",
    "x",
    "chevron-down",
    "chevron-up",
    "chevron-left",
    "chevron-right",
    "external-link",
    "download",
    "plus",
    "refresh-cw",
    "search",
    "arrow-up-down",
    "arrow-up",
    "arrow-down",
    "loader-circle",
    "lock",
    "puzzle",
    "wrap-text",
    "arrow-down-to-line",
    "file",
    "file-text",
    "folder",
    "inbox",
    "git-compare",
    "play",
    "chart-column",
    "code",
)

SVG_NS = "http://www.w3.org/2000/svg"
VENDOR = Path(__file__).resolve().parents[1] / "fabricgym_studio" / "static" / "vendor" / "lucide"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _element(el: ET.Element) -> str:
    """Serialise one SVG child element without namespace prefixes."""
    attrs = "".join(f" {_local(k)}={quoteattr(v)}" for k, v in el.attrib.items())
    children = "".join(_element(c) for c in el)
    tag = _local(el.tag)
    return f"<{tag}{attrs}>{children}</{tag}>" if children else f"<{tag}{attrs}/>"


def _symbol(name: str, svg: str) -> str:
    root = ET.fromstring(svg)  # comments are dropped by the default parser
    if _local(root.tag) != "svg":
        raise ValueError(f"{name}: not an <svg> document")
    view_box = root.attrib.get("viewBox", "0 0 24 24")
    body = "".join(_element(c) for c in root)
    return f'<symbol id="{name}" viewBox="{view_box}">{body}</symbol>'


def build_sprite(svgs: dict[str, str]) -> str:
    """Lucide SVG texts (name -> svg) to sprite text, one symbol per line, in dict order.

    The symbols carry no stroke, fill or stroke-width: CSS sets them on ``.icon``.
    """
    lines = [f'<svg xmlns="{SVG_NS}">']
    lines += [_symbol(name, svg) for name, svg in svgs.items()]
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def _header() -> str:
    return (
        f"<!-- Lucide icons (lucide-static {LUCIDE_VERSION}, ISC), "
        "built by scripts/build_icon_sprite.py. Do not edit by hand. -->\n"
    )


def main() -> None:
    with urllib.request.urlopen(TARBALL_URL) as response:
        data: bytes = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != TARBALL_SHA256:
        raise SystemExit(f"sha256 mismatch for {TARBALL_URL}: {digest}")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:

        def read(member: str) -> str:
            f = tar.extractfile(member)
            if f is None:
                raise SystemExit(f"{member} missing from the tarball")
            return f.read().decode("utf-8")

        svgs = {name: read(f"package/icons/{name}.svg") for name in ICONS}
        licence = read("package/LICENSE")
    VENDOR.mkdir(parents=True, exist_ok=True)
    (VENDOR / "sprite.svg").write_text(_header() + build_sprite(svgs))
    (VENDOR / "LICENSE").write_text(licence)
    print(f"wrote {len(svgs)} icons to {VENDOR / 'sprite.svg'}")


if __name__ == "__main__":
    main()
