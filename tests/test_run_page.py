import json
import re
import time
from urllib.parse import quote

import pandas as pd
import pytest
from fabricgym.reporting import LineSpec, Panel, Requires
from fabricgym.runs import runs_dir
from fabricgym.testing import T0_NS, finished_run, write_gauge, write_logs

from tests.a11y import Node, ancestors, field_label, parse
from tests.conftest import editor_text, live_run, manifest_path, patch_manifest, saved_report

pytestmark = pytest.mark.unit

_GPU = Requires(metrics=("system.gpu.utilization",))


def _gpu_run(base, run_id="r", live=False):
    run = live_run(base, run_id) if live else finished_run(base, run_id)
    write_gauge(
        run,
        {"system.gpu.utilization": [(T0_NS + i * 10**9, 0.5, {"gpu": "0"}) for i in range(3)]},
    )
    return run


def _section(page: str, title: str) -> str:
    """The visible text of the Overview section headed ``title``."""
    (section,) = [
        n for n in parse(page).find_all(tag="section") if n.find_all(role="heading", name=title)
    ]
    return section.text


def _header(page: str) -> Node:
    """The page header: the run id's h1, its state badge and the meta line."""
    (header,) = [n for n in parse(page).find_all(tag="header") if n.find_all(tag="h1")]
    return header


def _tabs(page: str) -> Node:
    return parse(page).find(role="navigation", name="Run views")


def _panel_errors(html: str) -> list[str]:
    """The panel partial's text once per "Panel failed" notice in it. The partial is
    polled, and polling is silent (spec §4): the notice is no live region, so it is found
    by its visible title, never by an alert role."""
    doc = parse(html)
    assert not doc.find_all(role="alert") and not doc.find_all(role="status")
    return [doc.text for _ in doc.find_all(text="Panel failed")]


# -- routing and tabs ----------------------------------------------------------


def test_unknown_run_is_a_404_page(make_client):
    response = make_client().get("/run/nope/overview")
    assert response.status_code == 404
    page = parse(response.text)
    assert page.find(role="heading", name="Not Found").tag == "h1"
    (alert,) = page.find(tag="main").find_all(role="alert")  # a danger banner holding the detail
    assert alert.find(tag="p").text == "no run 'nope'"  # its title; its action is the way back
    assert (
        alert.text == "no run 'nope'" + "Back to Test Runs"
    )  # the title and the action, nothing else
    assert alert.find(role="link", name="Back to Test Runs").attrs["href"] == "/"


def test_run_root_redirects_to_overview(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r")
    response = make_client().get("/run/r", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/run/r/overview"


def test_unknown_tab_is_404(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r")
    assert make_client().get("/run/r/nvlink").status_code == 404


def test_overview_and_tabs_follow_eligibility(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path))
    page = make_client().get("/run/r/overview").text
    assert 'href="/run/r/gpu"' in page and 'href="/run/r/nvlink"' not in page
    assert "manifest" in page.lower() and "demo" in page


def test_panel_tab_lazy_loads_cards(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path))
    page = make_client().get("/run/r/gpu").text
    assert 'hx-get="/partials/panel/fabricgym.gpu_utilization?runs=r&amp;mode=run"' in page
    assert 'hx-trigger="revealed"' in page


def test_live_run_panels_poll(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path), live=True)
    page = make_client().get("/run/r/gpu").text
    assert 'hx-trigger="revealed, every 5s"' in page


# -- header --------------------------------------------------------------------


def test_header_shows_name_and_duration(make_client, tmp_path):
    # ui-refinement.md#results: the duration in words (DL 7), "5 min 00 s", never "300 s".
    finished_run(runs_dir(tmp_path), "r")
    header = _header(make_client().get("/run/r/overview").text)
    assert header.find(tag="h1").text == "r"
    assert "r-name" in header.text and "Duration: 5 min 00 s" in header.text
    assert "300 s" not in header.text


def test_header_has_the_run_id_in_monospace_with_its_copy(make_client, tmp_path):
    """RD4: the run id is the page's monospace h1, and a Copy beside it (not inside the
    heading, whose name stays the id) copies it, through ui.copyable's data-copy hooks."""
    finished_run(runs_dir(tmp_path), "r")
    header = _header(make_client().get("/run/r/overview").text)
    h1 = header.find(tag="h1")
    assert h1.name == "r" and "is-mono" in h1.attrs["class"].split()
    copy = header.find(role="button", name="Copy Run Id")
    assert "data-copy" in copy.attrs
    assert not [a for a in ancestors(copy) if a is h1]
    (host,) = [a for a in ancestors(copy) if "data-copy-host" in a.attrs]
    (source,) = [n for n in host.iter() if "data-copy-source" in n.attrs]
    assert source is h1
    assert "Finished" in header.text  # the state badge sits in the header too


def _elapsed(page: str) -> float:
    """The live header's elapsed time in seconds, read back from its words."""
    header = _header(page).text
    assert "Live" in header  # the state badge
    match = re.search(r"Elapsed:\s*(?:(\d+) min )?(\d+) s", header)
    assert match, header
    return float(int(match.group(1) or 0) * 60 + int(match.group(2)))


def test_live_elapsed_counts_from_the_first_otel_datapoint(make_client, tmp_path):
    # The run id carries host-local wall time read as UTC, so it may be hours
    # off; the first OTel datapoint is a true UTC instant and wins.
    run = live_run(runs_dir(tmp_path), "2026-10-01T10-00-00")
    start_ns = time.time_ns() - 120 * 10**9
    write_gauge(run, {"system.gpu.utilization": [(start_ns, 0.5, {"gpu": "0"})]})
    elapsed = _elapsed(make_client().get("/run/2026-10-01T10-00-00/overview").text)
    assert 110 <= elapsed <= 180


def test_live_elapsed_falls_back_to_the_run_id_without_telemetry(make_client, tmp_path):
    run_id = time.strftime("%Y-%m-%dT%H-%M-%S", time.gmtime(time.time() - 600))
    live_run(runs_dir(tmp_path), run_id)
    elapsed = _elapsed(make_client().get(f"/run/{run_id}/overview").text)
    assert 590 <= elapsed <= 660


