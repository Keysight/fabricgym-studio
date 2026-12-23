import json
import time

import pytest
from fabricgym.runs import TableInfo, runs_dir
from fabricgym.testing import T0_NS, finished_run, write_gauge

from tests.a11y import Node, ancestors, field_label, parse, table_rows
from tests.conftest import live_run

pytestmark = pytest.mark.unit


def _run(base):
    run = finished_run(base, "a")
    write_gauge(
        run,
        {
            "system.gpu.utilization": [(T0_NS, 0.5, {"gpu": "0"})],
            "other.metric": [(T0_NS, 1.0, {})],
        },
    )


# The sidebar's nodes are found by the data-* attributes static/app.js reads (data-schema,
# data-name, data-table); what they show is read as text, names and roles.


def _sidebar(page: str) -> Node:
    return parse(page).find(tag="aside")


def _by_attr(root: Node, tag: str, attr: str, value: str) -> Node:
    (node,) = [n for n in root.find_all(tag=tag) if n.attrs.get(attr) == value]
    return node


def _group(sidebar: Node, schema: str) -> Node:
    return _by_attr(sidebar, "details", "data-schema", schema)


def _picks(root: Node) -> list[str]:
    """The names of the table picks under ``root``."""
    return [n.name for n in root.find_all(role="link") if "data-order" in n.attrs]


def _notes(root: Node) -> list[Node]:
    return root.find_all(role="img", name="Build note")


