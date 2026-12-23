import re
from urllib.parse import parse_qs, urlparse

import pytest
from fabricgym.reporting import Panel, Requires
from fabricgym.runs import runs_dir
from fabricgym.testing import T0_NS, finished_run, write_gauge

from tests.a11y import Node, field_label, parse, table_rows
from tests.conftest import installed_reports, live_run, manifest_path, patch_manifest

pytestmark = pytest.mark.unit


def _rows(html: str) -> dict[str, dict[str, Node]]:
    """The runs table's rows by run id, each {column header: cell}."""
    table = parse(html).find(role="table")
    return {row["Run"].find(role="link").name: row for row in table_rows(table)}


def _compare_button(page: Node) -> Node:
    return page.find(role="button", name="Compare Runs")


def test_empty_tree(make_client, tmp_path):
    client = make_client()
    page = client.get("/")
    assert page.status_code == 200
    assert 'id="filters"' in page.text and 'id="runs"' in page.text
    assert parse(page.text).find(role="heading", name="Test Runs").tag == "h1"
    partial = client.get("/partials/runs")
    assert partial.status_code == 200
    assert parse(partial.text).find(tag="p", text="No runs under this results directory yet.")


def test_compare_button_is_disabled_until_runs_are_picked(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r")
    page = parse(make_client().get("/").text)
    button = _compare_button(page)
    assert "disabled" in button.attrs and button.attrs["type"] == "submit"
    assert button.attrs["id"] == "compare-btn"  # static/app.js enables it
    # The reason is the hint beside it, so enabling it leaves no second tab stop.
    assert button.description == "Pick two or more runs to compare"
    assert "tabindex" not in button.parent.attrs
    # Its label is the one static/app.js counts ("Compare 3 Runs").
    (label,) = [n for n in button.iter() if n.attrs.get("class") == "btn-label"]
    assert label.text == "Compare Runs"
    # It sits in the toolbar, outside the form that holds the picks, and submits that form.
    form = page.by_id(button.attrs["form"])
    assert form.tag == "form" and form.attrs["action"] == "/compare"
    inside = list(form.iter())
    assert page.by_id("runs") in inside and button not in inside


def test_app_js_keys_the_focus_kept_across_a_swap_by_its_container():
    """A swap of #runs puts focus back where it was (Review Focus 1): a row's control by its
    run and its place in that row, a pager button by its label, never by an index across
    the whole list, whose rows hold different numbers of controls (a plugins mark, chips).
    A pager button gone or disabled falls to the other one, then to the first pick."""
    from pathlib import Path

    import fabricgym_studio as web

    js = (Path(web.__file__).parent / "static" / "app.js").read_text()
    before = js.split('document.addEventListener("htmx:beforeSwap"', 1)[1].split("\n});", 1)[0]
    assert 'const holder = focused.closest("tr, nav.pager");' in before
    assert 'kind: "pager", label: focused.getAttribute("aria-label")' in before
    assert 'kind: "row", run: pick.value, index: runsControls(holder).indexOf(focused)' in before
    assert "runsControls(target)" not in js  # no index across the whole list
    restore = js.split("function runsFocusTarget(target, focus) {", 1)[1].split("\n}\n", 1)[0]
    assert (
        'const order = [focus.label, focus.label === "Next page" ? "Previous page" : "Next page"];'
        in restore
    )
    assert "(b) => b && !b.disabled" in restore
    assert 'target.querySelector("input.run-pick")' in restore


def test_toolbar_has_the_three_filters_with_visible_labels(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r", tags={"workload": "kaidcb", "fabric": "clos"})
    page = parse(make_client().get("/").text)
    filters = page.by_id("filters")
    selects = [n for n in filters.iter() if n.tag == "select"]
    assert [field_label(s) for s in selects] == ["State", "Workload", "Fabric"]
    for select in selects:
        # The label is shown in the field's box (ui.inline_field), not only an aria-label.
        assert "aria-label" not in select.attrs
        assert select.parent.tag == "label"
        assert select.parent.attrs["class"].split() == ["inline-field"]
    assert filters.attrs["hx-trigger"] == "change"  # the filters still apply on change
    # One toolbar: the filters on the left, Compare in its right-hand group.
    lead = filters.parent
    assert lead.attrs["class"] == "toolbar-lead"
    toolbar = lead.parent
    assert toolbar.attrs["class"].split()[0] == "toolbar"
    assert [c for c in toolbar.children if isinstance(c, Node)][0] is lead
    (trail,) = [c for c in toolbar.children if isinstance(c, Node)][1:]
    assert trail.attrs["class"] == "toolbar-trail"
    assert _compare_button(page) in list(trail.iter())


def test_app_js_counts_the_whole_selection_on_the_compare_button():
    from pathlib import Path

    import fabricgym_studio as web

    js = (Path(web.__file__).parent / "static" / "app.js").read_text()
    sync = js.split("function syncCompareButton() {", 1)[1].split("\n}\n", 1)[0]
    assert "const n = selectedRuns.size;" in sync
    assert "const ready = n >= 2;" in sync
    assert "btn.disabled = !ready;" in sync
    assert 'ready ? `Compare ${n} Runs` : "Compare Runs"' in sync
    # The hint goes with the disabled state, and so does the button's tie to it (T1-M6).
    assert "if (hint) hint.hidden = ready;" in sync
    assert 'if (ready) btn.removeAttribute("aria-describedby");' in sync
    assert 'else btn.setAttribute("aria-describedby", "compare-hint");' in sync


def test_runs_list_shows_a_skeleton_until_it_loads(make_client):
    page = parse(make_client().get("/").text)
    runs = page.by_id("runs")
    assert runs.attrs["hx-trigger"] == "load"
    assert [n for n in runs.iter() if n.attrs.get("aria-busy") == "true"]


@pytest.mark.parametrize("manifest", [None, "{"], ids=["missing", "unparseable"])
def test_run_without_manifest_renders(make_client, tmp_path, manifest):
    # Telemetry keeps the directory a run once its manifest is gone (an incomplete one).
    run = finished_run(runs_dir(tmp_path), "r")
    write_gauge(run, {"m": [(T0_NS, 1.0, {})]})
    path = manifest_path(tmp_path, "r")
    if manifest is None:
        path.unlink()
    else:
        path.write_text(manifest)
    client = make_client()
    assert client.get("/").status_code == 200
    listed = client.get("/partials/runs")
    assert listed.status_code == 200 and 'href="/run/r"' in listed.text
    assert _rows(listed.text)["r"]["State"].text.startswith("Incomplete")
    assert client.get("/run/r").status_code == 200


def test_filtered_empty_says_no_runs_match(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "2026-10-01T10-00-00")
    html = make_client().get("/partials/runs?state=live").text
    assert parse(html).find(tag="p", text="No runs match these filters.")


def test_non_run_entries_are_not_listed(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "2026-10-01T10-00-00")
    (tmp_path / "stray_dir").mkdir()
    (tmp_path / "notes.txt").write_text("x")
    html = make_client().get("/partials/runs").text
    assert len(parse(html).find_all(role="checkbox")) == 1
    assert "stray_dir" not in html and "notes.txt" not in html


def test_lists_runs_newest_first_with_state(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "2026-10-01T10-00-00", start="2026-10-01T10:00:00+00:00")
    finished_run(runs_dir(tmp_path), "2026-10-02T10-00-00", start="2026-10-02T10:00:00+00:00")
    html = make_client().get("/partials/runs").text
    assert html.index("2026-10-02T10-00-00") < html.index("2026-10-01T10-00-00")
    assert _rows(html)["2026-10-02T10-00-00"]["State"].text == "Finished"
    assert 'href="/run/2026-10-02T10-00-00"' in html
    assert 'hx-trigger="every 60s"' in html


def test_live_run_polls_fast(make_client, tmp_path):
    live_run(runs_dir(tmp_path), "2026-10-03T10-00-00")
    html = make_client().get("/partials/runs").text
    assert _rows(html)["2026-10-03T10-00-00"]["State"].text == "Live"
    assert 'hx-trigger="every 10s"' in html


def test_state_filter(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "2026-10-01T10-00-00")
    live_run(runs_dir(tmp_path), "2026-10-03T10-00-00")
    html = make_client().get("/partials/runs?state=live").text
    assert "2026-10-03T10-00-00" in html and "2026-10-01T10-00-00" not in html


def test_html_in_names_is_escaped(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r", tags={"descriptive_name": "<script>alert(1)</script>"})
    html = make_client().get("/partials/runs").text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def _set_run_name(results_root, run_id, name):
    patch_manifest(results_root, run_id, run_name=name)


def test_name_falls_back_to_the_manifest_run_name(make_client, tmp_path):
    # Embedded runs (trials.run) record their name only as the manifest's run_name.
    finished_run(runs_dir(tmp_path), "r", tags={"workload": "kaidcb"})
    _set_run_name(tmp_path, "r", "embedded-sweep-qz")
    html = make_client().get("/partials/runs").text
    assert _rows(html)["r"]["Name"].text == "embedded-sweep-qz"


def test_descriptive_name_wins_over_the_manifest_run_name(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r", tags={"descriptive_name": "cli-name-qz"})
    _set_run_name(tmp_path, "r", "trial-a")
    html = make_client().get("/partials/runs").text
    assert _rows(html)["r"]["Name"].text == "cli-name-qz" and "trial-a" not in html


def test_runs_column_panel_adds_a_column(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    write_gauge(run, {"epoch.x": [(T0_NS, 4.0, {})]})
    column = Panel(
        id="test.epochs",
        title="Epochs",
        kind="runs_column",
        sql="SELECT run_id, max(Value) AS value FROM otel.otel_metrics_gauge "
        "WHERE has({run_ids:Array(String)}, run_id) GROUP BY run_id",
        requires=Requires(metrics=("epoch.x",)),
    )
    html = make_client(panels=[column]).get("/partials/runs").text
    assert _rows(html)["r"]["Epochs"].text == "4.0"


def test_paging(make_client, tmp_path):
    for day in range(1, 28):
        finished_run(
            runs_dir(tmp_path),
            f"2026-09-{day:02d}T10-00-00",
            start=f"2026-09-{day:02d}T10:00:00+00:00",
        )
    client = make_client()
    first, second = client.get("/partials/runs").text, client.get("/partials/runs?page=1").text
    assert "2026-09-27T10-00-00" in first and "2026-09-01T10-00-00" in second
    pager = parse(first).find(role="navigation", name="Pages")
    assert "Page 1 of 2" in pager.text
    assert "disabled" in pager.find(role="button", name="Previous page").attrs
    nxt = pager.find(role="button", name="Next page")
    assert "disabled" not in nxt.attrs and "page=1" in nxt.attrs["hx-get"]
    last = parse(second).find(role="navigation", name="Pages")
    assert "disabled" in last.find(role="button", name="Next page").attrs


def _pager_urls(html: str) -> list[str]:
    import re

    return re.findall(r'hx-get="([^"]*)"', html)


def test_pager_targets_runs_container_and_keeps_filters(make_client, tmp_path):
    for day in range(1, 28):
        finished_run(
            runs_dir(tmp_path),
            f"2026-09-{day:02d}T10-00-00",
            start=f"2026-09-{day:02d}T10:00:00+00:00",
        )
    html = make_client().get("/partials/runs?state=finished").text
    assert 'hx-target="#runs"' in html and "closest" not in html
    assert 'hx-swap="innerHTML"' in html
    nxt = [u for u in _pager_urls(html) if "page=1" in u]
    assert nxt, html
    query = parse_qs(urlparse(nxt[0].replace("&amp;", "&")).query)
    assert query["page"] == ["1"] and query["state"] == ["finished"]


def test_filter_values_with_special_characters_are_encoded(make_client, tmp_path):
    for day in range(1, 28):
        finished_run(runs_dir(tmp_path), f"2026-09-{day:02d}T10-00-00")
    html = make_client().get("/partials/runs", params={"fabric": "a&b c", "page": 0}).text
    urls = _pager_urls(html)
    assert urls  # self-refresh at least
    for url in urls:
        query = parse_qs(urlparse(url.replace("&amp;", "&")).query)
        assert query["fabric"] == ["a&b c"]
        assert "a&b c" not in url.replace("&amp;", "&")


def test_compare_redirects(make_client):
    r = make_client().get("/compare?run=a&run=b", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/compare/auto?runs=a,b"


def test_a_results_root_serves_its_runs_directory(make_client, tmp_path):
    results = tmp_path / "results"
    finished_run(runs_dir(results), "r")
    reports = results / "reports" / "r"
    reports.mkdir(parents=True)
    (reports / "report.html").write_text("<p>ok</p>")
    client = make_client(root=results)
    assert 'href="/run/r"' in client.get("/partials/runs").text
    assert client.get("/run/r/report/report.html").status_code == 200


def test_the_runs_list_builds_no_source_tables(make_client, tmp_path):
    # The runs list reads run.runs only; source tables are built per finished run
    # and cost seconds each on a real tree. (Core pins the rest of the laziness.)
    import pandas as pd
    from fabricgym.reporting import SourceSpec

    finished_run(runs_dir(tmp_path), "r", artifacts={"t1_qp": pd.DataFrame({"qp": [7]})})
    builds: list[str] = []
    counted = SourceSpec(
        name="demo.counted", builder=lambda loader: builds.append("x") or pd.DataFrame({"v": [1]})
    )
    client = make_client(sources=[counted])
    assert client.get("/").status_code == 200
    assert 'href="/run/r"' in client.get("/partials/runs").text
    assert builds == []
    # The counter is live: a query that names the source builds it.
    client.post("/partials/sql-result", data={"sql": "SELECT v FROM source.demo_counted"})
    assert builds == ["x"]


@pytest.fixture
def good_report():
    """The installed reports plus one that applies only to runs tagged kind=good."""
    from fabricgym import reporting

    @reporting.requirement("the run is tagged kind=good")
    def good(run):
        if run.manifest.get("tags.kind") != "good":
            return reporting.refuse("not a good run")

    report = reporting.Report("demo.good", "Good-run report", requires=[good], sections=[])
    return installed_reports(report)


def _reports_link(html, run_id):
    return _rows(html)[run_id]["Reports"].find(role="link")


def test_each_run_shows_how_many_reports_apply(make_client, tmp_path, good_report):
    finished_run(
        runs_dir(tmp_path), "2026-10-01T10-00-00", tags={"workload": "demo", "kind": "good"}
    )
    finished_run(
        runs_dir(tmp_path), "2026-10-02T10-00-00", tags={"workload": "demo", "kind": "bad"}
    )
    html = make_client(report_registry=good_report).get("/partials/runs").text
    good = _reports_link(html, "2026-10-01T10-00-00")
    assert good.name == "1" and good.attrs["href"] == "/run/2026-10-01T10-00-00/reports"
    bad = _reports_link(html, "2026-10-02T10-00-00")
    assert bad.name == "0"
    # The titles are a tip (it opens on the link's focus too), not a hover-only title.
    for link, tip in ((good, "Good-run report"), (bad, "No report applies to this run alone")):
        assert "title" not in link.attrs
        assert link.description == tip
        (shown,) = [
            n for n in link.parent.children if getattr(n, "attrs", {}).get("role") == "tooltip"
        ]
        assert shown.attrs["id"] == link.attrs["aria-describedby"]


def test_report_counts_are_cached_per_run_fingerprint(
    make_client, tmp_path, good_report, monkeypatch
):
    from fabricgym_studio import routes

    finished_run(
        runs_dir(tmp_path), "2026-10-01T10-00-00", tags={"workload": "demo", "kind": "good"}
    )
    client = make_client(report_registry=good_report)
    client.get("/partials/runs")
    calls = []
    real = routes.applies
    monkeypatch.setattr(routes, "applies", lambda *a, **k: calls.append(1) or real(*a, **k))
    html = client.get("/partials/runs").text
    assert calls == []  # the second poll is served from the cache
    assert _reports_link(html, "2026-10-01T10-00-00").name == "1"


# -- plugin warning icon ---------------------------------------------------------


def _kaidcb_run(tmp_path, run_id):
    finished_run(runs_dir(tmp_path), run_id)
    patch_manifest(
        tmp_path,
        run_id,
        plugin_owners={"fabricgym.kaidcb": "fabricgym-kaidcb"},
        environment={
            "plugins": [{"name": "fabricgym-kaidcb", "version": "0.10.0", "editable": False}]
        },
    )


def _plugin_marks(cell: Node) -> list[Node]:
    return cell.find_all(role="img", name="Plugins missing")


def test_runs_list_marks_only_the_run_with_a_missing_plugin(make_client, tmp_path):
    _kaidcb_run(tmp_path, "affected")
    finished_run(runs_dir(tmp_path), "clean")
    client = make_client(installed_plugins={}, namespaces=frozenset())
    rows = _rows(client.get("/partials/runs").text)
    (mark,) = _plugin_marks(rows["affected"]["Run"])
    assert mark.description == "Plugins not available in Studio: fabricgym-kaidcb"
    assert mark.attrs["tabindex"] == "0"  # the tip opens from the keyboard
    assert not _plugin_marks(rows["clean"]["Run"])


def test_runs_list_no_icon_when_plugin_installed(make_client, tmp_path):
    _kaidcb_run(tmp_path, "r")
    client = make_client(installed_plugins={"fabricgym-kaidcb": "0.10.1"}, namespaces=frozenset())
    assert not _plugin_marks(_rows(client.get("/partials/runs").text)["r"]["Run"])


def test_runs_list_icon_title_escapes_hostile_names(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r")
    evil = '"><script>alert(1)</script>'
    patch_manifest(
        tmp_path,
        "r",
        plugin_owners={"fabricgym.evil": evil},
        environment={"plugins": [{"name": evil, "version": "1.0.0", "editable": False}]},
    )
    html = make_client(installed_plugins={}, namespaces=frozenset()).get("/partials/runs").text
    assert "<script>alert(1)</script>" not in html
    (mark,) = _plugin_marks(_rows(html)["r"]["Run"])
    assert evil in mark.description


# -- JS hooks ----------------------------------------------------------------------
# static/app.js selects on these. They are the one place a test reads ids, class tokens
# and data-* attributes, because a template that drops one breaks a feature silently.


def _render_reports(client):
    from tests.test_compare_reports import _poll

    return _poll(client, "/partials/run-reports?run=r").text


def _hook_pages(make_client, tmp_path):
    import sys

    import pandas as pd

    from tests.test_compare_reports import RENDERED_STANDIN

    run = finished_run(runs_dir(tmp_path), "r", artifacts={"t": pd.DataFrame({"a": [1]})})
    write_gauge(run, {"m": [(T0_NS, 1.0, {})]})
    finished_run(runs_dir(tmp_path), "s")
    name = manifest_path(tmp_path, "r").relative_to(run).as_posix()
    client = make_client(render_command=(sys.executable, "-c", RENDERED_STANDIN))
    return {
        "runs": lambda: client.get("/").text,
        "runs table": lambda: client.get("/partials/runs").text,
        "run reports": lambda: client.get("/run/r/reports").text,
        "rendered reports": lambda: _render_reports(client),
        "file tree": lambda: client.get(f"/run/r/view/{name}").text,
        "file table": lambda: client.get("/run/r/view/artifacts/t.csv").text,
        "compare reports": lambda: client.get("/compare/reports?runs=r,s").text,
        "sql": lambda: client.get("/sql").text,
        "sql result": lambda: (
            client.post(
                "/partials/sql-result", data={"sql": "SELECT number FROM system.numbers LIMIT 500"}
            ).text
        ),
        "metric names": lambda: client.get("/partials/metrics/otel_metrics_gauge").text,
    }


_SELECTOR = re.compile(r"^(\w+)(?:#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:=([\w-]+))?\])$")


def _matches(node: Node, selector: str) -> bool:
    tag, id_, cls, attr, value = _SELECTOR.match(selector).groups()
    return (
        node.tag == tag
        and (id_ is None or node.attrs.get("id") == id_)
        and (cls is None or cls in node.attrs.get("class", "").split())
        and (attr is None or attr in node.attrs)
        and (value is None or node.attrs.get(attr) == value)
    )


HOOKS = [
    ("runs", "form#filters"),
    ("runs", "div#runs"),
    ("runs", "button#compare-btn"),
    ("runs", "span#compare-hint"),
    ("runs", "form#compare-form"),
    ("runs table", "input.run-pick"),
    ("runs table", "tr[data-row-link]"),
    ("runs table", "a[data-row-target]"),
    ("runs table", "div.table-wrap"),
    ("run reports", "div#run-reports"),
    ("rendered reports", "input[data-findings-toggle]"),
    ("rendered reports", "details.report"),
    ("rendered reports", "iframe[data-src]"),
    ("file tree", "div.file-view"),
    ("file tree", "button[data-tree-toggle]"),
    ("file table", "table.sortable"),
    ("file table", "th[data-col]"),
    ("compare reports", "div#compare-reports"),
    ("sql", "textarea#sql-editor"),
    ("sql", "form#sql-form"),
    ("sql", "select[name=scope]"),  # read as form.scope
    ("sql", "input[name=runs]"),  # read as form.runs
    ("sql", "a#csv-link"),
    ("sql", "input#table-search"),
    ("sql", "aside.sidebar"),
    ("sql", "details.schema-table"),
    ("sql", "div.schema-table"),
    ("sql", "div[data-name]"),
    ("sql", "details[data-name]"),
    ("sql", "a.table-pick"),
    ("sql", "a[data-table]"),
    ("sql", "a[data-order]"),
    ("sql", "template.table-info"),
    ("sql", "template[data-table]"),
    ("sql", "div#table-info"),
    ("sql", "div#result"),
    ("sql result", "button[hx-include]"),
    ("metric names", "a.metric-pick"),
    ("metric names", "a[data-metric]"),
]


@pytest.mark.parametrize(("page", "selector"), HOOKS, ids=[f"{p}:{s}" for p, s in HOOKS])
def test_js_hooks_survive(make_client, tmp_path, page, selector):
    html = _hook_pages(make_client, tmp_path)[page]()
    assert any(_matches(n, selector) for n in parse(html).iter()), selector


# -- the table (ui-refinement.md#results) ----------------------------------------------


def _card_of(node: Node) -> Node | None:
    while node.parent is not None:
        node = node.parent
        if "card" in node.attrs.get("class", "").split():
            return node
    return None


def test_the_runs_table_sits_in_a_flush_card(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r")
    table = parse(make_client().get("/partials/runs").text).find(role="table")
    card = _card_of(table)
    assert card is not None and "card-flush" in card.attrs["class"].split()


@pytest.mark.parametrize("query", ["", "?state=live"], ids=["no runs", "none matching"])
def test_an_empty_runs_list_is_an_empty_state_in_the_card(make_client, tmp_path, query):
    if query:
        finished_run(runs_dir(tmp_path), "r")
    doc = parse(make_client().get("/partials/runs" + query).text)
    (empty,) = [n for n in doc.iter() if n.attrs.get("class") == "empty-state"]
    card = _card_of(empty)
    assert card is not None and "card-flush" in card.attrs["class"].split()
    expected = (
        "No runs match these filters." if query else "No runs under this results directory yet."
    )
    assert empty.find(tag="p").text == expected


def test_durations_are_in_words(make_client, tmp_path):
    finished_run(
        runs_dir(tmp_path), "r", start="2026-10-01T10:00:00+00:00", end="2026-10-01T10:03:05+00:00"
    )
    finished_run(
        runs_dir(tmp_path), "s", start="2026-10-01T10:00:00+00:00", end="2026-10-01T10:00:42+00:00"
    )
    rows = _rows(make_client().get("/partials/runs").text)
    assert rows["r"]["Duration"].text == "3 min 05 s"
    assert rows["s"]["Duration"].text == "42 s"


def test_a_row_is_a_link_to_its_run(make_client, tmp_path, good_report):
    finished_run(runs_dir(tmp_path), "r", tags={"kind": "good"})
    html = make_client(report_registry=good_report).get("/partials/runs").text
    row = _rows(html)["r"]
    tr = row["Run"].parent
    assert tr.tag == "tr" and "data-row-link" in tr.attrs
    (target,) = [n for n in tr.iter() if "data-row-target" in n.attrs]
    assert target is row["Run"].find(role="link")
    assert target.attrs["href"] == "/run/r"
    # The other controls in the row stay their own: the pick and the reports count.
    assert "data-row-target" not in _reports_link(html, "r").attrs
    pick = row["Pick"].find(role="checkbox")
    assert pick.name == "Pick r"
    # The pick's label fills its cell, so a click that misses the box picks, not opens.
    assert pick.parent.tag == "label" and pick.parent.parent is row["Pick"]


def test_serving_is_the_page_headers_meta_with_home_as_a_tilde(make_client, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    results = tmp_path / "results"
    page = parse(make_client(root=results).get("/").text)
    header = page.find(role="heading", name="Test Runs").parent.parent
    assert header.tag == "header"
    (meta,) = [n for n in header.iter() if n.attrs.get("class") == "page-meta"]
    assert meta.text == "Serving ~/results"
    # The whole path is its tip, and nothing else on the page says it.
    assert str(results) in meta.raw_text
    assert [n for n in page.iter() if n.tag == "p" and "Serving" in n.text] == [meta]