def test_header_falls_back_to_the_manifest_run_name(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r", tags={"workload": "kaidcb"})
    patch_manifest(tmp_path, "r", run_name="embedded-sweep-qz")
    assert "embedded-sweep-qz" in _header(make_client().get("/run/r/overview").text).text


def test_header_and_overview_escape_html_in_data(make_client, tmp_path):
    finished_run(
        runs_dir(tmp_path),
        "r",
        tags={"workload": "demo", "descriptive_name": "<script>alert(1)</script>"},
    )
    page = make_client().get("/run/r/overview").text
    assert "<script>alert(1)</script>" in _header(page).text  # shown as text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "<script>alert(1)" not in page


# -- overview sections -------------------------------------------------------


def test_overview_sections_from_the_manifest(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r")
    patch_manifest(
        tmp_path,
        "r",
        timing={
            "start_time": "2026-10-01T10:00:00+00:00",
            "end_time": "2026-10-01T10:05:00+00:00",
            "duration_seconds": 300.0,
        },
        validation={"status": "failed", "errors": ["rank 3 missing"]},
        telemetry_export_status="failed: prometheus unreachable",
        telemetry_otel={"status": "ok", "parts": 4},
    )
    page = make_client().get("/run/r/overview").text
    timing = _section(page, "Timing")
    assert "2026-10-01T10:05:00+00:00" in timing and "300" in timing
    validation = _section(page, "Validation")
    assert "failed" in validation and "rank 3 missing" in validation
    export = _section(page, "Telemetry export")
    assert "failed: prometheus unreachable" in export and "parts" in export
    assert "Not recorded" not in timing + validation + export


def test_overview_sections_are_cards_with_key_value_lists(make_client, tmp_path):
    """ui-refinement.md#results: the Overview's sections are key and value lists in cards."""
    finished_run(runs_dir(tmp_path), "r")
    patch_manifest(
        tmp_path,
        "r",
        validation={"status": "passed"},
        telemetry_otel={"status": "ok", "parts": 4},
    )
    page = parse(make_client().get("/run/r/overview").text)
    for title in ("Timing", "Validation", "Telemetry export"):
        (section,) = [
            n for n in page.find_all(tag="section") if n.find_all(role="heading", name=title)
        ]
        assert "card" in section.attrs["class"].split(), title
        assert section.find(role="heading", name=title).tag == "h2"
        assert [n for n in section.iter() if n.tag == "dl" and "kv-list" in n.attrs["class"]]
    (manifest,) = [
        n for n in page.find_all(tag="section") if n.find_all(role="heading", name="Manifest")
    ]
    assert "card" in manifest.attrs["class"].split()


def test_overview_sections_say_not_recorded_when_absent(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r")
    path = manifest_path(tmp_path, "r")
    manifest = json.loads(path.read_text())
    del manifest["timing"]
    path.write_text(json.dumps(manifest))
    page = make_client().get("/run/r/overview").text
    for title in ("Timing", "Validation", "Telemetry export"):
        assert "Not recorded" in _section(page, title)


def test_overview_of_a_live_run_without_manifest_shows_live_state(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path), live=True)
    page = make_client().get("/run/r/overview").text
    tree = parse(page)
    assert "No manifest yet" in tree.text
    state = tree.find(tag="dt", text="State")
    assert state.parent.children[state.parent.children.index(state) + 1].text == "Live"
    assert not tree.find_all(role="heading", name="Timing")
    (card,) = [a for a in ancestors(state) if "card" in a.attrs.get("class", "").split()]
    assert card.tag == "section"


# -- panel partials ------------------------------------------------------------


def test_panel_partial_renders_only_the_body(make_client, tmp_path):
    """The polled partial is the card's body: the chart (or table, empty state, error).
    The title and Show SQL sit on the card's header row, outside what each poll swaps."""
    _gpu_run(runs_dir(tmp_path))
    html = make_client().get("/partials/panel/fabricgym.gpu_utilization?runs=r&mode=run").text
    assert "Plotly.newPlot" in html
    doc = parse(html)
    assert not doc.find_all(role="heading") and not doc.find_all(role="link", name="Show SQL")


def _panel_card(page: str, panel_id: str) -> Node:
    """The card on a panel tab whose body polls ``panel_id``'s partial."""
    (body,) = [
        n
        for n in parse(page).iter()
        if n.attrs.get("hx-get", "").startswith(f"/partials/panel/{panel_id}?")
        and "data-panel-body" in n.attrs
    ]
    (card,) = [a for a in ancestors(body) if "card" in a.attrs.get("class", "").split()]
    return card


def _card_head(card: Node) -> Node:
    (head,) = [n for n in card.iter() if "card-header" in n.attrs.get("class", "").split()]
    return head


def test_panel_card_has_a_header_row_with_title_and_show_sql(make_client, tmp_path):
    """ui-refinement.md#results: a panel card's header row has its title on the left and
    "Show SQL", quiet, on the right; the polled body under it starts as a skeleton chart."""
    _gpu_run(runs_dir(tmp_path))
    card = _panel_card(make_client().get("/run/r/gpu").text, "fabricgym.gpu_utilization")
    head = _card_head(card)
    assert head.find(role="heading").text == "GPU utilization"
    sql = head.find(role="link", name="Show SQL")
    assert sql.attrs["href"] == "/sql?panel=fabricgym.gpu_utilization&runs=r"
    assert "btn-quiet" in sql.attrs["class"].split()
    body = next(n for n in card.iter() if "data-panel-body" in n.attrs)
    assert not [a for a in ancestors(head) if a is body]
    assert not body.find_all(role="heading")
    assert [n for n in body.iter() if n.attrs.get("aria-busy") == "true"]  # the skeleton


def test_panel_show_sql_opens_the_panel_query(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path))
    client = make_client()
    card = _panel_card(client.get("/run/r/gpu").text, "fabricgym.gpu_utilization")
    page = client.get(_card_head(card).find(role="link", name="Show SQL").attrs["href"])
    assert page.status_code == 200
    sql = editor_text(page.text)  # the editor, not the sidebar's table list
    assert "otel_metrics_gauge" in sql and "'r'" in sql
    assert "{run_ids" not in sql and "{start_ms" not in sql  # bound, not the template


def test_a_chart_panel_body_reserves_the_chart_height(make_client, tmp_path):
    """ui-refinement.md#results: panel cards "reserve their chart's height". A chart
    panel's body holds it (a token) while its skeleton chart, an error or "No data" shows,
    so the page does not jump when the chart lands; "No data" sits in its middle."""
    from tests.test_design_tokens import APP_CSS, TOKENS, _decl, _selector_rules

    _gpu_run(runs_dir(tmp_path))
    card = _panel_card(make_client().get("/run/r/gpu").text, "fabricgym.gpu_utilization")
    body = next(n for n in card.iter() if "data-panel-body" in n.attrs)
    assert {"panel-body", "is-chart"} <= set(body.attrs["class"].split())
    (skeleton,) = [n for n in body.iter() if n.attrs.get("aria-busy") == "true"]
    assert "skeleton-chart" in skeleton.attrs["class"].split()
    rules = _selector_rules(APP_CSS.read_text())
    assert _decl(rules, ".panel-body.is-chart", "min-height") == "var(--size-panel-chart)"
    assert _decl(rules, ".panel-body", "min-height") is None  # a table panel has no reserve
    empty = ".panel-body.is-chart > .empty-state"
    assert _decl(rules, empty, "min-height") == "var(--size-panel-chart)"
    assert _decl(rules, empty, "justify-content") == "center"
    assert re.search(r"--size-panel-chart:\s*\d+px;", TOKENS.read_text())


def test_a_table_panel_body_loads_as_rows_with_no_chart_reserve(make_client, tmp_path):
    _logs_run(runs_dir(tmp_path))
    card = _panel_card(make_client().get("/run/r/logs").text, "fabricgym.logs")
    body = next(n for n in card.iter() if "data-panel-body" in n.attrs)
    assert "panel-body" in body.attrs["class"].split()
    assert "is-chart" not in body.attrs["class"].split()
    (skeleton,) = [n for n in body.iter() if n.attrs.get("aria-busy") == "true"]
    assert "skeleton-rows" in skeleton.attrs["class"].split()


def test_panel_partial_draws_its_chart_in_the_cookie_theme(make_client, tmp_path):
    from fabricgym.reporting import DARK_SURFACE

    from fabricgym_studio.theme import THEME_COOKIE

    _gpu_run(runs_dir(tmp_path))
    client = make_client()
    url = "/partials/panel/fabricgym.gpu_utilization?runs=r&mode=run"
    assert DARK_SURFACE in client.get(url).text
    client.cookies.set(THEME_COOKIE, "light")
    assert DARK_SURFACE not in client.get(url).text


def test_unknown_panel_is_404(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path))
    assert make_client().get("/partials/panel/nope.nope?runs=r").status_code == 404