def test_page_has_the_four_schemas(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    sidebar = _sidebar(make_client().get("/sql").text)
    groups = [n for n in sidebar.find_all(tag="details") if "data-schema" in n.attrs]
    assert [g.attrs["data-schema"] for g in groups] == ["otel", "run", "source", "role"]
    assert "runs" in _picks(_group(sidebar, "run"))
    assert "otel_metrics_gauge" in _picks(_group(sidebar, "otel"))
    assert "runs" not in _picks(_group(sidebar, "otel"))


def test_the_sidebar_search_has_a_name(make_client):
    search = parse(make_client().get("/sql").text).by_id("table-search")
    assert search.attrs["type"] == "search" and search.attrs["aria-label"] == "Search tables"


def _table_node(sidebar: Node, name: str) -> Node:
    """A table's tree node: a <details> for a metrics table, a leaf <div> otherwise."""
    (node,) = [n for n in sidebar.iter() if n.attrs.get("data-name") == name]
    return node


def _table_info(sidebar: Node, name: str) -> Node:
    return _by_attr(sidebar, "template", "data-table", name)


def _pick(node: Node) -> Node:
    (pick,) = [n for n in node.find_all(role="link") if "data-order" in n.attrs]
    return pick


def test_every_table_name_is_a_query_pick_ordered_by_its_time_column(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    sidebar = _sidebar(make_client().get("/sql").text)
    gauge = _pick(_table_node(sidebar, "otel.otel_metrics_gauge"))
    assert gauge.name == "otel_metrics_gauge"
    assert (gauge.attrs["data-table"], gauge.attrs["data-order"]) == (
        "otel.otel_metrics_gauge",
        "TimeUnix",
    )
    logs = _pick(_table_node(sidebar, "otel.otel_logs"))
    assert (logs.attrs["data-table"], logs.attrs["data-order"]) == ("otel.otel_logs", "Timestamp")
    # A table without TimeUnix or Timestamp gets no ORDER BY.
    runs = _pick(_table_node(sidebar, "run.runs"))
    assert (runs.attrs["data-table"], runs.attrs["data-order"]) == ("run.runs", "")


def test_the_tree_stops_at_tables_and_metrics(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    sidebar = _sidebar(make_client().get("/sql").text)
    # A metrics table expands to its metric names only; other tables are leaves.
    gauge = _table_node(sidebar, "otel.otel_metrics_gauge")
    assert gauge.tag == "details" and "MetricName" not in gauge.text
    (names,) = [n for n in gauge.iter() if "hx-get" in n.attrs]
    assert names.attrs["hx-get"].startswith("/partials/metrics/otel_metrics_gauge?")
    assert names.attrs["hx-trigger"] == "toggle from:closest details.schema-table once"
    runs = _table_node(sidebar, "run.runs")
    assert runs.tag == "div" and "run_id" not in runs.text and not runs.find_all(tag="details")
    # Columns and types live in the table's info template, shown on a pick.
    info = _table_info(sidebar, "otel.otel_metrics_gauge")
    assert info.find(tag="summary").text.startswith("otel.otel_metrics_gauge · columns (")
    assert info.find_all(tag="code", text="MetricName")
    assert _table_info(sidebar, "run.runs").find_all(tag="code", text="run_id")


def test_metric_names_show_a_skeleton_until_they_load(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    gauge = _table_node(_sidebar(make_client().get("/sql").text), "otel.otel_metrics_gauge")
    (names,) = [n for n in gauge.iter() if "hx-get" in n.attrs]
    assert [n for n in names.iter() if n.attrs.get("aria-busy") == "true"]
    assert "metrics" not in names.text


def test_a_build_note_is_a_tip_on_the_tree_and_text_in_the_info(make_client):
    client = make_client()
    _stub_describe(
        client, [TableInfo("run", "artifacts", [("x", "String")], note="r1: <b>bad</b>")]
    )
    sidebar = _sidebar(client.get("/sql").text)
    (mark,) = _notes(_table_node(sidebar, "run.artifacts"))
    assert mark.description == "r1: <b>bad</b>"
    assert mark.attrs["tabindex"] == "0"  # the note opens from the keyboard too
    assert _table_info(sidebar, "run.artifacts").find(tag="p", text="r1: <b>bad</b>")


def test_result_is_a_table_of_the_query_columns(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    html = make_client().post("/partials/sql-result", data={"sql": "SELECT 1 AS x"}).text
    page = parse(html)
    assert [r["x"].text for r in table_rows(page.find(role="table"))] == ["1"]
    assert page.find_all(tag="p")[0].text.startswith("1 row · ")  # counts agree in number


def _stub_describe(client, infos):
    client.app.state.service.describe = lambda run_ids=None: infos


def test_sidebar_note_renders_as_escaped_visible_text(make_client):
    client = make_client()
    note = "a: <b>boom</b>"
    _stub_describe(client, [TableInfo("run", "artifacts", [("x", "String")], note=note)])
    page = client.get("/sql").text
    assert "&lt;b&gt;boom&lt;/b&gt;" in page and "<b>boom</b>" not in page
    sidebar = _sidebar(page)
    assert _table_info(sidebar, "run.artifacts").find(tag="p", text=note)
    assert _notes(sidebar)


def test_placeholder_table_without_columns_shows_its_note(make_client):
    client = make_client()
    _stub_describe(client, [TableInfo("source", "demo_broken", [], note="r1: ValueError: bad csv")])
    group = _group(_sidebar(client.get("/sql").text), "source")
    assert "demo_broken" in _picks(group) and "r1: ValueError: bad csv" in group.text


def test_source_table_shows_grain_and_role_units(make_client):
    client = make_client()
    _stub_describe(
        client,
        [
            TableInfo("source", "demo_trials", [("n", "Int64")], grain="per trial"),
            TableInfo(
                "role", "gpu", [("util", "Float64")], units={"util": "%"}, grain="per second"
            ),
        ],
    )
    sidebar = _sidebar(client.get("/sql").text)
    assert "grain: per trial" in _group(sidebar, "source").text
    role = _group(sidebar, "role").text
    assert "grain: per second" in role and "util Float64 · %" in role


def test_metric_names_partial(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    html = make_client().get("/partials/metrics/otel_metrics_gauge").text
    picks = parse(html).find_all(role="link")
    assert sorted(p.name for p in picks) == ["other.metric", "system.gpu.utilization"]
    assert {p.attrs["data-metric"] for p in picks} == {"other.metric", "system.gpu.utilization"}


def test_metric_names_refuses_unknown_tables(make_client):
    assert make_client().get("/partials/metrics/runs; DROP").status_code == 404


def test_api_query_returns_rows(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    body = (
        make_client()
        .post(
            "/api/query",
            json={
                "sql": "SELECT run_id, count() AS n FROM otel.otel_metrics_gauge GROUP BY run_id"
            },
        )
        .json()
    )
    assert body["columns"] == ["run_id", "n"]
    assert body["rows"] == [["a", 2]] and body["truncated"] is False


def test_api_query_rejects_writes_with_the_rule(make_client):
    response = make_client().post("/api/query", json={"sql": "INSERT INTO t VALUES (1)"})
    assert response.status_code == 400 and "SELECT or WITH" in response.json()["detail"]
    assert response.headers["content-type"].startswith("application/json")


@pytest.mark.parametrize("sql", ["", "   ", None, 5])
def test_api_query_empty_sql_is_json_400(make_client, sql):
    response = make_client().post("/api/query", json={"sql": sql})
    assert response.status_code == 400 and "detail" in response.json()


@pytest.mark.parametrize("raw", [b"{not json", b"[1, 2]", b""])
def test_api_query_malformed_body_is_json_400(make_client, raw):
    response = make_client().post(
        "/api/query", content=raw, headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert response.headers["content-type"].startswith("application/json")
    assert "detail" in response.json()


def test_api_query_bad_params_and_runs_are_json_400(make_client):
    client = make_client()
    assert client.post("/api/query", json={"sql": "SELECT 1", "params": [1]}).status_code == 400
    assert client.post("/api/query", json={"sql": "SELECT 1", "runs": "a"}).status_code == 400


def test_csv_errors_are_json(make_client):
    client = make_client()
    rejected = client.get("/api/query.csv", params={"sql": "DROP TABLE x"})
    assert rejected.status_code == 400 and "SELECT or WITH" in rejected.json()["detail"]
    empty = client.get("/api/query.csv", params={"sql": ""})
    assert empty.status_code == 400 and "detail" in empty.json()


def test_result_partial_pages_and_flags_the_cap(make_client, tmp_path):
    client = make_client(row_cap=150)
    html = client.post(
        "/partials/sql-result",
        data={"sql": "SELECT number FROM system.numbers LIMIT 500", "scope": "all"},
    ).text
    page = parse(html)
    (cap,) = page.find_all(role="status")
    assert cap.text == "Row cap hit: showing the first 150 rows."
    pager = page.find(role="navigation", name="Pages")
    assert "Page 1 of 2" in pager.text
    assert "disabled" in pager.find(role="button", name="Previous page").attrs
    nxt = pager.find(role="button", name="Next page")
    assert nxt.attrs["hx-post"] == "/partials/sql-result"
    # It pages the query shown, echoed in the result, not the editor's (RD6).
    assert nxt.attrs["hx-include"] == "#sql-shown" and nxt.attrs["hx-target"] == "#result"
    assert json.loads(nxt.attrs["hx-vals"]) == {"page": 1}
    second = client.post(
        "/partials/sql-result",
        data={"sql": "SELECT number FROM system.numbers LIMIT 500", "scope": "all", "page": 1},
    ).text
    prev = parse(second).find(role="button", name="Previous page")
    assert json.loads(prev.attrs["hx-vals"]) == {"page": 0}


def test_result_partial_shows_errors_verbatim(make_client):
    html = (
        make_client()
        .post("/partials/sql-result", data={"sql": "SELECT nope FROM run.runs", "scope": "all"})
        .text
    )
    (alert,) = parse(html).find_all(role="alert")
    assert "nope" in alert.find(tag="pre").text


def test_result_cells_and_columns_are_escaped(make_client):
    html = (
        make_client()
        .post(
            "/partials/sql-result",
            data={"sql": "SELECT '<i>x</i>' AS \"<u>c</u>\"", "scope": "all"},
        )
        .text
    )
    assert "&lt;i&gt;x&lt;/i&gt;" in html and "&lt;u&gt;c&lt;/u&gt;" in html
    assert "<i>x</i>" not in html and "<u>c</u>" not in html


def test_live_scope(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    live_run(runs_dir(tmp_path), "b")
    html = (
        make_client()
        .post("/partials/sql-result", data={"sql": "SELECT run_id FROM run.runs", "scope": "live"})
        .text
    )
    assert [r["run_id"].text for r in table_rows(parse(html).find(role="table"))] == ["b"]


def test_csv_download(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    response = make_client().get("/api/query.csv", params={"sql": "SELECT run_id FROM run.runs"})
    assert response.headers["content-type"].startswith("text/csv")
    assert response.text.splitlines() == ['"run_id"', '"a"']


def test_panel_prefill_binds_parameters(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    page = make_client().get("/sql?panel=fabricgym.gpu_utilization&runs=a").text
    assert "has([&#39;a&#39;], run_id)" in page and "{run_ids" not in page


def test_prefilled_sql_is_escaped(make_client):
    page = make_client().get("/sql", params={"sql": "</textarea><script>x</script>"}).text
    assert "<script>x</script>" not in page and "&lt;/textarea&gt;" in page


def test_the_query_form_has_run_and_download_controls(make_client):
    page = parse(make_client().get("/sql").text)
    form = page.by_id("sql-form")
    run = form.find(role="button", name="Run")
    assert run.attrs["type"] == "submit"
    assert [k.text for k in form.find_all(tag="kbd")] == ["Ctrl/Cmd", "Enter"]  # its shortcut
    csv = form.find(role="link", name="Download CSV")
    assert csv.attrs["id"] == "csv-link"  # static/app.js sets its href on click
    assert form.find(tag="select").attrs["name"] == "scope"  # read as form.scope


def test_unknown_panel_is_404(make_client):
    assert make_client().get("/sql?panel=nope").status_code == 404


def test_csv_follows_the_scope_selector(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    live_run(runs_dir(tmp_path), "b")
    client = make_client()
    sql = "SELECT run_id FROM run.runs ORDER BY run_id"

    def csv(**params):
        return client.get("/api/query.csv", params={"sql": sql, **params}).text.splitlines()

    assert csv(scope="live") == ['"run_id"', '"b"']
    assert csv(scope="picked", runs="") == ['"run_id"']
    assert csv(scope="picked", runs="a") == ['"run_id"', '"a"']
    assert csv(scope="all", runs="a") == ['"run_id"', '"a"', '"b"']
    assert csv() == ['"run_id"', '"a"', '"b"']


def test_app_js_writes_the_editor_text_into_the_request():
    from pathlib import Path

    import fabricgym_studio as web

    js = (Path(web.__file__).parent / "static" / "app.js").read_text()
    handler = js.split('"htmx:configRequest"', 1)[1].split("});", 1)[0]
    assert "e.detail.parameters.sql = cm.getValue()" in handler
    assert "scope: form.scope.value" in js


def test_app_js_csv_link_sets_its_own_href():
    # #csv-link is a link button: a click's target is its icon or label, so the handler
    # must set the href on currentTarget, or the browser follows "#".
    from pathlib import Path

    import fabricgym_studio as web

    static = Path(web.__file__).parent / "static"
    js = (static / "app.js").read_text()
    start = js.split('getElementById("csv-link").addEventListener("click"', 1)[1]
    handler = start.split("\n  });", 1)[0]
    assert "e.currentTarget.href = " in handler
    for name in ("app.js", "lab.js"):
        assert "e.target.href" not in (static / name).read_text(), name


def test_app_js_sidebar_picks_quote_metric_names_and_show_the_table_info():
    from pathlib import Path

    import fabricgym_studio as web

    js = (Path(web.__file__).parent / "static" / "app.js").read_text()
    handler = js.split("// Sidebar picks", 1)[1].split("\n  });", 1)[0]
    assert 'closest("a.table-pick, a.metric-pick")' in handler
    assert "WHERE MetricName = ${sqlString(pick.dataset.metric)}" in handler
    assert "showTableInfo(table)" in handler


# -- non-finite floats and nested columns ----------------------------------------


def test_api_query_maps_non_finite_floats_to_null(make_client):
    response = make_client().post(
        "/api/query", json={"sql": "SELECT nan AS a, inf AS b, -inf AS c, 1.5 AS d"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["rows"] == [[None, None, None, 1.5]]


def test_api_query_maps_non_finite_floats_inside_arrays(make_client):
    response = make_client().post("/api/query", json={"sql": "SELECT [nan, 2.0] AS a"})
    assert response.status_code == 200, response.text
    assert response.json()["rows"] == [[[None, 2.0]]]


def _csv_rows(text: str) -> list[list[str]]:
    import csv
    import io

    return list(csv.reader(io.StringIO(text)))


def test_csv_writes_a_map_column_as_json(make_client, tmp_path):
    import json

    finished_run(runs_dir(tmp_path), "a", tags={"workload": "w", "hosts": 3})
    response = make_client().get("/api/query.csv", params={"sql": "SELECT * FROM run.runs"})
    assert response.status_code == 200, response.text
    header, row = _csv_rows(response.text)
    assert json.loads(row[header.index("tags")]) == {"workload": "w", "hosts": "3"}


def test_csv_writes_an_array_column_as_json(make_client):
    import json

    response = make_client().get(
        "/api/query.csv", params={"sql": "SELECT [1, 2] AS a, [['x'], []] AS b"}
    )
    assert response.status_code == 200, response.text
    header, row = _csv_rows(response.text)
    assert json.loads(row[0]) == [1, 2] and json.loads(row[1]) == [["x"], []]


def test_csv_of_the_gauge_table_downloads(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    response = make_client().get(
        "/api/query.csv", params={"sql": "SELECT * FROM otel.otel_metrics_gauge"}
    )
    assert response.status_code == 200, response.text
    assert len(_csv_rows(response.text)) == 3  # header + two datapoints


def test_csv_writer_failure_is_json_400(make_client, monkeypatch):
    import pyarrow as pa

    from fabricgym_studio import routes

    def refuse(*args, **kwargs):
        raise pa.ArrowNotImplementedError("unsupported type")

    monkeypatch.setattr(routes.pacsv, "write_csv", refuse)
    response = make_client().get("/api/query.csv", params={"sql": "SELECT 1"})
    assert response.status_code == 400 and "unsupported type" in response.json()["detail"]


# -- the cold sidebar builds nothing ------------------------------------------------


@pytest.fixture
def lazy_client(tmp_path):
    """A client over one finished run with an artifact, a schema'd source providing a
    role, and a source whose builder raises; ``calls`` counts each source's builds.
    (That the workspace builds nothing else lazily is pinned in core's tests.)"""
    import pandas as pd
    from fabricgym.reporting import (
        Column,
        PanelRegistry,
        RoleBinding,
        RoleSpec,
        SourceSpec,
        TableSchema,
    )
    from fabricgym.runs import open_query_service
    from fastapi.testclient import TestClient

    from fabricgym_studio.app import create_app

    finished_run(
        runs_dir(tmp_path),
        "a",
        tags={"workload": "demo"},
        artifacts={"t1_qp": pd.DataFrame({"qp": [7]})},
    )
    calls = {"demo.rates": 0, "demo.broken": 0}

    def rates(loader):
        calls["demo.rates"] += 1
        return pd.DataFrame({"port": ["e1"], "gbps": [1.5]})

    def boom(loader):
        calls["demo.broken"] += 1
        raise RuntimeError("builder exploded")

    link_rates = TableSchema([Column("port", str), Column("gbps", float, unit="Gbit/s")])
    sources = [
        SourceSpec(
            name="demo.rates",
            builder=rates,
            schema=link_rates,
            provides=[RoleBinding("demo.link_rates")],
        ),
        SourceSpec(name="demo.broken", builder=boom),
    ]
    roles = [RoleSpec(name="demo.link_rates", version="1", schema=link_rates)]
    service = open_query_service(tmp_path, sources=sources, roles=roles)
    app = create_app(
        tmp_path, service=service, panel_registry=PanelRegistry(), extra_hosts=("testserver",)
    )
    with TestClient(app) as client:
        yield client, calls


def test_cold_sql_page_lists_lazy_tables_without_building_any(lazy_client):
    client, calls = lazy_client
    sidebar = _sidebar(client.get("/sql").text)
    assert calls == {"demo.rates": 0, "demo.broken": 0}
    source = _group(sidebar, "source")
    assert {"demo_rates", "demo_broken"} <= set(_picks(source))
    assert "gbps Nullable(Float64) · Gbit/s" in source.text
    assert "builder exploded" not in sidebar.text and not _notes(sidebar)
    assert "built on first query" in source.text
    role = _group(sidebar, "role")
    assert "demo_link_rates" in _picks(role) and role.find_all(tag="code", text="port")
    run = _group(sidebar, "run")
    assert "artifacts_qp" in _picks(run) and run.find_all(tag="code", text="qp")


def test_a_query_that_builds_a_raising_source_puts_its_error_in_the_sidebar(lazy_client):
    client, calls = lazy_client
    html = client.post(
        "/partials/sql-result", data={"sql": "SELECT port FROM source.demo_rates"}
    ).text
    assert ">e1<" in html and calls == {"demo.rates": 1, "demo.broken": 0}
    sidebar = _sidebar(client.get("/sql").text)
    assert "builder exploded" not in sidebar.text  # demo_broken is not built yet
    html = client.post(
        "/partials/sql-result", data={"sql": "SELECT * FROM source.demo_broken"}
    ).text
    assert "UNKNOWN_TABLE" in html and calls == {"demo.rates": 1, "demo.broken": 1}
    sidebar = _sidebar(client.get("/sql").text)
    source = _group(sidebar, "source")
    assert "a: SourceBuildError" in source.text and "builder exploded" in source.text
    (mark,) = _notes(source)
    assert "builder exploded" in mark.description


def test_sql_renders_read_each_artifact_header_once(lazy_client, monkeypatch):
    from pathlib import Path

    client, _ = lazy_client
    opened: list[str] = []
    real_open = Path.open

    def counting_open(self, *args, **kwargs):
        if self.suffix == ".csv":
            opened.append(self.name)
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", counting_open)
    for _ in range(2):
        assert "<code>artifacts_qp</code>" in client.get("/sql").text
    assert opened == ["t1_qp.csv"]


def test_the_picked_runs_field_is_wide_enough_for_its_placeholder(make_client):
    """Text never truncates silently (DL 3.2): the field's size (its width in characters)
    holds its whole placeholder, rather than the default 20 that cut it off."""
    page = parse(make_client().get("/sql").text)
    (field,) = [n for n in page.find_all(tag="input") if n.name == "Picked runs"]
    assert int(field.attrs["size"]) >= len(field.attrs["placeholder"])


# -- the wait for a query (ui-refinement.md#other-waits) ---------------------------------


def test_the_result_footer_states_rows_and_time_after_the_table(make_client, tmp_path, monkeypatch):
    from fabricgym_studio import routes

    _run(runs_dir(tmp_path))
    client = make_client()
    # The query's time is the clock's, not this machine's (m2): a slow run reads 0.25 s too.
    monkeypatch.setattr(routes, "time", _Clock(100.0, 100.25))
    html = client.post("/partials/sql-result", data={"sql": "SELECT 1 AS x"}).text
    page = parse(html)
    (footer,) = [p for p in page.find_all(tag="p") if p.text.startswith("1 row · ")]
    assert footer.text == "1 row · 250 ms"  # a query under 1 s, in whole milliseconds (RD5)
    order = list(page.iter())
    assert order.index(page.find(role="table")) < order.index(footer)


def test_the_footer_time_is_the_whole_query_call(make_client, tmp_path, monkeypatch):
    """A table built on first use is built inside the same service.query() call, and the
    result's own elapsed_s leaves that out: a 3 s "Building ..." wait would read "0.001 s".
    The footer measures the whole call. Its clock moves only when the stand-in build
    moves it, so the footer reads the build's time and none of this machine's (m2)."""
    from fabricgym_studio import routes

    _run(runs_dir(tmp_path))
    client = make_client()
    service = client.app.state.service
    real = service.query
    clock = _Stopwatch()

    def slow(*args, **kwargs):
        clock.now += 0.25  # a stand-in for the lazy build, which elapsed_s does not count
        return real(*args, **kwargs)

    monkeypatch.setattr(service, "query", slow)
    monkeypatch.setattr(routes, "time", clock)
    page = parse(client.post("/partials/sql-result", data={"sql": "SELECT 1 AS x"}).text)
    (footer,) = [p for p in page.find_all(tag="p") if p.text.startswith("1 row · ")]
    assert footer.text == "1 row · 250 ms"


class _Stopwatch:
    """``time`` for routes.py, its perf_counter reading ``now``, which only a test moves."""

    def __init__(self) -> None:
        self.now = 100.0

    def perf_counter(self) -> float:
        return self.now

    def __getattr__(self, name: str):
        return getattr(time, name)


def test_a_slow_query_has_a_task_panel_waiting_hidden(make_client):
    """Drawn by the server, shown by static/app.js after 2 s of a query: no record and no
    polling, so it has no progress URL."""
    holder = parse(make_client().get("/sql").text).by_id("sql-task")
    assert holder is not None and "hidden" in holder.attrs
    (panel,) = [n for n in holder.iter() if n.tag == "section"]
    assert "data-progress-url" not in panel.attrs and "data-final-url" not in panel.attrs
    assert panel.attrs["data-state"] == "running"
    title = panel.by_id(panel.attrs["aria-labelledby"])
    assert title.raw_text == "Running Query"
    (bar,) = [n for n in panel.iter() if n.attrs.get("role") == "progressbar"]
    assert "aria-valuenow" not in bar.attrs  # indeterminate: nothing is counted
    (step,) = [n for n in panel.iter() if "data-task-step" in n.attrs]
    assert step.raw_text == "Running the query"
    (elapsed,) = [n for n in panel.iter() if "data-task-elapsed" in n.attrs]
    assert elapsed.raw_text == ""  # app.js ticks it from the request's start


def test_the_result_region_has_a_skeleton_table_to_show(make_client):
    doc = parse(make_client().get("/sql").text)
    template = doc.by_id("sql-skeleton")
    assert template is not None and template.tag == "template"
    (skeleton,) = [n for n in template.iter() if n.attrs.get("aria-busy") == "true"]
    assert len([n for n in skeleton.iter() if n.tag == "span"]) > 1  # rows, not one line


def test_app_js_names_a_table_being_built_and_reuses_the_task_duration():
    from pathlib import Path

    import fabricgym_studio as web

    static = Path(web.__file__).parent / "static"
    app_js = (static / "app.js").read_text()
    task_js = (static / "task.js").read_text()
    assert "window.FabricGymTask" in task_js and "formatDuration" in task_js
    assert "FabricGymTask.formatDuration" in app_js
    assert "function formatDuration" not in app_js  # one wording, task.js's
    assert "[data-pending]" in app_js and "`Building ${" in app_js


def test_tables_built_on_first_use_are_marked_pending(lazy_client):
    client, _calls = lazy_client
    sidebar = _sidebar(client.get("/sql").text)
    assert "data-pending" in _table_node(sidebar, "source.demo_rates").attrs
    assert "data-pending" not in _table_node(sidebar, "run.runs").attrs
    client.post("/partials/sql-result", data={"sql": "SELECT port FROM source.demo_rates"})
    sidebar = _sidebar(client.get("/sql").text)
    assert "data-pending" not in _table_node(sidebar, "source.demo_rates").attrs


# -- the SQL page's layout (ui-refinement.md#results, RD5, RD6) ----------------------------


def _class_list(node: Node) -> list[str]:
    return node.attrs.get("class", "").split()


def _elements(node: Node) -> list[Node]:
    return [c for c in node.children if isinstance(c, Node)]


def _app_css_rules(selector: str) -> list[str]:
    import re
    from pathlib import Path

    import fabricgym_studio as web

    css = (Path(web.__file__).parent / "static" / "app.css").read_text()
    return re.findall(rf"^{re.escape(selector)} \{{([^}}]*)\}}", css, re.M)


def test_the_sidebar_is_a_tables_panel_with_a_sticky_search(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    page = parse(make_client().get("/sql").text)
    (panel,) = [n for n in page.find_all(tag="aside") if n.name == "Tables"]
    assert {"card", "card-flush"} <= set(_class_list(panel))  # a ui.card surface
    assert panel.find(role="heading").text == "Tables"
    search = panel.find(tag="input", name="Search tables")
    assert search.attrs["type"] == "search"
    holder = search.parent
    assert holder.attrs.get("class") == "sql-tables-search"
    # The search leads the panel's scrolling body, the schemas under it, and stays at its
    # top while the tree scrolls beneath it.
    body = holder.parent
    assert body.attrs.get("class") == "sql-tables-body"
    assert _elements(body)[0] is holder
    assert any("data-schema" in n.attrs for n in _elements(body)[1:])
    (sticky,) = _app_css_rules(".sql-tables-search")
    assert "position: sticky" in sticky and "top: 0" in sticky
    (scroll,) = _app_css_rules(".sql-tables-body")
    assert "overflow: auto" in scroll


def test_the_editor_toolbar_has_scope_on_the_left_and_run_on_the_right(make_client):
    page = parse(make_client().get("/sql").text)
    form = page.by_id("sql-form")
    (toolbar,) = [n for n in form.iter() if "toolbar" in _class_list(n)]
    lead, trail = _elements(toolbar)
    assert _class_list(lead) == ["toolbar-lead"] and _class_list(trail) == ["toolbar-trail"]
    # Left: the scope, labelled, and the picked runs.
    scope = lead.find(tag="select")
    assert scope.attrs["name"] == "scope" and field_label(scope) == "Runs"
    (runs,) = [n for n in lead.iter() if n.tag == "input" and n.attrs.get("name") == "runs"]
    assert runs.name == "Picked runs"
    # Right: Download CSV (secondary), then Run (primary), the trail's last control.
    csv = trail.find(role="link", name="Download CSV")
    run = trail.find(role="button", name="Run")
    assert "btn-secondary" in _class_list(csv) and "btn-primary" in _class_list(run)
    controls = [n for n in trail.iter() if n.role in ("link", "button")]
    assert controls == [csv, run]
    # The shortcut is Run's description, not a bare hint beside it.
    assert run.description == "Ctrl/Cmd+Enter"
    hint = page.by_id(run.attrs["aria-describedby"])
    assert [k.text for k in hint.find_all(tag="kbd")] == ["Ctrl/Cmd", "Enter"]
    order = list(page.iter())
    assert order.index(page.by_id("sql-editor")) < order.index(toolbar)  # under the editor


def test_the_result_is_a_dense_table_in_a_card_with_its_footer(make_client, tmp_path):
    _run(runs_dir(tmp_path))
    page = parse(make_client().post("/partials/sql-result", data={"sql": "SELECT 1 AS x"}).text)
    table = page.find(role="table")
    assert "table-dense" in _class_list(table)
    (card,) = [a for a in ancestors(table) if "card" in _class_list(a)]
    assert "card-flush" in _class_list(card)
    (footer,) = [p for p in card.find_all(tag="p") if p.text.startswith("1 row · ")]
    (pager,) = [n for n in card.find_all(role="navigation") if n.name == "Pages"]
    assert footer.parent is pager.parent  # one footer row: rows and time, then the pager


class _Clock:
    """``time`` for routes.py, its perf_counter reading ``ticks`` in turn."""

    def __init__(self, *ticks: float) -> None:
        self._ticks = iter(ticks)

    def perf_counter(self) -> float:
        return next(self._ticks)

    def __getattr__(self, name: str):
        return getattr(time, name)


@pytest.mark.parametrize(("took", "text"), [(0.42, "420 ms"), (2.4, "2 s"), (185.2, "3 min 05 s")])
def test_the_footer_says_how_long_the_query_took_in_words(make_client, monkeypatch, took, text):
    """RD5: whole milliseconds under 1 s, then format_duration's words."""
    from fabricgym_studio import routes

    client = make_client()
    monkeypatch.setattr(routes, "time", _Clock(100.0, 100.0 + took))
    page = parse(client.post("/partials/sql-result", data={"sql": "SELECT 1 AS x"}).text)
    (footer,) = [p for p in page.find_all(tag="p") if p.text.startswith("1 row · ")]
    assert footer.text == f"1 row · {text}"


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "0 ms"),
        (0.0004, "0 ms"),
        (0.42, "420 ms"),
        (0.57, "570 ms"),
        (0.9996, "999 ms"),
        (1.0, "1 s"),
        (2.4, "2 s"),
        (185.2, "3 min 05 s"),
    ],
)
def test_format_query_time(seconds, text):
    from fabricgym_studio.tasks import format_query_time

    assert format_query_time(seconds) == text


def _shown(page: Node) -> dict[str, str]:
    holder = page.by_id("sql-shown")
    return {
        n.attrs["name"]: n.attrs["value"]
        for n in holder.iter()
        if n.tag == "input" and n.attrs.get("type") == "hidden"
    }


def test_the_result_echoes_the_query_it_shows_for_its_pager(make_client, tmp_path):
    """RD6: the pager pages the query shown, so it posts the result's own echo of it, not
    the editor (which the user may have edited since) or the form's scope and runs."""
    _run(runs_dir(tmp_path))
    live_run(runs_dir(tmp_path), "b")
    client = make_client(row_cap=10_000)
    sql = 'SELECT number FROM system.numbers LIMIT 250 -- "quoted" <b>'
    first = parse(
        client.post(
            "/partials/sql-result", data={"sql": sql, "scope": "picked", "runs": "a, b"}
        ).text
    )
    assert _shown(first) == {"sql": sql, "scope": "picked", "runs": "a, b"}
    nxt = first.find(role="button", name="Next page")
    assert nxt.attrs["hx-include"] == "#sql-shown"
    # What Next posts: the echo plus its page, whatever the editor holds by now.
    second = parse(
        client.post(
            "/partials/sql-result", data={**_shown(first), **json.loads(nxt.attrs["hx-vals"])}
        ).text
    )
    assert "Page 2 of 3" in second.find(role="navigation", name="Pages").text
    assert table_rows(second.find(role="table"))[0]["number"].text == "100"
    assert _shown(second) == _shown(first)


def test_a_failed_query_echoes_nothing(make_client):
    page = parse(
        make_client().post("/partials/sql-result", data={"sql": "SELECT nope FROM run.runs"}).text
    )
    assert page.by_id("sql-shown") is None  # no pager to feed


def _sql_block() -> str:
    from pathlib import Path

    import fabricgym_studio as web

    js = (Path(web.__file__).parent / "static" / "app.js").read_text()
    start = js.index("// SQL tab:")
    return js[start : js.index("\n});\n", start)]


def _function(js: str, name: str) -> str:
    """The body of ``const name = (...) => { ... };`` in ``js``."""
    start = js.index(f"const {name} = ")
    return js[start : js.index("\n  };", start)]


def test_app_js_a_query_is_its_sql_scope_and_runs():
    """RD6: the take-over compares the whole query, and the wait records the one sent."""
    block = _sql_block()
    same = _function(block, "sameQuery")
    for part in ("sql", "scope", "runs"):
        assert f"a.{part} === b.{part}" in same, part
    current = _function(block, "editorQuery")
    assert "cm.getValue()" in current and "form.scope.value" in current
    assert "form.runs.value" in current
    take = _function(block, "takeOver")
    assert "sameQuery(query, editorQuery())" in take and "query.xhr.abort()" in take
    # The wait records what the request sent (a pager posts the shown query, not the editor).
    assert "e.detail.requestConfig.parameters" in block
    assert "pendingNamed(sent.sql)" in block
    # ``query`` is built from what was sent, the fields sameQuery reads.
    assert "const q = {\n      ...sent, xhr: e.detail.xhr," in block
    # A newer query aborts an older one still in flight (the pager's, then Run).
    assert "older.xhr.abort()" in block


def test_app_js_enter_or_space_on_run_takes_over_ahead_of_the_busy_swallow():
    """The busy Run's keydown is swallowed on the document in the capture phase
    (swallowBusy); the take-over listens on the window in the capture phase, which runs
    first, so the aborted request has let go of Run when the swallow looks."""
    block = _sql_block()
    start = block.index('window.addEventListener("keydown"')
    listener = block[start : block.index("}, true);", start)]
    assert 'e.key === "Enter"' in listener and 'e.key === " "' in listener
    assert 'e.target.closest("#sql-form [type=submit]")' in listener
    assert "takeOver()" in listener
    # The click listener stays too.
    start = block.index('window.addEventListener("click"')
    click = block[start : block.index("}, true);", start)]
    assert "takeOver()" in click


def test_app_js_ctrl_or_cmd_enter_is_unchanged_and_tab_leaves_the_editor():
    """Ctrl/Cmd+Enter runs. Tab and Shift-Tab are the browser's (``false``: CodeMirror
    leaves them alone), so the editor is no keyboard trap; indenting stays on Ctrl/Cmd-]
    and Ctrl/Cmd-[ from the default keymap."""
    block = _sql_block()
    keys = 'cm.setOption("extraKeys", {\n    "Ctrl-Enter": submit, "Cmd-Enter": submit, Tab: false, "Shift-Tab": false,\n  });'
    assert keys in block
    submit = block[block.index("const submit = ") :].split("\n", 1)[0]
    assert submit.index("takeOver()") < submit.index('htmx.trigger(form, "submit")')
