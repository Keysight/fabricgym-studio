import re
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from fabricgym_studio import file_view
from fabricgym_studio.file_view import (
    FileLinks,
    build_tree,
    highlight_lines,
    human_size,
    kind_of,
    lexer_for,
    parse_trees,
    resolve_link,
    safe_path,
    table_body,
    text_body,
    view_file,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("main.json", "json"),
        ("x.JSONL", "jsonl"),
        ("x.ndjson", "jsonl"),
        ("b.yml", "yaml"),
        ("b.yaml", "yaml"),
        ("t.csv", "table"),
        ("t.tsv", "table"),
        ("t.parquet", "table"),
        ("run.log", "log"),
        ("a.out", "log"),
        ("a.err", "log"),
        ("r.md", "text"),
        ("a.toml", "text"),
        ("s.sh", "text"),
        ("a.py", "text"),
        ("a.xml", "text"),
        ("a.txt", "text"),
        ("a.ini", "text"),
        ("a.cfg", "text"),
        ("r.html", "html"),
        ("r.htm", "html"),
        ("x.bin", "binary"),
        ("x.gz", "binary"),
    ],
)
def test_kind_of_by_extension(tmp_path, name, kind):
    assert kind_of(tmp_path / name) == kind


def test_kind_of_sniffs_extensionless(tmp_path):
    (tmp_path / ".id_counter").write_text("3\n")
    (tmp_path / "blob").write_bytes(b"\x00\x01")
    (tmp_path / "cut").write_bytes(("é" * 5000).encode())
    assert kind_of(tmp_path / ".id_counter") == "text"
    assert kind_of(tmp_path / "blob") == "binary"
    assert kind_of(tmp_path / "cut") == "text"


@pytest.mark.parametrize(
    ("n", "label"),
    [
        (0, "0 B"),
        (512, "512 B"),
        (1536, "1.5 KB"),
        (18 * 1024, "18 KB"),
        (int(1.5 * 1024**2), "1.5 MB"),
    ],
)
def test_human_size(n, label):
    assert human_size(n) == label