def test_zero_rows_renders_no_data(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path))
    empty = Panel(
        id="test.empty",
        title="Empty",
        tab="GPU",
        sql="SELECT run_id, TimeUnix AS t, Value AS value FROM otel.otel_metrics_gauge WHERE 0",
        chart=LineSpec(title="Empty", x="t", y="value", source_key="panel"),
        requires=_GPU,
    )
    html = make_client(panels=[empty]).get("/partials/panel/test.empty?runs=r&mode=run").text
    assert "No data" in html and "error" not in html.lower()


def test_live_run_without_data_renders_no_data(make_client, tmp_path):
    # Ineligible: run_panel returns a zero-column frame, which render_chart would reject.
    live_run(runs_dir(tmp_path), "r")
    html = make_client().get("/partials/panel/fabricgym.gpu_utilization?runs=r&mode=run").text
    assert "No data" in html and "error" not in html.lower()


def test_failing_panel_is_an_error_card_while_its_sibling_renders(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path))
    broken = Panel(
        id="test.broken",
        title="Broken",
        tab="GPU",
        sql="SELECT nope FROM otel.otel_metrics_gauge",
        chart=LineSpec(title="Broken", x="t", y="value", source_key="panel"),
        requires=_GPU,
    )
    sibling = Panel(
        id="test.sibling",
        title="Sibling",
        tab="GPU",
        sql=(
            "SELECT run_id, TimeUnix AS t, Value AS value FROM otel.otel_metrics_gauge "
            "WHERE has({run_ids:Array(String)}, run_id)"
        ),
        chart=LineSpec(title="Sibling", x="t", y="value", source_key="panel"),
        requires=_GPU,
    )
    client = make_client(panels=[broken, sibling])
    page = client.get("/run/r/gpu")
    assert page.status_code == 200
    assert (
        "/partials/panel/test.broken?" in page.text and "/partials/panel/test.sibling?" in page.text
    )
    broken_html = client.get("/partials/panel/test.broken?runs=r&mode=run").text
    (error,) = _panel_errors(broken_html)
    assert "nope" in error
    sibling_html = client.get("/partials/panel/test.sibling?runs=r&mode=run").text
    assert "Plotly.newPlot" in sibling_html and not _panel_errors(sibling_html)


def _retry(html: str) -> Node:
    """The Retry button of a failed panel, which sits in its danger banner."""
    assert len(_panel_errors(html)) == 1  # polled: still no live region
    retry = parse(html).find(role="button", name="Retry")
    banner = retry.parent
    while banner is not None and not banner.find_all(text="Panel failed"):
        banner = banner.parent
    assert banner is not None and banner.tag == "div" and "nope" in banner.text
    return retry


def test_a_failed_panel_retries_its_own_request_into_its_body(make_client, tmp_path):
    """ui-refinement.md#other-waits: a failed panel shows a danger banner in its card with
    Retry, a quiet button re-issuing the panel's own hx-get into the panel's body."""
    _gpu_run(runs_dir(tmp_path))
    broken = Panel(
        id="test.broken",
        title="Broken",
        tab="GPU",
        sql="SELECT nope FROM otel.otel_metrics_gauge",
        chart=LineSpec(title="Broken", x="t", y="value", source_key="panel"),
        requires=_GPU,
    )
    client = make_client(panels=[broken])
    url = "/partials/panel/test.broken?runs=r&mode=run"
    retry = _retry(client.get(url).text)
    assert retry.attrs["hx-get"] == url
    assert retry.attrs["hx-target"] == "closest [data-panel-body]"
    assert retry.attrs["hx-swap"] == "innerHTML"
    # The body that polls the URL is the element Retry fills.
    page = parse(client.get("/run/r/gpu").text)
    (body,) = [n for n in page.iter() if n.attrs.get("hx-get") == url]
    assert "data-panel-body" in body.attrs and body.tag == "div"


def test_a_failed_panel_with_a_severity_retries_with_it(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path))
    broken = Panel(
        id="test.broken",
        title="Broken",
        tab="GPU",
        sql="SELECT nope FROM otel.otel_metrics_gauge WHERE {severity:String} = ''",
        chart=LineSpec(title="Broken", x="t", y="value", source_key="panel"),
        requires=_GPU,
    )
    url = "/partials/panel/test.broken?runs=r&mode=run&severity=ERROR"
    retry = _retry(make_client(panels=[broken]).get(url).text)
    assert retry.attrs["hx-get"] == url


def test_chart_frame_missing_columns_is_an_error_card(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path))
    wrong = Panel(
        id="test.wrong",
        title="Wrong",
        tab="GPU",
        sql=(
            "SELECT run_id, TimeUnix AS when, Value AS v FROM otel.otel_metrics_gauge "
            "WHERE has({run_ids:Array(String)}, run_id)"
        ),
        chart=LineSpec(title="Wrong", x="t", y="value", source_key="panel"),
        requires=_GPU,
    )
    html = make_client(panels=[wrong]).get("/partials/panel/test.wrong?runs=r&mode=run").text
    assert len(_panel_errors(html)) == 1


# -- logs ----------------------------------------------------------------------


def _logs_run(base):
    run = finished_run(base, "r")
    write_logs(
        run,
        [
            (T0_NS, "INFO", "<script>alert(1)</script>"),
            (T0_NS + 10**9, "ERROR", "disk on fire"),
            (T0_NS + 2 * 10**9, "WARN", "disk warm"),
        ],
    )
    return run


def test_logs_are_an_escaped_html_table(make_client, tmp_path):
    _logs_run(runs_dir(tmp_path))
    html = make_client().get("/partials/panel/fabricgym.logs?runs=r&mode=run").text
    assert "<table" in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)" not in html


