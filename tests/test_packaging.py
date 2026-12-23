import subprocess
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def wheel_names(tmp_path_factory) -> set[str]:
    out = tmp_path_factory.mktemp("dist")
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(out)], cwd=ROOT, check=True)
    (wheel,) = out.glob("fabricgym_studio-*.whl")
    return set(zipfile.ZipFile(wheel).namelist())


def test_the_wheel_holds_the_templates_and_static_files(wheel_names):
    assert "fabricgym_studio/templates/base.html" in wheel_names
    assert "fabricgym_studio/static/app.js" in wheel_names
    assert any(n.startswith("fabricgym_studio/static/vendor/") for n in wheel_names)


def test_the_wheel_holds_every_template_and_static_file_in_the_tree(wheel_names):
    package = ROOT / "fabricgym_studio"
    on_disk = {
        f"fabricgym_studio/{p.relative_to(package).as_posix()}"
        for sub in ("templates", "static")
        for p in (package / sub).rglob("*")
        if p.is_file()
    }
    assert on_disk
    assert on_disk <= wheel_names


def test_the_wheel_holds_the_render_worker(wheel_names):
    assert "fabricgym_studio/render_worker.py" in wheel_names