def test_safe_path(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_text("x")
    (root / "d").mkdir()
    (tmp_path / "outside.txt").write_text("y")
    (root / "link").symlink_to(tmp_path / "outside.txt")
    assert safe_path(root, "a.txt") == (root / "a.txt").resolve()
    assert safe_path(root, "../outside.txt") is None
    assert safe_path(root, "link") is None
    assert safe_path(root, "d") is None
    assert safe_path(root, "a\x00b") is None


def test_text_body_truncates(tmp_path, monkeypatch):
    monkeypatch.setattr(file_view, "VIEW_TEXT_MAX", 10)
    f = tmp_path / "a.txt"
    f.write_text("line1\nline2\nline3\n")
    body, _ = text_body(f, lexer_name=None, log=False)
    assert body.truncated is True
    assert body.shown_bytes == 10
    assert body.total_bytes == 18
    assert tuple(str(line) for line in body.lines) == ("line1", "line")


def test_invalid_utf8_text_has_notice(tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(b"ok\n\xff\xfe\n")
    body, notices = text_body(f, lexer_name=None, log=False)
    assert any("not valid UTF-8" in n for n in notices)
    assert "�" in body.lines[1]


def test_highlight_escapes_and_classes():
    lines = highlight_lines('{"<k>": 1}', "json")
    assert len(lines) == 1
    assert "&lt;k&gt;" in lines[0]
    assert 'class="tok-' in lines[0]
    assert "<k>" not in lines[0]


def test_highlight_walks_to_the_nearest_known_ancestor_class():
    # Literal.Scalar.Plain is not in STANDARD_TYPES; its grandparent Literal is
    (line,) = highlight_lines("key: value\n", "yaml")
    assert '<span class="tok-l">value</span>' in line


def test_highlight_emits_no_span_for_whitespace():
    (line,) = highlight_lines('{\n  "a": 1\n}'.replace("\n", " "), "json")
    assert "tok-w" not in line
    assert "</span> <span" in line  # the space between tokens is bare text


def test_highlight_multiline_token_splits_per_line():
    lines = highlight_lines('x = """a\nb"""', "python")
    assert len(lines) == 2
    for line in lines:
        assert line.count("<span") == line.count("</span>")


def test_log_levels_marked(tmp_path):
    f = tmp_path / "run.log"
    f.write_text("t ERROR boom\nWARN x\nWARNING y\nINFO z\nDEBUG d\nplain\n")
    body, _ = text_body(f, lexer_name=None, log=True)
    expected = ["lvl-error", "lvl-warn", "lvl-warn", "lvl-info", "lvl-debug"]
    for line, cls in zip(body.lines, expected, strict=False):
        assert f'class="{cls}"' in line
    assert 't <span class="lvl-error">ERROR</span> boom' == str(body.lines[0])
    assert "lvl-" not in body.lines[5]


def test_line_endings_crlf_and_bare_cr(tmp_path):
    for name, log in (("a.log", True), ("a.txt", False)):
        for eol in ("\r\n", "\r"):
            f = tmp_path / name
            f.write_bytes(f"one{eol}ERROR two{eol}three{eol}".encode())
            body, _ = text_body(f, lexer_name=None, log=log)
            assert len(body.lines) == 3, (name, eol)
            assert all("\r" not in str(line) for line in body.lines)


def test_lexer_for(tmp_path):
    assert lexer_for(Path("a.json"), "json") == "json"
    assert lexer_for(Path("a.jsonl"), "jsonl") == "json"
    assert lexer_for(Path("a.yml"), "yaml") == "yaml"
    assert lexer_for(Path("a.py"), "text") == "python"
    assert lexer_for(Path("a.zzzz"), "text") is None
    assert lexer_for(Path("a.log"), "log") is None


RUN_ID = "2026-10-09T14-14-40"


@pytest.fixture
def run_root(tmp_path):
    root = tmp_path / RUN_ID
    (root / "artifacts").mkdir(parents=True)
    (root / "plugins" / "p").mkdir(parents=True)
    for name in ("main.json", "topology.json", "artifacts/x_flow.csv", "plugins/p/req.json"):
        (root / name).write_text("{}")
    (tmp_path / "outside.txt").write_text("x")
    (tmp_path / "outside.json").write_text("{}")
    return root


def make_links() -> FileLinks:
    return FileLinks(
        view=lambda p: f"/v/{p}",
        raw=lambda p: f"/r/{p}",
        download=lambda p: f"/d/{p}",
        root_label="root",
        root_href="/",
    )


@pytest.mark.parametrize(
    ("current", "value", "expected"),
    [
        ("main.json", "topology.json", "topology.json"),
        ("main.json", "artifacts/x_flow.csv", "artifacts/x_flow.csv"),
        ("plugins/p/req.json", "req.json", "plugins/p/req.json"),
        ("main.json", f"/data/host/results/runs/{RUN_ID}/topology.json", "topology.json"),
        ("main.json", f"/x/{RUN_ID}/a/{RUN_ID}/topology.json", "topology.json"),
        ("main.json", "artifacts", None),
        ("main.json", "..", None),
        ("main.json", "../outside.txt", None),
        ("main.json", "/etc/passwd", None),
        ("main.json", f"/data/{RUN_ID}/missing.json", None),
        ("main.json", "", None),
        ("main.json", "a" * 5000, None),
        ("main.json", "topology.json\n", None),
        ("main.json", "topology.json\x00", None),
    ],
)
def test_resolve_link_cases(run_root, current, value, expected):
    assert resolve_link(run_root, current, value) == expected


def test_tree_resolves_the_root_once_per_parse(run_root, monkeypatch):
    calls = []
    real = Path.resolve

    def spy(self, *a, **kw):
        if self == run_root:
            calls.append(self)
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "resolve", spy)
    value = ["topology.json", "nope", "/x/" + RUN_ID + "/main.json"] * 5
    tree = build_tree(value, root=run_root, current="main.json", links=make_links())
    assert tree.children[0].href == "/v/topology.json"
    assert len(calls) == 1


def test_links_never_leave_root(run_root):
    (run_root / "link.json").symlink_to("../outside.json")
    assert resolve_link(run_root, "main.json", "link.json") is None


def test_tree_shapes_and_open_rule(run_root):
    tree = build_tree(
        {"a": {"b": {"c": list(range(9)), "d": [1, 2]}}},
        root=run_root,
        current="main.json",
        links=make_links(),
    )
    assert tree.kind == "object" and tree.open
    a = tree.children[0]
    assert a.key == "a" and a.open
    b = a.children[0]
    assert b.open
    c, d = b.children
    assert not c.open
    assert d.open
    kwargs = {"root": run_root, "current": "main.json", "links": make_links()}
    for value, kind, text in [
        ("x", "string", '"x"'),
        (1.5, "number", "1.5"),
        (True, "bool", "true"),
        (None, "null", "null"),
    ]:
        node = build_tree(value, **kwargs)
        assert (node.kind, node.text) == (kind, text)


def test_tree_links_string_values_not_keys(run_root):
    links = make_links()
    tree = build_tree(
        {"topology.json": "topology.json", "note": "nothing here"},
        root=run_root,
        current="main.json",
        links=links,
    )
    linked, plain = tree.children
    assert linked.key == "topology.json"
    assert linked.href == links.view("topology.json")
    assert linked.title is not None and linked.title.endswith("topology.json")
    assert plain.href is None


def test_parse_trees_json_jsonl_yaml(tmp_path):
    links = make_links()
    (tmp_path / "a.json").write_text('{"a": 1}')
    (tmp_path / "b.jsonl").write_text('{"a":1}\n\n[2]\n')
    (tmp_path / "c.yaml").write_text("a: 1\n---\nb: 2\n")
    (tmp_path / "d.yaml").write_text("a: 1\n")

    def labels(name, kind):
        trees, notices = parse_trees(tmp_path / name, name, kind, links, tmp_path)
        assert notices == []
        return tuple(label for label, _ in trees)

    assert labels("a.json", "json") == (None,)
    assert labels("b.jsonl", "jsonl") == ("line 1", "line 3")
    assert labels("c.yaml", "yaml") == ("document 1", "document 2")
    assert labels("d.yaml", "yaml") == (None,)


def test_parse_failures_give_notices(tmp_path, monkeypatch):
    links = make_links()

    def parse(name, kind, content):
        (tmp_path / name).write_text(content)
        return parse_trees(tmp_path / name, name, kind, links, tmp_path)

    trees, notices = parse("a.json", "json", '{"a":')
    assert trees == () and len(notices) == 1
    assert notices[0].startswith("Not valid JSON") and "line 1" in notices[0]
    trees, notices = parse("b.jsonl", "jsonl", '{"a":1}\n{bad\n')
    assert trees == () and notices[0].startswith("Line 2 is not valid JSON")
    trees, notices = parse("c.yaml", "yaml", "a: [")
    assert trees == () and notices[0].startswith("Not valid YAML")
    assert "\n" not in notices[0]
    monkeypatch.setattr(file_view, "VIEW_PARSE_MAX", 4)
    trees, notices = parse("d.json", "json", '{"a": 1}')
    assert trees == () and notices[0].startswith("Too large to show as a tree")


def test_json_with_invalid_utf8_falls_back(tmp_path):
    f = tmp_path / "x.json"
    f.write_bytes(b'{"a": "\xff"}')
    assert parse_trees(f, "x.json", "json", make_links(), tmp_path) == ((), ["Not valid UTF-8"])


@pytest.mark.parametrize("name", ["x.json", "x.jsonl", "x.yaml"])
def test_invalid_utf8_tree_file_shows_one_notice(tmp_path, name):
    (tmp_path / name).write_bytes(b'{"a": "\xff"}\n')
    view = view_file(tmp_path, name, make_links())
    assert len(view.notices) == 1
    assert "not valid UTF-8" in view.notices[0]
    assert "�" in view.text.lines[0]


def test_node_cap_falls_back_to_text(tmp_path, monkeypatch):
    monkeypatch.setattr(file_view, "VIEW_NODE_MAX", 10)
    f = tmp_path / "x.json"
    f.write_text(str(list(range(50))))
    assert parse_trees(f, "x.json", "json", make_links(), tmp_path) == (
        (),
        ["Too many items to show as a tree"],
    )


def test_yaml_alias_bomb_falls_back(tmp_path):
    f = tmp_path / "bomb.yaml"
    leaves = ", ".join(["x"] * 10)
    lines = [f"a: &a [{leaves}]"]
    for name, prev in (("b", "a"), ("c", "b"), ("d", "c")):
        lines.append(f"{name}: &{name} [{', '.join([f'*{prev}'] * 10)}]")
    lines.append(f"e: [{', '.join(['*d'] * 10)}]")
    f.write_text("\n".join(lines) + "\n")
    start = time.monotonic()
    result = parse_trees(f, "bomb.yaml", "yaml", make_links(), tmp_path)
    assert result == ((), ["Too many items to show as a tree"])
    assert time.monotonic() - start < 5.0


def test_yaml_non_json_scalars_become_strings(tmp_path):
    f = tmp_path / "d.yaml"
    f.write_text("when: 2026-10-26\nat: 2026-10-26 10:00:00\nn: 3\n")
    ((_, tree),), _ = parse_trees(f, "d.yaml", "yaml", make_links(), tmp_path)
    kinds = {c.key: (c.kind, c.text) for c in tree.children}
    assert kinds["when"] == ("string", '"2026-10-26"')
    assert kinds["at"][0] == "string"
    assert kinds["n"] == ("number", "3")


def test_huge_integer_literal_gives_notice(tmp_path):
    big = "1" + "0" * 5000
    links = make_links()
    cases = [
        ("x.json", "json", f"[{big}]", "Not valid JSON: integer too large"),
        ("x.jsonl", "jsonl", f"1\n[{big}]\n", "Line 2 is not valid JSON: integer too large"),
    ]
    for name, kind, content, notice in cases:
        f = tmp_path / name
        f.write_text(content)
        assert parse_trees(f, name, kind, links, tmp_path) == ((), [notice])
    f = tmp_path / "x.yaml"
    f.write_text(f"a: {big}\n")
    trees, notices = parse_trees(f, "x.yaml", "yaml", links, tmp_path)
    assert trees == () and notices[0].startswith("Not valid YAML")


def _parquet(path: Path, n: int) -> None:
    pq.write_table(pa.table({"metric": [f"m{i}" for i in range(n)], "value": list(range(n))}), path)


def test_table_body_parquet_csv_tsv(tmp_path, monkeypatch):
    _parquet(tmp_path / "t.parquet", 3)
    body = table_body(tmp_path / "t.parquet")
    assert body.total_rows == 3
    assert ("metric", "string") in body.columns
    assert body.rows[0] == ("m0", "0")

    (tmp_path / "t.csv").write_text("a,b\n1,\n")
    csv_body = table_body(tmp_path / "t.csv")
    assert csv_body.total_rows is None
    assert csv_body.rows == (("1", ""),)

    (tmp_path / "t.tsv").write_text("a\tb\n1\t2\n")
    tsv = table_body(tmp_path / "t.tsv")
    assert [name for name, _ in tsv.columns] == ["a", "b"]
    assert tsv.rows == (("1", "2"),)

    _parquet(tmp_path / "five.parquet", 5)
    monkeypatch.setattr(file_view, "PREVIEW_ROWS", 2)
    capped = table_body(tmp_path / "five.parquet")
    assert len(capped.rows) == 2
    assert capped.total_rows == 5


def test_table_body_keeps_duplicate_column_names(tmp_path):
    (tmp_path / "d.csv").write_text("a,b,a\n1,2,3\n,5,6\n")
    csv_body = table_body(tmp_path / "d.csv")
    assert [name for name, _ in csv_body.columns] == ["a", "b", "a"]
    assert csv_body.rows == (("1", "2", "3"), ("", "5", "6"))
    table = pa.Table.from_arrays(
        [pa.array([1]), pa.array([2]), pa.array([3])], names=["a", "b", "a"]
    )
    pq.write_table(table, tmp_path / "d.parquet")
    assert table_body(tmp_path / "d.parquet").rows == (("1", "2", "3"),)


def test_view_file_kinds(tmp_path):
    root = tmp_path / "r"
    (root / "plugins" / "p").mkdir(parents=True)
    (root / "plugins/p/req.json").write_text('{"a": 1}')
    (root / "l.jsonl").write_text('{"a": 1}\n')
    (root / "c.yaml").write_text("a: 1\n")
    (root / "t.csv").write_text("a\n1\n")
    _parquet(root / "t.parquet", 2)
    (root / "run.log").write_text("INFO hi\n")
    (root / "n.txt").write_text("hi\n")
    (root / "p.html").write_text("<p>x</p>")
    (root / "b.bin").write_bytes(b"\x00\x01")
    links = make_links()
    expected = {
        "plugins/p/req.json": ("trees", True),
        "l.jsonl": ("trees", True),
        "c.yaml": ("trees", True),
        "t.csv": ("table", False),
        "t.parquet": ("table", False),
        "run.log": ("text", False),
        "n.txt": ("text", False),
        "p.html": (None, False),
        "b.bin": (None, False),
    }
    for rel, (attr, switch) in expected.items():
        fv = view_file(root, rel, links)
        assert fv.can_switch is switch, rel
        for name in ("trees", "text", "table"):
            assert bool(getattr(fv, name)) is (name == attr), (rel, name)
        assert fv.notices == (), rel
    fv = view_file(root, "plugins/p/req.json", links)
    assert fv.crumbs == (("root", "/"), ("plugins", None), ("p", None), ("req.json", None))


def test_view_file_text_view_pretty_prints_json(tmp_path):
    (tmp_path / "m.json").write_text('{"a":{"b":1}}')
    fv = view_file(tmp_path, "m.json", make_links(), view="text")
    assert fv.view == "text" and fv.trees == ()
    assert fv.text is not None and len(fv.text.lines) == 5
    plain = [re.sub(r"<[^>]+>", "", line).replace("&#34;", '"') for line in fv.text.lines]
    assert plain == ["{", '  "a": {', '    "b": 1', "  }", "}"]


def test_view_file_bad_tree_falls_back_to_text(tmp_path):
    (tmp_path / "m.json").write_text("{not json")
    fv = view_file(tmp_path, "m.json", make_links())
    assert fv.notices and fv.text is not None and fv.trees == ()
    assert fv.view == "tree"


def test_view_file_empty_jsonl_shows_text(tmp_path):
    (tmp_path / "e.jsonl").write_text("")
    fv = view_file(tmp_path, "e.jsonl", make_links())
    assert fv.trees == () and fv.text is not None and fv.notices == ()


def test_view_file_bad_table_gives_notice(tmp_path):
    (tmp_path / "bad.parquet").write_bytes(b"not parquet")
    fv = view_file(tmp_path, "bad.parquet", make_links())
    assert fv.table is None
    assert fv.notices and fv.notices[0].startswith("Cannot read this table: ")


def test_view_file_missing_raises(tmp_path):
    (tmp_path.parent / "x").write_text("x")
    for rel in ("nope.json", "../x"):
        with pytest.raises(FileNotFoundError):
            view_file(tmp_path, rel, make_links())


@pytest.mark.parametrize(
    ("name", "reader"),
    [
        ("m.json", "parse_trees"),
        ("m.yaml", "parse_trees"),
        ("m.jsonl", "parse_trees"),
        ("n.txt", "text_body"),
        ("run.log", "text_body"),
        ("t.csv", "table_body"),
    ],
)
def test_view_file_vanishing_file_raises(tmp_path, monkeypatch, name, reader):
    (tmp_path / name).write_text("a,b\n1,2\n" if name == "t.csv" else "{}\n")

    def unreadable(*args, **kwargs):  # not a FileNotFoundError: only the wrapper converts it
        raise PermissionError(13, "denied")

    # stat succeeds (the file exists); only the named read point fails
    monkeypatch.setattr(file_view, reader, unreadable)
    with pytest.raises(FileNotFoundError) as exc:
        view_file(tmp_path, name, make_links())
    assert isinstance(exc.value.__cause__, PermissionError)


def test_view_file_stat_failure_raises(tmp_path, monkeypatch):
    (tmp_path / "n.txt").write_text("x")
    real = file_view.safe_path

    class Unstatable(type(tmp_path)):
        def stat(self, **kwargs):
            raise OSError(5, "I/O error")

    monkeypatch.setattr(file_view, "safe_path", lambda r, rel: Unstatable(real(r, rel)))
    with pytest.raises(FileNotFoundError) as exc:
        view_file(tmp_path, "n.txt", make_links())
    assert type(exc.value.__cause__) is OSError


def test_file_view_template_sizes_use_human_size(make_client, tmp_path):
    env = make_client().app.state.templates.env
    (tmp_path / "b.bin").write_bytes(b"\x00" * (18 * 1024))
    fv = view_file(tmp_path, "b.bin", make_links())
    html = env.get_template("_file_view.html").render(fv=fv)
    assert "18 KB" in html and "KiB" not in html
    (tmp_path / "big.txt").write_text("x" * (file_view.VIEW_TEXT_MAX + 10))
    html = env.get_template("_file_view.html").render(
        fv=view_file(tmp_path, "big.txt", make_links())
    )
    assert "1.0 MB" in html


def test_tree_escapes_keys_and_values(make_client):
    client = make_client()
    env = client.app.state.templates.env
    node = build_tree(
        {"<script>k</script>": "<b>v</b>", "n": 1},
        root=Path("/nonexistent"),
        current="x.json",
        links=make_links(),
    )
    html = env.get_template("_tree.html").module.tree(node)
    assert "<script>" not in html and "<b>" not in html
    assert "&lt;script&gt;k&lt;/script&gt;" in html and "&lt;b&gt;v&lt;/b&gt;" in html
    assert "{ 2 keys }" in html


def test_the_viewer_toolbar(make_client, tmp_path):
    """ui-refinement.md#file-page: Tree and Text a segmented control of links, the size as
    meta text, then Expand All, Collapse All, Raw and Download, quiet and right-aligned."""
    from tests.a11y import parse

    env = make_client().app.state.templates.env
    (tmp_path / "a.json").write_text('{"k": {"n": 1}}')
    fv = view_file(tmp_path, "a.json", make_links())
    doc = parse(env.get_template("_file_view.html").render(fv=fv))
    views = doc.find(role="group", name="File view")
    tree, text = views.find_all(role="link")
    assert (tree.name, text.name) == ("Tree", "Text")
    assert tree.attrs.get("aria-current") == "page" and "aria-current" not in text.attrs
    expand = doc.find(role="button", name="Expand All")
    collapse = doc.find(role="button", name="Collapse All")
    raw = doc.find(role="link", name="Raw")
    download = doc.find(role="link", name="Download")
    assert expand.attrs["data-tree-toggle"] == "open"
    assert collapse.attrs["data-tree-toggle"] == "close"
    end = expand.parent
    assert collapse.parent is end and raw.parent is end and download.parent is end
    assert end.attrs.get("data-toolbar-end") == ""  # pushed right
    for control in (expand, collapse, raw, download):
        assert "btn-quiet" in control.attrs["class"].split()
    toolbar = views.parent
    assert end.parent is toolbar
    (size,) = [n for n in toolbar.children if not isinstance(n, str) and "data-size" in n.attrs]
    assert size.text == "15 B" and "muted" in size.attrs["class"].split()
    kids = [n for n in toolbar.children if not isinstance(n, str)]
    assert kids.index(views) < kids.index(size) < kids.index(end)