def test_logs_tab_has_a_severity_select(make_client, tmp_path):
    _logs_run(runs_dir(tmp_path))
    page = make_client().get("/run/r/logs").text
    select = re.search(r'<select name="severity"[^>]*>(.*?)</select>', page, re.S)
    assert select, "no severity select"
    attrs = re.search(r'<select name="severity"([^>]*)>', page).group(1)
    assert 'hx-get="/partials/panel/fabricgym.logs?runs=r&amp;mode=run"' in attrs
    options = re.findall(r'<option value="([^"]*)"', select.group(1))
    assert options == ["", "ERROR", "INFO", "WARN"]


def test_severity_and_show_sql_sit_on_the_header_row_outside_the_polled_body(make_client, tmp_path):
    """Review Focus 3: the 5-second poll swaps the body only, so the picked severity is
    never redrawn away, and the body's hx-include still reads it on every poll."""
    _logs_run(runs_dir(tmp_path))
    page = make_client().get("/run/r/logs").text
    card = _panel_card(page, "fabricgym.logs")
    head = _card_head(card)
    assert head.find(role="heading").text == "Logs"
    (select,) = [n for n in head.iter() if n.tag == "select"]
    assert field_label(select) == "Severity"
    assert [a for a in ancestors(select) if "inline-field" in a.attrs.get("class", "").split()]
    assert head.find(role="link", name="Show SQL").attrs["href"] == (
        "/sql?panel=fabricgym.logs&runs=r"
    )
    body = next(n for n in card.iter() if "data-panel-body" in n.attrs)
    assert not [a for a in ancestors(select) if a is body]
    assert body.attrs["hx-include"] == "#" + select.attrs["id"]
    assert select.attrs["hx-target"] == "#" + body.attrs["id"]
    assert select.attrs["hx-get"] == body.attrs["hx-get"]


def test_logs_severity_param_filters_rows(make_client, tmp_path):
    _logs_run(runs_dir(tmp_path))
    client = make_client()
    html = client.get("/partials/panel/fabricgym.logs?runs=r&mode=run&severity=ERROR").text
    assert "disk on fire" in html and "disk warm" not in html and "alert(1)" not in html
    everything = client.get("/partials/panel/fabricgym.logs?runs=r&mode=run").text
    assert "disk on fire" in everything and "disk warm" in everything


def test_severity_param_is_ignored_by_panels_without_one(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path))
    url = "/partials/panel/fabricgym.gpu_utilization?runs=r&mode=run&severity=ERROR"
    assert "Plotly.newPlot" in make_client().get(url).text


# -- timeseries ----------------------------------------------------------------


def _metric_picker(page: str) -> Node:
    """RD7: the metric select sits in an inline field labelled "Metric" and submits its
    form through app.js's data-autosubmit, with no inline handler."""
    (select,) = [n for n in parse(page).iter() if n.tag == "select" and n.attrs["name"] == "metric"]
    assert field_label(select) == "Metric"
    assert [a for a in ancestors(select) if "inline-field" in a.attrs.get("class", "").split()]
    assert "data-autosubmit" in select.attrs
    assert not [k for k in select.attrs if k.startswith("on")]
    assert [a for a in ancestors(select) if a.tag == "form"]
    return select


def test_timeseries_tab(make_client, tmp_path):
    finished_run(
        runs_dir(tmp_path),
        "r",
        timeseries=pd.DataFrame(
            {
                "metric": ["rx", "rx"],
                "timestamp": [1_759_312_800_000, 1_759_312_801_000],
                "value": [1.0, 2.0],
                "node": ["s1", "s1"],
                "interface": ["e0", "e0"],
            }
        ),
    )
    client = make_client()
    assert 'href="/run/r/timeseries"' in client.get("/run/r/overview").text
    picker = client.get("/run/r/timeseries").text
    assert "<option" in picker and ">rx<" in picker and "Plotly.newPlot" not in picker
    _metric_picker(picker)
    assert "Plotly.newPlot" in client.get("/run/r/timeseries?metric=rx").text
    assert "No data" in client.get("/run/r/timeseries?metric=nope").text


def test_a_timeseries_chart_sits_in_a_card_titled_by_its_metric(make_client, tmp_path):
    """m3: the chart is in a card named by its metric, as Compare's is, not bare under the
    picker; the picker stays outside it."""
    finished_run(
        runs_dir(tmp_path),
        "r",
        timeseries=pd.DataFrame(
            {"metric": ["rx"], "timestamp": [1_759_312_800_000], "value": [1.0], "node": ["s1"]}
        ),
    )
    page = parse(make_client().get("/run/r/timeseries?metric=rx").text)
    card = page.find(role="heading", name="rx").parent
    assert "card" in card.attrs["class"].split()
    assert "Plotly.newPlot" in card.raw_text
    (picker,) = [n for n in page.iter() if n.tag == "select" and n.attrs["name"] == "metric"]
    assert card not in ancestors(picker)


# -- reports -------------------------------------------------------------------


def _report(directory, stem, title, verdict):
    saved_report(directory, stem, f"<h1>{title}</h1>", verdict=verdict, title=title)


