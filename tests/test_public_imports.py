"""The studio and its tests import only public FabricGym API.

The studio is a separate repository. Anything private it or its tests import
would break against a released fabricgym, so this scan keeps them on public
names: no ``fabricgym_results`` and no private ``fabricgym`` name at all (a
subpackage such as ``fabricgym._reporting`` or a module such as
``fabricgym._lazy``) -- whether imported absolutely, relatively, as a private
name from ``fabricgym``, or named in a string (as ``importlib`` or
``monkeypatch`` take it).

It also flags the names of core's own files (a run's manifest, a report's
sidecar, an experiment's record and journal) in a string: reaching them by
name is a guess at core's on-disk layout, so the studio goes through the
public API instead (``RunEntry.manifest_path``, ``rendered_reports``,
``records_fingerprint``), and its tests build fixtures with
``fabricgym.testing``. Docstrings may still mention them.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

SCANNED = [
    *sorted((REPO / "fabricgym_studio").rglob("*.py")),
    *sorted((REPO / "tests").rglob("*.py")),
]

# A private module named in a string. This file spells the patterns out, so
# only its imports are checked, not its strings.
PRIVATE_STRING = re.compile(r"\bfabricgym\._\w+(?:\.\w+)*|\bfabricgym_results(?:\.\w+)*")
# The name of one of core's files in a string: a layout guess.
CORE_FILE = re.compile(
    r"(?<![\w-])(manifest\.json|sidecar\.json|experiment\.yaml|experiment\.jsonl)(?![\w.])"
)
# Core's lab layout in a string: its directory names, the lab list, the discovery cache.
# The description says where a lab's files are; the studio's code never spells it.
CORE_LAB_PATH = re.compile(
    r"(?<![\w-])(specs|sites|bound|deployed|credentials|profiles|platforms|configs|inventories)/"
    r"|labs\.yaml|lab_dirs|\.discovered\b"
)
# The same, for templates and scripts, where ``p.discovered`` (an attribute access, a word
# before the dot) is not the cache directory. A cache file literal such as
# ``s1.discovered.yaml`` (a word before the dot, a word after it) is still caught.
CORE_LAB_PATH_TEXT = re.compile(
    r"(?<![\w-])(specs|sites|bound|deployed|credentials|profiles|platforms|configs|inventories)/"
    r"|labs\.yaml|lab_dirs|(?<!\w)\.discovered\b|(?<=\w)\.discovered(?=\.\w)"
)
# Package strings that only look like layout and are not (path, matched text): none yet.
CORE_LAB_PATH_ALLOWED: set[tuple[Path, str]] = set()


# No public helper writes a report sidecar with a chosen verdict, so the one
# fixture helper that does may name it.
CORE_FILE_ALLOWED = {(REPO / "tests" / "conftest.py", "sidecar.json")}


def _docstrings(tree: ast.AST) -> set[int]:
    """The ids of the string constants that are docstrings."""
    out: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
        ):
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                out.add(id(first.value))
    return out


def _is_private(module: str) -> bool:
    if module == "fabricgym_results" or module.startswith("fabricgym_results."):
        return True
    return module.startswith("fabricgym._")


def _is_private_name(name: str) -> bool:
    """``_x`` is private; a dunder such as ``__version__`` is not."""
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _package(path: Path, root: Path) -> list[str]:
    """The dotted package ``path`` belongs to, as parts, relative to ``root``."""
    try:
        parts = list(path.resolve().relative_to(root.resolve()).with_suffix("").parts)
    except ValueError:
        return []
    # A package's __init__.py belongs to the package itself; a module, to its parent.
    return parts[:-1]


def _absolute(node: ast.ImportFrom, path: Path, root: Path) -> str | None:
    if node.level == 0:
        return node.module
    package = _package(path, root)
    if node.level - 1 > len(package):
        return None
    base = package[: len(package) - (node.level - 1)]
    return ".".join([*base, *([node.module] if node.module else [])]) or None


def private_imports(paths: Iterable[Path], *, root: Path = REPO) -> list[str]:
    """Return ``"<path>:<line>: <name>"`` for every private import, private
    module named in a string, or core file name in a non-docstring string.

    Relative imports are resolved against each file's package under ``root``."""
    found: list[tuple[str, int, str]] = []
    this = Path(__file__).resolve()
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        docstrings = _docstrings(tree)
        for node in ast.walk(tree):
            names: list[str] = []
            if not isinstance(node, (ast.Import, ast.ImportFrom, ast.Constant)):
                continue
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names if _is_private(alias.name)]
            elif isinstance(node, ast.ImportFrom):
                module = _absolute(node, path, root)
                if module is None:
                    continue
                if _is_private(module):
                    names = [module]
                elif module == "fabricgym":
                    names = [
                        f"fabricgym.{alias.name}"
                        for alias in node.names
                        if _is_private_name(alias.name) and _is_private(f"fabricgym.{alias.name}")
                    ]
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and path.resolve() != this
            ):
                names = PRIVATE_STRING.findall(node.value)
                if id(node) not in docstrings:
                    names += [
                        name
                        for name in CORE_FILE.findall(node.value)
                        if (path.resolve(), name) not in CORE_FILE_ALLOWED
                    ]
            found.extend((str(path), node.lineno, name) for name in names)
    return [f"{path}:{line}: {name}" for path, line, name in sorted(found)]


