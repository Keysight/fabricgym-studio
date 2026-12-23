import hashlib
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
VENDOR = Path(__file__).resolve().parents[1] / "fabricgym_studio" / "static" / "vendor"


def _rows() -> dict[str, str]:
    """Map each file named in a VERSIONS.md table row to its recorded sha256."""
    rows = {}
    for line in (VENDOR / "VERSIONS.md").read_text().splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 4 and len(cells[3]) == 64:
            rows[cells[0]] = cells[3]
    return rows


def test_versions_lists_every_vendored_file():
    rows = _rows()
    files = {
        p.relative_to(VENDOR).as_posix()
        for p in VENDOR.rglob("*")
        if p.is_file() and p.name != "VERSIONS.md"
    }
    assert files
    assert files == set(rows)
    for name in files:
        assert hashlib.sha256((VENDOR / name).read_bytes()).hexdigest() == rows[name], name