def test_reports_inside_the_run_directory(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    _report(run / "reports", "x", "X report", "pass")
    client = make_client()
    assert 'href="/run/r/reports"' in client.get("/run/r/overview").text
    reports = client.get("/run/r/reports").text
    saved = parse(reports).find(role="link", name="X report")
    assert saved.attrs["href"] == "/run/r/file/reports/x.html"
    row = next(a for a in ancestors(saved) if a.tag == "tr")
    assert [c.text for c in row.children if isinstance(c, Node)] == ["X report", "Pass"]
    assert client.get("/run/r/file/reports/x.html").text == "<h1>X report</h1>"


def test_reports_in_the_results_reports_directory(make_client, tmp_path):
    runs = runs_dir(tmp_path / "results")
    run = finished_run(runs, "r")
    _report(run / "reports", "inside", "Inside report", "pass")
    _report(tmp_path / "results" / "reports" / "r", "outside", "Outside report", "fail")
    client = make_client(root=tmp_path / "results")
    reports = client.get("/run/r/reports").text
    assert "Inside report" in reports and "/run/r/file/reports/inside.html" in reports
    outside = parse(reports).find(role="link", name="Outside report")
    row = next(a for a in ancestors(outside) if a.tag == "tr")
    assert [c.text for c in row.children if isinstance(c, Node)] == ["Outside report", "Fail"]
    assert "/run/r/report/outside.html" in reports
    assert client.get("/run/r/report/outside.html").text == "<h1>Outside report</h1>"


def test_reports_tab_shown_for_only_the_external_location(make_client, tmp_path):
    runs = runs_dir(tmp_path / "results")
    finished_run(runs, "r")
    _report(tmp_path / "results" / "reports" / "r", "outside", "Outside report", "pass")
    page = make_client(root=tmp_path / "results").get("/run/r/overview").text
    assert 'href="/run/r/reports"' in page


def test_reports_tab_without_saved_reports(make_client, tmp_path):
    # The tab renders reports on demand, so a run with none on disk still has it.
    finished_run(runs_dir(tmp_path), "r")
    assert 'href="/run/r/reports"' in make_client().get("/run/r/overview").text


def test_report_route_refuses_traversal(make_client, tmp_path):
    runs = runs_dir(tmp_path / "results")
    finished_run(runs, "r")
    _report(tmp_path / "results" / "reports" / "r", "outside", "Outside report", "pass")
    (tmp_path / "results" / "reports" / "secret.txt").write_text("secret")
    client = make_client(root=tmp_path / "results")
    assert client.get("/run/r/report/%2e%2e/secret.txt").status_code == 404
    assert client.get("/run/r/report/..%2Fsecret.txt").status_code == 404
    manifest = manifest_path(tmp_path / "results", "r").relative_to(tmp_path / "results")
    assert client.get(f"/run/r/report/%2e%2e/%2e%2e/{manifest.as_posix()}").status_code == 404
    (tmp_path / "results" / "reports" / "r" / "link.txt").symlink_to(
        tmp_path / "results" / "reports" / "secret.txt"
    )
    assert client.get("/run/r/report/link.txt").status_code == 404


# -- files ---------------------------------------------------------------------


def test_files_tab_lists_the_run_directory(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    name = manifest_path(tmp_path, "r").relative_to(run).as_posix()
    files = make_client().get("/run/r/files").text
    assert f'href="/run/r/file/{name}"' in files


def test_file_route_serves_in_run_paths(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    path = manifest_path(tmp_path, "r")
    response = make_client().get(f"/run/r/file/{path.relative_to(run).as_posix()}")
    assert response.status_code == 200 and response.content == path.read_bytes()


def test_file_route_refuses_traversal(make_client, tmp_path):
    # The client normalises a literal ``..`` away before sending; these encoded
    # forms reach the route with ``path == "../secret.txt"`` (checked by probe).
    finished_run(runs_dir(tmp_path), "r")
    (tmp_path / "secret.txt").write_text("secret")
    client = make_client()
    assert client.get("/run/r/file/..%2F..%2Fetc%2Fpasswd").status_code == 404
    assert client.get("/run/r/file/%2e%2e/secret.txt").status_code == 404
    assert client.get("/run/r/file/%2e%2e%2fsecret.txt").status_code == 404


def test_file_route_refuses_symlinks_out_of_the_run(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    (tmp_path / "secret.txt").write_text("secret")
    (run / "link.txt").symlink_to(tmp_path / "secret.txt")
    client = make_client()
    assert client.get("/run/r/file/link.txt").status_code == 404
    assert client.get("/run/r/view/link.txt").status_code == 404
    assert "link.txt" not in client.get("/run/r/files").text


def test_files_tab_lists_kinds_and_view_links(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    name = manifest_path(tmp_path, "r").relative_to(run).as_posix()
    files = make_client().get("/run/r/files").text
    assert f'href="/run/r/view/{name}"' in files and "JSON tree" in files
    assert f'href="/run/r/file/{name}"' in files
    assert "/preview/" not in files


def test_view_route_json_tree_links_topology(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    patch_manifest(tmp_path, "r", topology={"topology_artifact": "topology.json"})
    (run / "topology.json").write_text("{}")
    name = manifest_path(tmp_path, "r").relative_to(run).as_posix()
    response = make_client().get(f"/run/r/view/{name}")
    page = response.text
    assert response.status_code == 200
    assert 'href="/run/r/view/topology.json"' in page
    assert parse(page).find(role="heading", name="r").tag == "h1"  # the run's header
    current = _tabs(page).find(role="link", name="Files")
    assert current.attrs["href"] == "/run/r/files" and current.attrs["aria-current"] == "page"
    assert 'hx-trigger="every' not in page


def test_view_route_text_switch(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    name = manifest_path(tmp_path, "r").relative_to(run).as_posix()
    page = parse(make_client().get(f"/run/r/view/{name}?view=text").text)
    switch = page.find(role="group", name="File view")
    assert switch.find(role="link", name="Text").attrs["aria-current"] == "page"
    assert "aria-current" not in switch.find(role="link", name="Tree").attrs
    assert page.find_all(tag="pre") and not page.find_all(tag="details")


def test_view_route_tables(make_client, tmp_path):
    run = finished_run(
        runs_dir(tmp_path),
        "r",
        timeseries=pd.DataFrame(
            {"metric": ["rx"], "timestamp": [1], "value": [2.0], "node": ["s"], "interface": ["e"]}
        ),
        artifacts={"t_kind": pd.DataFrame({"a": ["<b>x</b>"], "b": [1]})},
    )
    (run / "bad.csv").write_text("a,b\n1,2,3\n")
    client = make_client()
    html = client.get("/run/r/view/timeseries.parquet").text
    assert "rx" in parse(html).find(role="table").text
    html = client.get("/run/r/view/artifacts/t_kind.csv").text
    assert "<b>x</b>" in parse(html).find(role="table").text  # shown as text
    assert "&lt;b&gt;x&lt;/b&gt;" in html and "<b>x</b>" not in html
    response = client.get("/run/r/view/bad.csv")
    assert response.status_code == 200
    page = parse(response.text)
    assert [n for n in page.find_all(role="status") if "Cannot read this table" in n.text]
    assert not page.find_all(role="table")


def test_sortable_headers_draw_the_sort_direction_as_icons(make_client, tmp_path):
    # app.js sets aria-sort on the clicked header; the stylesheet shows the matching
    # arrow. They are Lucide icons, decorative: aria-sort already says the direction.
    run = finished_run(runs_dir(tmp_path), "r")
    (run / "t.csv").write_text("a,b\n1,2\n")
    table = parse(make_client().get("/run/r/view/t.csv").text).find(role="table")
    headers = table.find_all(tag="th")
    assert [h.text[0] for h in headers] == ["a", "b"]  # name, then its type
    for th in headers:
        # I2: each header sorts from the keyboard: a button named by the column, in the th
        # that carries aria-sort.
        (button,) = th.find_all(role="button")
        assert button.name == th.children[0].text and button.attrs["type"] == "button"
        assert "sort-btn" in button.attrs["class"].split()
        icons = button.find_all(tag="svg")
        assert [i.find_all(tag="use")[0].attrs["href"].rsplit("#", 1)[1] for i in icons] == [
            "arrow-up",
            "arrow-down",
        ]
        assert all(i.attrs["aria-hidden"] == "true" for i in icons)
        assert "aria-sort" not in th.attrs  # nothing is sorted until a header is clicked


def test_sort_icon_shows_on_hover_and_when_active():
    """DL 5.6: a sortable header shows its sort icon on hover and when active. Hovered,
    an unsorted header shows the arrow a click gives (ascending); the icon's box is
    reserved, so the header does not move when the arrow appears."""
    from tests.test_design_tokens import APP_CSS, _decl, _selector_rules

    rules = _selector_rules(APP_CSS.read_text())
    shown = [
        s
        for s, d in rules
        if d.get("display") == "inline-block" and s.endswith(".sort-icon svg.icon:first-child")
    ]
    assert "table.sortable th[data-col]:not([aria-sort]):hover .sort-icon svg.icon:first-child" in (
        shown
    )
    # The same arrow on keyboard focus (I2): the button's ring and the icon together.
    assert (
        "table.sortable th[data-col]:not([aria-sort]) .sort-btn:focus-visible"
        " .sort-icon svg.icon:first-child"
    ) in shown
    assert 'table.sortable th[aria-sort="ascending"] .sort-icon svg.icon:first-child' in shown
    assert _decl(rules, "table.sortable .sort-icon", "min-width") == "var(--icon-sm)"


def test_sort_button_is_reset_and_takes_the_token_ring():
    from tests.test_design_tokens import APP_CSS, _decl, _selector_rules

    rules = _selector_rules(APP_CSS.read_text())
    reset = {
        "font": "inherit",
        "color": "inherit",
        "background": "none",
        "border": "0",
        "padding": "0",
        "text-align": "inherit",
        "cursor": "pointer",
    }
    assert {k: _decl(rules, ".sort-btn", k) for k in reset} == reset
    assert _decl(rules, ".sort-btn:focus-visible", "outline") == "2px solid var(--focus-ring)"


def test_view_route_shows_yaml_and_logs_inline(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    (run / "binding.yaml").write_text("a: 1\n")
    (run / "fabricgym.log").write_text("INFO started\n")
    client = make_client()
    for name in ("binding.yaml", "fabricgym.log"):
        response = client.get(f"/run/r/view/{name}")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert "content-disposition" not in response.headers


def test_view_route_escapes_everything(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    (run / "x.json").write_text(json.dumps({"<script>a</script>": "<img src=x onerror=1>"}))
    (run / "x.log").write_text("<script>b</script>\n")
    (run / "x.csv").write_text("<i>h</i>,b\n1,2\n")
    client = make_client()
    for name in ("x.json", "x.json?view=text", "x.log", "x.csv"):
        page = client.get(f"/run/r/view/{name}").text
        for raw in ("<script>a", "<script>b", "<img src=x", "<i>h</i>"):
            assert raw not in page, (name, raw)
    assert "&lt;script&gt;a" in client.get("/run/r/view/x.json").text


def test_view_route_404s(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    (tmp_path / "secret.txt").write_text("secret")
    (run / "link.txt").symlink_to(tmp_path / "secret.txt")
    client = make_client()
    for path in ("missing.json", "..%2F..%2Fetc%2Fpasswd", "a%00b.json", "link.txt"):
        assert client.get(f"/run/r/view/{path}").status_code == 404, path
    # one segment is a tab, several are a viewer path: no collision
    assert client.get("/run/r/view/a/b.json").status_code == 404


def test_download_flag_sets_attachment(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    name = manifest_path(tmp_path, "r").relative_to(run).as_posix()
    client = make_client()
    down = client.get(f"/run/r/file/{name}?download=1")
    assert down.headers["content-disposition"].startswith("attachment")
    assert name in down.headers["content-disposition"]
    inline = client.get(f"/run/r/file/{name}")
    assert "attachment" not in inline.headers.get("content-disposition", "")
    for response in (down, inline):
        assert "content-security-policy" in response.headers


def test_preview_route_is_gone(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    (run / "timeseries.parquet").write_bytes(b"x")
    assert make_client().get("/run/r/preview/timeseries.parquet").status_code == 404


def test_overview_manifest_tree_highlighted(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r")
    assert 'class="tok-key"' in make_client().get("/run/r/overview").text


def test_overview_manifest_too_large_links_to_the_viewer(make_client, tmp_path, monkeypatch):
    from fabricgym_studio import run_routes
    from fabricgym_studio.file_view import TooLarge

    def too_large(*args, **kwargs):
        raise TooLarge

    run = finished_run(runs_dir(tmp_path), "r")
    name = manifest_path(tmp_path, "r").relative_to(run).as_posix()
    monkeypatch.setattr(run_routes, "build_tree", too_large)
    page = make_client().get("/run/r/overview").text
    tree = parse(page)
    assert "The manifest is too large to draw." in tree.text
    assert tree.find(role="link", name="Open it in the viewer").attrs["href"] == (
        f"/run/r/view/{name}"
    )
    assert f"/run/r/file/{name}" not in page
    assert not tree.find_all(tag="details")  # no tree drawn


def test_awkward_run_id_and_file_name_round_trip(make_client, tmp_path):
    run_id = "r #%1 x"
    name = 'a b#?%&<x>"\u00e9.json'
    run = finished_run(runs_dir(tmp_path), run_id)
    (run / name).write_text(json.dumps({"k": "<i>v</i>"}))
    (run / "index.json").write_text(json.dumps({"see": name}))
    rid = quote(run_id, safe="")
    qname = quote(name)
    client = make_client()

    files = client.get(f"/run/{rid}/files").text
    assert f'href="/run/{rid}/view/{qname}"' in files
    assert "<x>" not in files  # the name is escaped where it is shown

    response = client.get(f"/run/{rid}/view/{qname}")
    assert response.status_code == 200
    page = response.text
    tree = parse(page)
    crumbs = tree.find(role="navigation", name="File path")
    assert crumbs.find_all(role="link")[0].attrs["href"] == f"/run/{rid}/files"  # the root
    assert crumbs.find(text=name).attrs["aria-current"] == "page"  # the file, as text
    assert tree.find(role="link", name="Raw").attrs["href"] == f"/run/{rid}/file/{qname}"
    assert tree.find(role="link", name="Download").attrs["href"] == (
        f"/run/{rid}/file/{qname}?download=1"
    )
    assert "<x>" not in page and "<i>v</i>" not in page

    tree = client.get(f"/run/{rid}/view/index.json").text
    assert f'href="/run/{rid}/view/{qname}"' in tree  # the in-tree link

    raw = client.get(f"/run/{rid}/file/{qname}?download=1")
    assert raw.status_code == 200
    assert "filename*=" in raw.headers["content-disposition"]
    assert client.get(f"/run/{rid}/file/{qname}").status_code == 200


# -- malformed input never 500s ------------------------------------------------


def test_compare_frame_failure_is_an_error_card(make_client, tmp_path):
    # compare_frame groups by run_id and the time column; a frame without
    # run_id makes it raise, which must become this panel's error card.
    _gpu_run(runs_dir(tmp_path))
    no_run_id = Panel(
        id="test.norunid",
        title="No run id",
        tab="GPU",
        sql=(
            "SELECT TimeUnix AS t, Value AS value FROM otel.otel_metrics_gauge "
            "WHERE has({run_ids:Array(String)}, run_id)"
        ),
        chart=LineSpec(title="No run id", x="t", y="value", source_key="panel"),
        requires=_GPU,
        time_column="t",
    )
    response = make_client(panels=[no_run_id]).get(
        "/partials/panel/test.norunid?runs=r&mode=compare"
    )
    assert response.status_code == 200 and len(_panel_errors(response.text)) == 1


def test_nul_in_a_file_path_is_404(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r")
    client = make_client()
    assert client.get("/run/r/file/a%00b").status_code == 404
    assert client.get("/run/r/view/a%00b.csv").status_code == 404


def test_unmatched_api_paths_404_as_json(make_client, tmp_path):
    client = make_client()
    response = client.get("/api/nope")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert "detail" in response.json()
    page = client.get("/nope")
    assert page.status_code == 404
    html = parse(page.text)
    assert html.find(role="heading", name="Not Found").tag == "h1"
    (alert,) = html.find(tag="main").find_all(role="alert")  # a danger banner holding the detail
    assert alert.find(tag="p").text == "/nope"  # its title; its action is the way back
    assert alert.text == "/nope" + "Back to Test Runs"  # the title and the action, nothing else
    assert alert.find(role="link", name="Back to Test Runs").attrs["href"] == "/"


# -- an unreadable OTel table --------------------------------------------------


def _unreadable_gauge(run):
    """A gauge Parquet whose TimeUnix cannot be read as the declared DateTime64."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    otel = run / "telemetry" / "otel"
    otel.mkdir(parents=True, exist_ok=True)
    table = pa.table(
        {"TimeUnix": ["not-a-time", "x"], "MetricName": ["a", "b"], "Value": [1.0, 2.0]}
    )
    pq.write_table(table, otel / "otel_metrics_gauge.parquet")


def test_unreadable_otel_table_degrades_the_run_page(make_client, tmp_path):
    _unreadable_gauge(finished_run(runs_dir(tmp_path), "bad"))
    _gpu_run(runs_dir(tmp_path), "good")
    client = make_client()
    overview = client.get("/run/bad/overview")
    assert overview.status_code == 200
    assert "Telemetry could not be read" in overview.text
    assert "TimeUnix" in overview.text
    assert client.get("/run/bad/gpu").status_code == 404  # panels are ineligible, not a 400
    for tab in ("timeseries", "reports", "files"):
        assert client.get(f"/run/bad/{tab}").status_code in (200, 404)
    assert client.get("/run/good/gpu").status_code == 200  # a sibling run is unaffected
    assert "Telemetry could not be read" not in client.get("/run/good/overview").text
    assert client.get("/partials/runs").status_code == 200


def test_failed_probe_is_not_cached_as_finished(make_client, tmp_path, monkeypatch):
    _unreadable_gauge(finished_run(runs_dir(tmp_path), "bad"))
    finished_run(runs_dir(tmp_path), "good")
    client = make_client()
    assert "Telemetry could not be read" in client.get("/run/bad/overview").text
    assert client.get("/run/good/overview").status_code == 200
    service, probes = client.app.state.service, client.app.state.probes
    queried: list[object] = []
    real = service.query

    def counted(*args, **kwargs):
        queried.append(kwargs.get("run_ids"))
        return real(*args, **kwargs)

    monkeypatch.setattr(service, "query", counted)
    probes.get(service, service.entries(["good"]))
    assert queried == []  # a successful finished probe is served from the cache
    probes.get(service, service.entries(["bad"]))
    assert queried  # the failed one is probed again


# -- the Timeseries tab flags the row cap ----------------------------------------


def test_timeseries_tab_shows_the_row_cap_banner(make_client, tmp_path):
    from datetime import datetime

    t0 = int(datetime.fromisoformat("2026-10-01T10:00:00+00:00").timestamp() * 1000)
    finished_run(
        runs_dir(tmp_path),
        "r",
        timeseries=pd.DataFrame(
            {
                "metric": ["m", "m"],
                "timestamp": [t0, t0 + 60_000],
                "value": [1.0, 2.0],
                "node": ["n", "n"],
                "interface": ["i", "i"],
            }
        ),
    )
    capped = make_client(row_cap=1).get("/run/r/timeseries", params={"metric": "m"})
    assert capped.status_code == 200 and "Row cap hit" in capped.text


def test_timeseries_tab_without_truncation_has_no_banner(make_client, tmp_path):
    finished_run(
        runs_dir(tmp_path),
        "r",
        timeseries=pd.DataFrame(
            {"metric": ["m"], "timestamp": [1], "value": [1.0], "node": ["n"], "interface": ["i"]}
        ),
    )
    page = make_client().get("/run/r/timeseries", params={"metric": "m"})
    assert page.status_code == 200 and "Row cap hit" not in page.text


# -- degraded probes keep the run's own window -----------------------------------


def test_degraded_probe_keeps_the_manifest_window(make_client, tmp_path):
    from datetime import datetime

    from fabricgym.reporting import ProbeCache

    _unreadable_gauge(finished_run(runs_dir(tmp_path), "bad"))
    client = make_client()
    service = client.app.state.service
    probe = ProbeCache().get(service, service.entries(["bad"]))["bad"]
    assert probe.error is not None
    start = datetime.fromisoformat("2026-10-01T10:00:00+00:00").timestamp() * 1000
    assert probe.start_ms == int(start) and probe.end_ms == int(start) + 300_000


# -- finished runs stop polling -------------------------------------------------

_HTMX = {"HX-Request": "true"}
_GPU_PARTIAL = "/partials/panel/fabricgym.gpu_utilization?runs={}&mode={}"


def test_finished_run_partial_tells_htmx_to_stop_polling(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path), "r")
    response = make_client().get(_GPU_PARTIAL.format("r", "run"), headers=_HTMX)
    assert response.status_code == 286  # htmx cancels the element's polling and still swaps
    assert "GPU" in response.text


def test_live_run_partial_keeps_polling(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path), "r", live=True)
    response = make_client().get(_GPU_PARTIAL.format("r", "run"), headers=_HTMX)
    assert response.status_code == 200


def test_compare_partial_polls_while_any_run_is_live(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path), "done")
    _gpu_run(runs_dir(tmp_path), "going", live=True)
    client = make_client()
    mixed = client.get(_GPU_PARTIAL.format("done,going", "compare"), headers=_HTMX)
    assert mixed.status_code == 200


def test_non_htmx_clients_get_a_plain_200(make_client, tmp_path):
    _gpu_run(runs_dir(tmp_path), "r")
    assert make_client().get(_GPU_PARTIAL.format("r", "run")).status_code == 200


# -- the viewer reads only the rows they show ---------------------------------------


def test_parquet_preview_reads_one_batch_not_the_file(make_client, tmp_path, monkeypatch):
    import pyarrow as pa
    import pyarrow.parquet as pq

    from fabricgym_studio import file_view

    run = finished_run(runs_dir(tmp_path), "r")
    pq.write_table(pa.table({"n": list(range(250))}), run / "big.parquet", row_group_size=50)
    monkeypatch.setattr(
        file_view.pq, "read_table", lambda *a, **k: pytest.fail("read the whole file")
    )
    page = make_client().get("/run/r/view/big.parquet").text
    assert page.count("<tr><td>") == 100 and "<td>99</td>" in page and "<td>100</td>" not in page


def test_csv_preview_reads_incrementally(make_client, tmp_path, monkeypatch):
    from fabricgym_studio import file_view

    run = finished_run(runs_dir(tmp_path), "r")
    (run / "big.csv").write_text("n\n" + "\n".join(str(i) for i in range(250)) + "\n")
    monkeypatch.setattr(
        file_view.pacsv, "read_csv", lambda *a, **k: pytest.fail("read the whole file")
    )
    page = make_client().get("/run/r/view/big.csv").text
    assert page.count("<tr><td>") == 100 and "<td>99</td>" in page and "<td>100</td>" not in page


def test_empty_parquet_preview_shows_its_columns(make_client, tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq

    run = finished_run(runs_dir(tmp_path), "r")
    pq.write_table(pa.table({"only": pa.array([], pa.int64())}), run / "empty.parquet")
    response = make_client().get("/run/r/view/empty.parquet")
    assert response.status_code == 200 and ">only<" in response.text


# -- Files tolerates entries vanishing mid-listing --------------------------------


def test_files_skips_an_entry_that_vanishes_mid_listing(make_client, tmp_path, monkeypatch):
    from pathlib import Path

    run = finished_run(runs_dir(tmp_path), "r")
    (run / "vanishing.parquet").write_bytes(b"x")
    (run / "kept.txt").write_text("k")
    real_stat = Path.stat

    def stat(self, *args, **kwargs):
        if self.name == "vanishing.parquet":
            raise FileNotFoundError(self)
        return real_stat(self, *args, **kwargs)

    client = make_client()
    monkeypatch.setattr(Path, "stat", stat)
    response = client.get("/run/r/files")
    assert response.status_code == 200
    assert "kept.txt" in response.text and "vanishing.parquet" not in response.text


def test_static_assets_define_viewer_styles(make_client):
    client = make_client()
    css = client.get("/static/app.css").text
    tokens = client.get("/static/tokens.css").text
    js = client.get("/static/app.js").text
    assert tokens.count("--tok-string:") == 2  # declared in the light and dark blocks
    assert ".file-text" in css
    assert "data-tree-toggle" in js and "sortable" in js


def test_view_page_renders_breadcrumbs(make_client, tmp_path):
    run = finished_run(runs_dir(tmp_path), "r")
    (run / "plugins" / "p").mkdir(parents=True)
    (run / "plugins" / "p" / "x.json").write_text("{}")
    page = make_client().get("/run/r/view/plugins/p/x.json").text
    nav = parse(page).find(role="navigation", name="File path")
    assert nav.find_all(role="link")[0].attrs["href"] == "/run/r/files"
    crumbs = [
        n.text for n in nav.children if isinstance(n, Node) and n.attrs.get("aria-hidden") != "true"
    ]
    assert crumbs[-3:] == ["plugins", "p", "x.json"]


_DOCS_HREF = (
    "https://github.com/Keysight/fabricgym-studio/blob/main/fabricgym_studio/docs/usage.md#plugins"
)


def _plugin_banners(page: str) -> list[Node]:
    """The plugin warnings: warning banners naming a plugin, in document order."""
    return [
        n
        for n in parse(page).find_all(role="status")
        if n.find_all(role="link", name="How to add a plugin to Studio")
    ]


def _before_tabs(page: str, node: Node) -> bool:
    order = list(node.root.iter())
    tabs = next(n for n in order if n.role == "navigation" and n.name == "Run views")
    return order.index(node) < order.index(tabs)


def _plugin_run(tmp_path, version="0.10.0", name="fabricgym-kaidcb"):
    series = pd.DataFrame(
        {"metric": ["rx"], "timestamp": [1], "value": [2.0], "node": ["s"], "interface": ["e"]}
    )
    run = finished_run(runs_dir(tmp_path), "r", timeseries=series)
    patch_manifest(
        tmp_path,
        "r",
        plugin_owners={"fabricgym.kaidcb": name},
        environment={"plugins": [{"name": name, "version": version, "editable": False}]},
    )
    return run


@pytest.mark.parametrize("tab", ["overview", "timeseries", "reports", "files"])
def test_banner_on_every_tab(make_client, tmp_path, tab):
    _plugin_run(tmp_path)
    client = make_client(installed_plugins={}, namespaces=frozenset())
    page = client.get(f"/run/r/{tab}").text
    (banner,) = _plugin_banners(page)
    assert "fabricgym-kaidcb" in banner.text and "isn't installed in Studio" in banner.text
    assert _before_tabs(page, banner)


def test_banner_text_and_link(make_client, tmp_path):
    _plugin_run(tmp_path)
    page = make_client(installed_plugins={}, namespaces=frozenset()).get("/run/r/overview").text
    (banner,) = _plugin_banners(page)
    assert (
        "This run was made with fabricgym-kaidcb 0.10.0, which isn't installed in "
        "Studio. Its reports and charts may be missing data."
    ) in banner.text
    assert banner.find(role="link", name="How to add a plugin to Studio").attrs["href"] == (
        _DOCS_HREF
    )
    assert "uv tool" not in banner.text


def test_no_banner_when_plugin_installed(make_client, tmp_path):
    _plugin_run(tmp_path)
    client = make_client(installed_plugins={"fabricgym-kaidcb": "0.10.1"}, namespaces=frozenset())
    assert not _plugin_banners(client.get("/run/r/overview").text)


def test_incompatible_banner_names_both_versions(make_client, tmp_path):
    _plugin_run(tmp_path, version="0.11.0")
    client = make_client(installed_plugins={"fabricgym-kaidcb": "0.10.0"}, namespaces=frozenset())
    (banner,) = _plugin_banners(client.get("/run/r/overview").text)
    assert (
        "This run was made with fabricgym-kaidcb 0.11.0; Studio has 0.10.0. "
        "Its reports and charts may be missing data."
    ) in banner.text


def test_no_banner_when_studio_has_a_newer_plugin(make_client, tmp_path):
    _plugin_run(tmp_path, version="0.11.0")
    client = make_client(installed_plugins={"fabricgym-kaidcb": "0.12.0"}, namespaces=frozenset())
    assert not _plugin_banners(client.get("/run/r/overview").text)


def test_namespace_banner_and_escaping(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r")
    patch_manifest(tmp_path, "r", plugin_owners={"acme.<i>x": None})
    page = make_client(installed_plugins={}, namespaces=frozenset()).get("/run/r/overview").text
    (banner,) = _plugin_banners(page)
    assert "the acme.<i>x plugin, which isn't installed in Studio." in banner.text
    assert "acme.&lt;i&gt;x" in page and "<i>x" not in page