_JINJA_COMMENT = re.compile(r"\{#.*?#\}", re.DOTALL)
_JS_COMMENT = re.compile(r"/\*.*?\*/|(?<!:)//[^\n]*", re.DOTALL)


def _blank(match: re.Match[str]) -> str:
    """The match with its text gone and its newlines kept, so later line numbers hold."""
    return "\n" * match.group(0).count("\n")


def _text_layout_strings(path: Path) -> list[tuple[str, int, str]]:
    """Layout matches in a template or script, outside its comments (Jinja ``{# #}``; JS
    ``//`` and ``/* */``)."""
    text = path.read_text(encoding="utf-8")
    text = _JINJA_COMMENT.sub(_blank, text) if path.suffix == ".html" else text
    text = _JS_COMMENT.sub(_blank, text) if path.suffix == ".js" else text
    return [
        (str(path), number, m.group(0))
        for number, line in enumerate(text.splitlines(), 1)
        for m in CORE_LAB_PATH_TEXT.finditer(line)
        if (path.resolve(), m.group(0)) not in CORE_LAB_PATH_ALLOWED
    ]


def lab_layout_strings(paths: Iterable[Path]) -> list[str]:
    """Return ``"<path>:<line>: <match>"`` for every non-docstring string that
    spells core's lab layout (see ``CORE_LAB_PATH``).

    Python files are scanned by string constant; templates (``.html``) and scripts (``.js``)
    by line, outside their comments."""
    found: list[tuple[str, int, str]] = []
    for path in paths:
        if path.suffix != ".py":
            found.extend(_text_layout_strings(path))
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        docstrings = _docstrings(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstrings
            ):
                found.extend(
                    (str(path), node.lineno, m.group(0))
                    for m in CORE_LAB_PATH.finditer(node.value)
                    if (path.resolve(), m.group(0)) not in CORE_LAB_PATH_ALLOWED
                )
    return [f"{path}:{line}: {text}" for path, line, text in sorted(found)]


def test_studio_code_never_spells_the_lab_layout() -> None:
    package_dir = REPO / "fabricgym_studio"
    package = [
        *sorted(package_dir.rglob("*.py")),
        *sorted((package_dir / "templates").glob("*.html")),
        package_dir / "static" / "lab.js",
    ]
    assert len(package) > 3 and all(p.is_file() for p in package)
    assert lab_layout_strings(package) == []


