import re
from pathlib import Path

import pandas as pd
import pytest
from fabricgym.runs import runs_dir
from fabricgym.testing import T0_NS, finished_run, write_gauge, write_logs

from tests.a11y import Node, ancestors, field_label, parse
from tests.conftest import editor_text

pytestmark = pytest.mark.unit

STATIC = Path(__file__).resolve().parents[1] / "fabricgym_studio" / "static"


def _run_chips(page: str) -> list[Node]:
    return parse(page).find(role="navigation", name="Runs").find_all(role="link")


def _plugin_banners(page: str) -> list[Node]:
    return [
        n
        for n in parse(page).find_all(role="status")
        if n.find_all(role="link", name="How to add a plugin to Studio")
    ]


def _runs(base):
    a = finished_run(base, "a")
    write_gauge(a, {"system.gpu.utilization": [(T0_NS, 0.5, {"gpu": "0"})]})
    b = finished_run(base, "b")
    write_gauge(b, {"system.gpu.utilization": [(T0_NS + 86_400 * 10**9, 0.9, {"gpu": "0"})]})
    write_logs(b, [(T0_NS, "INFO", "only b logs")])


def test_checkbox_form_redirects_to_first_tab(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    client = make_client()
    first = client.get("/compare?run=a&run=b", follow_redirects=False)
    assert first.status_code == 303
    second = client.get(first.headers["location"], follow_redirects=False)
    assert second.headers["location"] == "/compare/gpu?runs=a,b"


def test_request_order_is_kept_not_scan_order(make_client, tmp_path):
    # The catalog scans newest first (b before a); the request order must win.
    _runs(runs_dir(tmp_path))
    client = make_client()
    scan = [e.run_id for e in client.app.state.service.entries()]
    assert scan == ["b", "a"]
    redirect = client.get("/compare/auto?runs=a,b", follow_redirects=False)
    assert redirect.headers["location"] == "/compare/gpu?runs=a,b"
    flipped = client.get("/compare/auto?runs=b,a", follow_redirects=False)
    assert flipped.headers["location"] == "/compare/gpu?runs=b,a"
    page = client.get("/compare/gpu?runs=b,a").text
    assert 'href="/compare/logs?runs=b,a"' in page
    assert "/sql?runs=b,a" in page
    assert "/partials/panel/fabricgym.gpu_utilization?runs=b,a&amp;mode=compare" in page
    assert parse(page).find(role="heading", name="Compare 2 Runs").tag == "h1"
    # One chip per run, in request order, each linking to its run.
    chips = _run_chips(page)
    assert [c.attrs["title"] for c in chips] == ["b", "a"]
    assert chips[0].attrs["href"] == "/run/b" and chips[0].text.startswith("b-name ")


def test_fewer_than_two_runs_is_400(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    assert make_client().get("/compare/gpu?runs=a").status_code == 400


@pytest.mark.parametrize("runs", ["a,", "a,,b", "a,nope", ",a,b", "a,a"])
def test_empty_unknown_or_duplicate_ids_are_400(make_client, tmp_path, runs):
    _runs(runs_dir(tmp_path))
    assert make_client().get(f"/compare/gpu?runs={runs}").status_code == 400


def test_comma_inside_an_id_is_400(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    finished_run(runs_dir(tmp_path), "c,d")
    # %2C decodes to a comma after query parsing: indistinguishable from a separator,
    # so it surfaces as unknown ids.
    assert make_client().get("/compare/gpu?runs=a,c%2Cd").status_code == 400


def test_tabs_are_the_union(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    page = make_client().get("/compare/gpu?runs=a,b").text
    assert 'href="/compare/gpu?runs=a,b"' in page and 'href="/compare/logs?runs=a,b"' in page
    assert "/sql?runs=a,b" in page


def test_ampersand_in_an_id_is_percent_encoded(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    odd = finished_run(runs_dir(tmp_path), "x&y=1#z")
    write_gauge(odd, {"system.gpu.utilization": [(T0_NS, 0.5, {"gpu": "0"})]})
    client = make_client()
    page = client.get("/compare/gpu?runs=a,x%26y%3D1%23z").text
    assert "runs=a,x%26y%3D1%23z" in page
    assert "runs=a,x&" not in page and "runs=a,x#" not in page  # headings may show the id as text
    assert "?runs=a,x%26y%3D1%23z&amp;mode=compare" in page


def test_overlay_names_both_runs(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    html = make_client().get("/partials/panel/fabricgym.gpu_utilization?runs=a,b&mode=compare").text
    compact = html.replace(" ", "")
    assert '"name":"a"' in compact and '"name":"b"' in compact
    assert "gpu0" not in compact  # per-GPU series are averaged away


def test_panel_eligible_for_one_run_names_the_other(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    html = make_client().get("/partials/panel/fabricgym.logs?runs=a,b&mode=compare").text
    assert "only b logs" in html and "No data for: a" in html


def test_panel_with_no_data_in_any_run_still_names_them(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    c = finished_run(runs_dir(tmp_path), "c")
    write_gauge(c, {"system.gpu.utilization": [(T0_NS, 0.5, {"gpu": "0"})]})
    html = make_client().get("/partials/panel/fabricgym.logs?runs=a,c&mode=compare").text
    assert "No data for: a, c" in html or "No data for: c, a" in html


def test_checkboxes_carry_the_run_id_the_script_reads(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    html = make_client().get("/partials/runs").text
    box = parse(html).find(role="checkbox", name="Pick a")
    assert box.attrs["name"] == "run" and box.attrs["value"] == "a"
    assert "run-pick" in box.attrs["class"].split()  # the script's hook
    script = (STATIC / "app.js").read_text()
    assert "input.run-pick" in script and ".value" in script
    assert "htmx:afterSwap" in script


def test_duplicate_run_params_are_deduped_in_order(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    first = make_client().get("/compare?run=a&run=b&run=a", follow_redirects=False)
    assert first.headers["location"] == "/compare/auto?runs=a,b"


def test_script_submits_the_selection_set_as_hidden_inputs():
    script = (STATIC / "app.js").read_text()
    assert '"submit"' in script and 'type = "hidden"' in script and 'name = "run"' in script


def _trace_names(html):
    import json

    blob = re.search(r"Plotly\.newPlot\(\s*\"[^\"]+\",\s*(\[.*?\]),\s*\{", html, re.S)
    assert blob, html[:500]
    return [t["name"] for t in json.loads(blob.group(1))]


def test_traces_follow_request_order(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    client = make_client()
    url = "/partials/panel/fabricgym.gpu_utilization?runs={}&mode=compare"
    assert _trace_names(client.get(url.format("a,b")).text) == ["a", "b"]
    assert _trace_names(client.get(url.format("b,a")).text) == ["b", "a"]


def test_missing_list_follows_request_order(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    for rid in ("c", "d"):
        write_gauge(
            finished_run(runs_dir(tmp_path), rid), {"system.gpu.utilization": [(T0_NS, 0.5, {})]}
        )
    html = make_client().get("/partials/panel/fabricgym.logs?runs=c,d,b&mode=compare").text
    assert "No data for: c, d" in html


def _ts(metric_values: dict[str, list[tuple[int, float]]]) -> pd.DataFrame:
    """A timeseries.parquet frame: per metric, (timestamp_ms, value) rows on one series."""
    rows = [
        {"metric": m, "timestamp": t, "value": v, "node": "leaf1", "interface": "Ethernet0"}
        for m, points in metric_values.items()
        for t, v in points
    ]
    return pd.DataFrame(rows)


# 2026-10-01T10:00:00Z, the default `finished_run` start.
START_MS = 1_790_848_800_000


def _ts_runs(base):
    finished_run(base, "a", timeseries=_ts({"m1": [(START_MS, 1.0), (START_MS + 60_000, 3.0)]}))
    finished_run(base, "b", timeseries=_ts({"m2": [(START_MS, 5.0)]}))


def test_runs_without_otel_land_on_timeseries(make_client, tmp_path):
    _ts_runs(runs_dir(tmp_path))
    redirect = make_client().get("/compare/auto?runs=a,b", follow_redirects=False)
    assert redirect.status_code == 303
    assert redirect.headers["location"] == "/compare/timeseries?runs=a,b"


def test_timeseries_picker_lists_the_union_of_metrics(make_client, tmp_path):
    _ts_runs(runs_dir(tmp_path))
    page = make_client().get("/compare/timeseries?runs=a,b").text
    assert '<option value="m1"' in page and '<option value="m2"' in page
    assert "Pick a metric" in page


def test_timeseries_card_draws_one_line_per_run_and_names_missing(make_client, tmp_path):
    _ts_runs(runs_dir(tmp_path))
    client = make_client()
    page = client.get("/compare/timeseries?runs=a,b&metric=m1").text
    assert "/partials/compare-timeseries?runs=a,b&amp;metric=m1" in page
    card = client.get("/partials/compare-timeseries?runs=a,b&metric=m1").text
    assert _trace_names(card) == ["a"]  # one averaged line, named by run id
    assert "No data for: b" in card  # b lacks m1 and is named


def test_timeseries_tab_order_sits_before_logs(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "a", timeseries=_ts({"m1": [(START_MS, 1.0)]}))
    b = finished_run(runs_dir(tmp_path), "b", timeseries=_ts({"m1": [(START_MS, 2.0)]}))
    write_logs(b, [(T0_NS, "INFO", "b logs")])
    page = make_client().get("/compare/timeseries?runs=a,b").text
    assert page.index('href="/compare/timeseries?') < page.index('href="/compare/logs?')


def test_unreadable_timeseries_still_renders_with_an_error_card_and_reports_link(
    make_client, tmp_path
):
    _ts_runs(runs_dir(tmp_path))
    (runs_dir(tmp_path) / "b" / "timeseries.parquet").write_bytes(b"not a parquet file")
    client = make_client()
    r = client.get("/compare/timeseries?runs=a,b")
    assert r.status_code == 200
    assert "Timeseries could not be read" in r.text
    assert 'href="/compare/reports?runs=a,b"' in r.text


def test_timeseries_partial_error_card_does_not_list_every_run_as_missing(make_client, tmp_path):
    _ts_runs(runs_dir(tmp_path))
    (runs_dir(tmp_path) / "b" / "timeseries.parquet").write_bytes(b"not a parquet file")
    card = make_client().get("/partials/compare-timeseries?runs=a,b&metric=m1").text
    assert "No data for" not in card


def _open_in_sql(page: str) -> str:
    """The compare page's Open in SQL href, HTML-unescaped."""

    return parse(page).find(role="link", name="Open in SQL").attrs["href"]


def _run_sample(client, href: str) -> tuple[str, str]:
    """Follow Open in SQL, then run the prefilled query over the picked runs."""
    from urllib.parse import parse_qs, urlsplit

    sql_page = client.get(href)
    assert sql_page.status_code == 200
    sql = editor_text(sql_page.text)
    runs = parse_qs(urlsplit(href).query)["runs"][0]
    result = client.post(
        "/partials/sql-result", data={"sql": sql, "scope": "picked", "runs": runs}
    ).text
    return sql, result


def test_open_in_sql_prefills_a_per_run_timeseries_summary(make_client, tmp_path):
    _ts_runs(runs_dir(tmp_path))
    client = make_client()
    href = _open_in_sql(client.get("/compare/timeseries?runs=a,b").text)
    sql, result = _run_sample(client, href)
    assert "FROM run.timeseries" in sql and "GROUP BY metric, run_id" in sql
    assert "error" not in result.lower()
    # a has m1 (two samples, 1.0 and 3.0); b has m2 — each run's rows, side by side.
    assert ">m1<" in result and ">m2<" in result and ">a<" in result and ">b<" in result


def test_open_in_sql_prefills_run_runs_for_runs_without_timeseries(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "a")
    finished_run(runs_dir(tmp_path), "b")
    client = make_client()
    href = _open_in_sql(client.get("/compare/reports?runs=a,b").text)
    sql, result = _run_sample(client, href)
    assert "FROM run.runs" in sql
    assert "error" not in result.lower()
    assert ">a<" in result and ">b<" in result


def test_open_in_sql_keeps_the_run_selection(make_client, tmp_path):
    _ts_runs(runs_dir(tmp_path))
    href = _open_in_sql(make_client().get("/compare/timeseries?runs=b,a").text)
    from urllib.parse import parse_qs, urlsplit

    assert parse_qs(urlsplit(href).query)["runs"] == ["b,a"]


def test_timeseries_card_show_sql_opens_its_bound_query(make_client, tmp_path):
    """The card's header row carries Show SQL (the polled body does not): it opens the
    chart's query bound to its metric and runs, as the body's own link once did."""
    _ts_runs(runs_dir(tmp_path))
    client = make_client()
    card = _polled_card(
        client.get("/compare/timeseries?runs=a,b&metric=m1").text,
        "/partials/compare-timeseries?runs=a,b&metric=m1",
    )
    head = _card_head(card)
    assert head.find(role="heading").text == "m1"
    href = head.find(role="link", name="Show SQL").attrs["href"]
    assert href.startswith("/sql?")
    page = client.get(href)
    assert page.status_code == 200  # not a 404 for the unregistered compare panel
    sql = editor_text(page.text)
    assert "FROM run.timeseries" in sql and "'m1'" in sql and "'a'" in sql
    # Bound, not the template: its run set and bucket are values. (COMPARE_TS_SQL takes no
    # window, so "{start_ms" could never fail here; "{bucket" and "{run_ids" can.)
    assert "{run_ids" not in sql and "{bucket" not in sql and "{metric" not in sql
    partial = parse(client.get("/partials/compare-timeseries?runs=a,b&metric=m1").text)
    assert not partial.find_all(role="heading")
    assert not partial.find_all(role="link", name="Show SQL")


def test_timeseries_metric_picker_is_a_labelled_autosubmit_field(make_client, tmp_path):
    _ts_runs(runs_dir(tmp_path))
    page = parse(make_client().get("/compare/timeseries?runs=a,b").text)
    (select,) = [n for n in page.iter() if n.tag == "select" and n.attrs["name"] == "metric"]
    assert field_label(select) == "Metric"
    assert "data-autosubmit" in select.attrs
    assert not [k for k in select.attrs if k.startswith("on")]


# -- plugin banner ---------------------------------------------------------------


def test_compare_banner_names_only_the_affected_run(make_client, tmp_path):
    from tests.conftest import patch_manifest

    base = runs_dir(tmp_path)
    a = finished_run(base, "a")
    write_gauge(a, {"system.gpu.utilization": [(T0_NS, 0.5, {"gpu": "0"})]})
    b = finished_run(base, "b")
    write_gauge(b, {"system.gpu.utilization": [(T0_NS, 0.9, {"gpu": "0"})]})
    patch_manifest(
        tmp_path,
        "a",
        plugin_owners={"fabricgym.kaidcb": "fabricgym-kaidcb"},
        environment={
            "plugins": [{"name": "fabricgym-kaidcb", "version": "0.10.0", "editable": False}]
        },
    )
    client = make_client(installed_plugins={}, namespaces=frozenset())
    page = client.get("/compare/gpu?runs=a,b").text
    (banner,) = _plugin_banners(page)
    # the line carries the label the header chip shows for run "a"
    (chip,) = [c for c in _run_chips(page) if c.attrs["title"] == "a"]
    label = chip.children[0].strip()
    assert banner.find(tag="strong").text == f"{label}:"
    assert "fabricgym-kaidcb 0.10.0" in banner.text
    order = list(banner.root.iter())
    tabs = next(n for n in order if n.role == "navigation" and n.name == "Compare views")
    assert order.index(banner) < order.index(tabs)


def test_compare_no_banner_when_plugins_installed(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    assert not _plugin_banners(make_client().get("/compare/gpu?runs=a,b").text)


def _polled_card(page: str, url: str) -> Node:
    """The card whose body polls ``url``: the body is the element a Retry fills
    (``closest [data-panel-body]``, ui-refinement.md#other-waits), the card around it."""
    (body,) = [n for n in parse(page).iter() if n.attrs.get("hx-get") == url]
    assert "data-panel-body" in body.attrs and "panel-body" in body.attrs["class"].split()
    (card,) = [a for a in ancestors(body) if "card" in a.attrs.get("class", "").split()]
    return card


def _card_head(card: Node) -> Node:
    (head,) = [n for n in card.iter() if "card-header" in n.attrs.get("class", "").split()]
    body = next(n for n in card.iter() if "data-panel-body" in n.attrs)
    assert not [a for a in ancestors(head) if a is body]  # outside what each poll swaps
    return head


def test_compare_panel_cards_hold_the_body_a_retry_fills(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    page = make_client().get("/compare/gpu?runs=a,b").text
    card = _polled_card(page, "/partials/panel/fabricgym.gpu_utilization?runs=a,b&mode=compare")
    head = _card_head(card)
    assert head.find(role="heading").text == "GPU utilization"
    assert head.find(role="link", name="Show SQL").attrs["href"] == (
        "/sql?panel=fabricgym.gpu_utilization&runs=a%2Cb"
    )
    body = next(n for n in card.iter() if "data-panel-body" in n.attrs)
    assert "is-chart" in body.attrs["class"].split()  # a chart panel reserves its height


def test_compare_panel_show_sql_names_only_the_runs_it_draws(make_client, tmp_path):
    """As the body's link did: Show SQL scopes to the runs the panel is eligible for."""
    a = finished_run(runs_dir(tmp_path), "a")
    write_gauge(a, {"system.gpu.utilization": [(T0_NS, 0.5, {"gpu": "0"})]})
    b = finished_run(runs_dir(tmp_path), "b")
    write_logs(b, [(T0_NS, "INFO", "b logs")])
    page = make_client().get("/compare/gpu?runs=a,b").text
    card = _polled_card(page, "/partials/panel/fabricgym.gpu_utilization?runs=a,b&mode=compare")
    assert _card_head(card).find(role="link", name="Show SQL").attrs["href"] == (
        "/sql?panel=fabricgym.gpu_utilization&runs=a"
    )


def test_compare_timeseries_card_holds_the_body_a_retry_fills(make_client, tmp_path):
    _ts_runs(runs_dir(tmp_path))
    page = make_client().get("/compare/timeseries?runs=a,b&metric=m1").text
    card = _polled_card(page, "/partials/compare-timeseries?runs=a,b&metric=m1")
    body = next(n for n in card.iter() if "data-panel-body" in n.attrs)
    assert "is-chart" in body.attrs["class"].split()


# -- the page header (ui-refinement.md §7, Compare) ------------------------------


def _header(page: str) -> Node:
    """The page header: the one holding the h1."""
    (header,) = [n for n in parse(page).find_all(tag="header") if n.find_all(tag="h1")]
    return header


def _meta(header: Node) -> Node:
    (meta,) = [n for n in header.iter() if n.attrs.get("class") == "page-meta"]
    return meta


def test_the_header_counts_the_runs_and_its_meta_is_the_span(make_client, tmp_path, utc):
    finished_run(runs_dir(tmp_path), "a", start="2026-10-01T01:00:00+00:00")
    finished_run(runs_dir(tmp_path), "b", start="2026-10-03T02:00:00+00:00")
    finished_run(runs_dir(tmp_path), "c", start="2026-10-02T03:00:00+00:00")
    header = _header(make_client().get("/compare/reports?runs=a,b,c").text)
    assert header.find(role="heading").text == "Compare 3 Runs"
    meta = _meta(header)
    assert meta.text == "2026-10-01 – 2026-10-03"
    assert not meta.find_all(role="link")  # no experiment: the span alone


def test_the_compared_runs_are_chips_in_the_header(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    page = make_client().get("/compare/gpu?runs=b,a").text
    chips = _header(page).find(role="navigation", name="Runs").find_all(role="link")
    assert [c.attrs["title"] for c in chips] == ["b", "a"]
    assert [c.attrs["href"] for c in chips] == ["/run/b", "/run/a"]
    assert "chip" in chips[0].attrs["class"].split()


def test_open_in_sql_is_a_secondary_header_action_and_the_tabs_are_just_tabs(make_client, tmp_path):
    """§7: "Open in SQL" is a secondary action in the header, not a tab. The tabs sit in
    the page's flow straight after the header, with no row around them."""
    _runs(runs_dir(tmp_path))
    page = make_client().get("/compare/gpu?runs=a,b").text
    tree = parse(page)
    (link,) = tree.find_all(role="link", name="Open in SQL")
    (header,) = [a for a in ancestors(link) if a.tag == "header"]
    assert header.find_all(tag="h1")  # the page header, not some other one
    assert not [a for a in ancestors(link) if a.role == "navigation"]  # not a tab or a chip
    assert {"btn", "btn-secondary"} <= set(link.attrs["class"].split())
    tabs = tree.find(role="navigation", name="Compare views")
    assert tabs.parent is header.parent
    assert {n.attrs["class"] for n in tabs.find_all(role="link")} == {"tab"}


def test_a_long_run_chip_wraps_inside_the_column():
    """Review Focus 2: a long descriptive name (one word, underscores) must not push the
    page sideways at 768 px. A wrapped chip (chip(wrap=true)) breaks inside its container,
    rather than truncating, because compared names often differ only at their end; its
    smaller radius keeps two lines from reading as a stadium."""
    from tests.test_design_tokens import APP_CSS, _decl, _selector_rules

    rules = _selector_rules(APP_CSS.read_text())
    assert _decl(rules, ".chip.chip-wrap", "max-width") == "100%"
    assert _decl(rules, ".chip.chip-wrap", "overflow-wrap") == "anywhere"
    assert _decl(rules, ".chip.chip-wrap", "border-radius") == "var(--radius-xl)"
    # The page's own rule is layout only: the chip's look is the component's.
    assert not [s for s, _ in rules if s.startswith("nav.run-chips") and s != "nav.run-chips"]


def test_the_compared_runs_chips_are_wrapped_chips(make_client, tmp_path):
    _runs(runs_dir(tmp_path))
    chips = _run_chips(make_client().get("/compare/gpu?runs=a,b").text)
    assert len(chips) == 2
    assert all("chip-wrap" in c.attrs["class"].split() for c in chips)