def test_scan_catches_lab_layout(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text(
        '"""A docstring may mention specs/ and labs.yaml."""\n'
        'A = base / "specs/x.yaml"\n'
        'B = "sites/s1"\n'
        'C = "bound/s1.yaml"\n'
        'D = "deployed/s1.yaml"\n'
        'E = "fabric/credentials/lab1.yaml"\n'
        'F = "profiles/p.yaml"\n'
        'G = "platforms/p.yaml"\n'
        'H = "configs/c.yaml"\n'
        'I = "inventories/i.yaml"\n'
        'J = "labs.yaml"\n'
        'K = "lab_dirs"\n'
        'L = ".discovered"\n'
        'M = "my-specs/ok and metasites/ok and .discovered_ok"\n'
        "def g():\n"
        '    """A function docstring: sites/ too."""\n'
    )
    assert [line.split(": ", 1)[1] for line in lab_layout_strings([f])] == (
        "specs/ sites/ bound/ deployed/ credentials/ profiles/ platforms/ "
        "configs/ inventories/ labs.yaml lab_dirs .discovered"
    ).split()


def test_scan_catches_lab_layout_in_a_template(tmp_path: Path) -> None:
    f = tmp_path / "t.html"
    f.write_text(
        "{# A Jinja comment may mention specs/ and\n   labs.yaml #}\n"
        '<a href="/files/specs/x.yaml">spec</a>\n'
        "<p>{{ lab_dirs }} and my-sites/ok and {{ p.discovered }}</p>\n"
        '<a href="s1.discovered.yaml">cache</a>\n'
    )
    assert lab_layout_strings([f]) == [
        f"{f}:3: specs/",
        f"{f}:4: lab_dirs",
        f"{f}:5: .discovered",
    ]


def test_scan_catches_a_python_literal_with_the_discovery_cache(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text('A = "s1.discovered.yaml"\nB = p.discovered\n')
    assert lab_layout_strings([f]) == [f"{f}:1: .discovered"]


def test_scan_catches_lab_layout_in_a_script(tmp_path: Path) -> None:
    f = tmp_path / "s.js"
    f.write_text(
        "// a comment may mention sites/\n"
        "/* and a block\n   comment: labs.yaml */\n"
        'const a = "bound/s1.yaml";\n'
        'const b = "https://example.test/x"; // trailing credentials/\n'
        "const c = `${base}/profiles/p.yaml`;\n"
    )
    assert lab_layout_strings([f]) == [f"{f}:4: bound/", f"{f}:6: profiles/"]


def test_dashboard_imports_only_public_fabricgym() -> None:
    assert private_imports(SCANNED) == []


def test_scan_catches_a_private_import(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text("def g():\n    from fabricgym._reporting.panels import eligible\n")
    assert private_imports([f]) == [f"{f}:2: fabricgym._reporting.panels"]


def test_scan_catches_a_private_name_from_fabricgym_but_not_a_dunder(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text("from fabricgym import __version__, _reporting, runs\n")
    assert private_imports([f]) == [f"{f}:1: fabricgym._reporting"]


def test_scan_resolves_relative_imports_against_the_package(tmp_path: Path) -> None:
    pkg = tmp_path / "fabricgym_studio"
    pkg.mkdir()
    f = pkg / "m.py"
    f.write_text("from . import render\nfrom .._reporting import panels\nfrom .. import _lazy\n")
    # A relative import resolves against fabricgym_studio: the first stays inside it,
    # and the others climb out of it, so they are not fabricgym names at all.
    assert private_imports([f], root=tmp_path) == []
    g = pkg / "n.py"
    g.write_text("from fabricgym._lazy import x\nimport fabricgym._api_meta\n")
    assert private_imports([g], root=tmp_path) == [
        f"{g}:1: fabricgym._lazy",
        f"{g}:2: fabricgym._api_meta",
    ]


def test_scan_catches_a_private_module_named_in_a_string(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text(
        "import importlib\n"
        'importlib.import_module("fabricgym._lazy")\n'
        'importlib.import_module("fabricgym._reporting.workspace")\n'
        'X = "fabricgym_results.store"\n'
    )
    assert private_imports([f]) == [
        f"{f}:2: fabricgym._lazy",
        f"{f}:3: fabricgym._reporting.workspace",
        f"{f}:4: fabricgym_results.store",
    ]


def test_scan_catches_a_core_file_name_in_a_string(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text(
        '"""A docstring may mention manifest.json."""\n'
        'A = "manifest.json"\n'
        'B = f"{stem}.sidecar.json"\n'
        'C = "experiments/x/experiment.yaml"\n'
        'D = "experiment.jsonl"\n'
        'E = "my_manifest.json"\n'
    )
    assert private_imports([f]) == [
        f"{f}:2: manifest.json",
        f"{f}:3: sidecar.json",
        f"{f}:4: experiment.yaml",
        f"{f}:5: experiment.jsonl",
    ]
