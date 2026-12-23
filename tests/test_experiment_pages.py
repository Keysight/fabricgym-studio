"""The Methodologies and Experiments pages."""

import dataclasses
import hashlib
import json
import re
import shutil
import sys
import time
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fabricgym import installation
from fabricgym.methodologies import (
    EXPERIMENT_TAG,
    METHODOLOGY_TAG,
    Methodology,
    MethodologyRegistry,
    Next,
    Preset,
    group_experiments,
)
from fabricgym.reporting import Slot
from fabricgym.runs import runs_dir
from fabricgym.testing import finished_run, write_experiment_record
from pydantic import BaseModel

from fabricgym_studio import experiment_routes
from fabricgym_studio.lab.description import load_description
from fabricgym_studio.lab.labs import add_lab
from tests.a11y import Node, ancestors, field_label, parse, table_rows
from tests.conftest import live_run

pytestmark = pytest.mark.unit


def _slot(manifest):
    tags = manifest.get("tags") or {}
    if tags.get("demo.kind") == "base":
        return Slot("base", "Baseline", "combine", (0,))
    if tags.get("demo.kind") == "step":
        step = int(tags["demo.step"])
        return Slot(f"step-{step}", f"Step {step}", "pick", (1, -step))
    return None


class _Params(BaseModel):
    pass


def _methodology(*, report="demo.report", id="demo.sweep"):
    return Methodology(
        id=id,
        title="Demo sweep",
        params=_Params,
        key=lambda p, t: "k",
        run_key=lambda m: (m.get("tags") or {}).get("demo.rig"),
        slot=_slot,
        label=lambda m: f"rig {m['tags']['demo.rig']}",
        plan=lambda p, f, d: Next((), complete=True),
        report=report,
    )


DEMO = _methodology()


def _registry(*methodologies):
    registry = MethodologyRegistry()
    for m in methodologies:
        registry.register(m)
    return registry


def _run(base, run_id, hour, *, kind="base", step=None, rig="rig-a", **tags):
    tags = {
        "demo.rig": rig,
        "demo.kind": kind,
        METHODOLOGY_TAG: "demo.sweep",
        EXPERIMENT_TAG: "e1",
        **tags,
    }
    if step is not None:
        tags["demo.step"] = step
    return finished_run(base, run_id, tags=tags, start=f"2026-10-01T{hour:02d}:00:00+00:00")


@pytest.fixture
def demo_runs(tmp_path):
    runs = runs_dir(tmp_path)
    _run(runs, "b1", 1)
    _run(runs, "b2", 2)
    _run(runs, "s200-old", 3, kind="step", step=200)
    _run(runs, "s200-new", 4, kind="step", step=200)
    _run(runs, "s300", 5, kind="step", step=300)
    finished_run(runs, "unrelated", tags={"workload": "x"})
    return runs


def _experiment_href(html):
    start = html.index('href="/experiment/')
    return unescape(html[start + 6 : html.index('"', start + 6)])


def _rows(html: str) -> dict[str, dict[str, Node]]:
    """The experiments table's rows by experiment name, each {column header: cell}."""
    table = parse(html).find(role="table")
    return {row["Name"].find(role="link").name: row for row in table_rows(table)}


def _header(html: str) -> Node:
    """The page header: the one holding the h1."""
    (header,) = [n for n in parse(html).find_all(tag="header") if n.find_all(tag="h1")]
    return header


def _report_links(html: str) -> list[Node]:
    return parse(html).find_all(role="link", name="Open Report")


def _report_link(html: str) -> str:
    (link,) = _report_links(html)
    return link.attrs["href"]


def _checked(html: str) -> set[str]:
    """The values of the checked radios and boxes in the slot form."""
    return {n.attrs["value"] for n in parse(html).find_all(tag="input") if "checked" in n.attrs}


def _input(html: str, **attrs: str) -> Node:
    (node,) = [
        n
        for n in parse(html).find_all(tag="input")
        if all(n.attrs.get(k) == v for k, v in attrs.items())
    ]
    return node


def test_the_header_links_methodologies(make_client, demo_runs):
    page = make_client(methodology_registry=_registry(DEMO)).get("/").text
    assert 'href="/methodologies"' in page and 'href="/experiments"' not in page


def test_no_methodology_installed_says_so(make_client, demo_runs):
    page = make_client(methodology_registry=_registry()).get("/methodologies").text
    assert parse(page).find(
        tag="p",
        text="No methodologies are installed. A plugin publishes one through the "
        "fabricgym.methodologies entry-point group.",
    )


def test_no_run_in_an_experiment_says_so(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "lonely", tags={"workload": "x"})
    page = make_client(methodology_registry=_registry(DEMO)).get("/experiments")
    assert parse(page.text).find(
        tag="p",
        text="None of these runs belongs to an experiment, and no experiment has been created.",
    )


def test_the_list_shows_one_row_per_group(make_client, demo_runs):
    _run(demo_runs, "other-rig", 6, rig="rig-b")
    page = make_client(methodology_registry=_registry(DEMO)).get("/experiments").text
    assert page.count('href="/experiment/demo.sweep/') == 2
    assert page.index("rig rig-b") < page.index("rig rig-a")  # most recently active first
    (rig_a,) = [
        r for r in table_rows(parse(page).find(role="table")) if "rig rig-a" in r["Name"].text
    ]
    assert rig_a["Methodology"].text == "Demo sweep" and rig_a["Runs"].text == "5"
    assert rig_a["Slots filled"].text == "3 of 3" and rig_a["Status"].text == "complete"


def test_the_group_page_defaults_newest_pick_and_every_combined_run(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    href = _experiment_href(client.get("/experiments").text)
    page = client.get(href).text
    assert page.index("Baseline") < page.index("Step 300") < page.index("Step 200")
    assert _input(page, type="radio", name="pick-step-200", value="s200-new").attrs["checked"] == ""
    assert "checked" not in _input(page, type="radio", name="pick-step-200", value="s200-old").attrs
    assert "checked" in _input(page, type="checkbox", name="keep", value="b1").attrs
    link = urlparse(_report_link(page))
    assert link.path == "/compare/reports"
    query = parse_qs(link.query)
    assert query["runs"] == ["b2,b1,s300,s200-new"] and query["report"] == ["demo.report"]


def test_overrides_in_the_url_change_the_report_link(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    href = _experiment_href(client.get("/experiments").text)
    page = client.get(f"{href}?pick=step-200:s200-old&drop=b1").text
    assert "s200-old" in _checked(page) and "b1" not in _checked(page)
    assert parse_qs(urlparse(_report_link(page)).query)["runs"] == ["b2,s300,s200-old"]


def test_the_form_submits_its_choices_as_overrides(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    href = _experiment_href(client.get("/experiments").text)
    # the form's fields as a browser sends them: one radio per pick slot, the kept boxes
    page = client.get(f"{href}?pick-step-200=s200-old&pick-step-300=s300&keep=b2&apply=1").text
    assert parse_qs(urlparse(_report_link(page)).query)["runs"] == ["b2,s300,s200-old"]


def test_the_slot_form_shows_each_slot_policy_and_an_apply_button(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    page = client.get(_experiment_href(client.get("/experiments").text)).text
    rows = table_rows(parse(page).find(role="table"))
    assert [(r["Slot"].text, r["Policy"].text) for r in rows] == [
        ("Baseline", "combine"),
        ("Step 300", "pick"),
        ("Step 200", "pick"),
    ]
    apply = parse(page).find(role="button", name="Apply Choices")
    assert apply.attrs["type"] == "submit"


def test_the_report_link_sits_in_the_header_with_the_status(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    page = client.get(_experiment_href(client.get("/experiments").text)).text
    header = _header(page)
    assert header.find(tag="h1").text == "e1"
    (link,) = header.find_all(role="link", name="Open Report")
    assert link.attrs["href"].startswith("/compare/reports?")
    assert "complete" in header.text  # the experiment status, its raw words


def test_why_the_report_is_unavailable_is_said_beside_it(make_client, tmp_path):
    _record(tmp_path, "e1", plan=(["base", "step-200"], True, "rig-a"))
    _run(runs_dir(tmp_path), "b1", 1)
    client = make_client(methodology_registry=_registry(DEMO))
    header = _header(client.get(_experiment_href(client.get("/experiments").text)).text)
    assert not header.find_all(role="link", name="Open Report")
    assert "The report opens once the experiment is complete: partial now." in header.text


def test_an_override_that_does_not_fit_is_a_400_naming_it(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    href = _experiment_href(client.get("/experiments").text)
    response = client.get(f"{href}?pick=step-200:b1")
    assert response.status_code == 400 and "b1" in response.text


def test_an_unknown_group_is_a_404(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    assert client.get("/experiment/demo.sweep/000000000000").status_code == 404
    assert client.get("/experiment/nope/000000000000").status_code == 404


def test_a_one_run_set_links_to_that_runs_reports(make_client, tmp_path):
    runs = runs_dir(tmp_path)
    _run(runs, "only", 1)
    client = make_client(methodology_registry=_registry(DEMO))
    page = client.get(_experiment_href(client.get("/experiments").text)).text
    assert _report_link(page) == "/run/only/reports"


def test_live_runs_are_listed_but_not_chosen(make_client, demo_runs):
    live_run(demo_runs, "still-going")
    client = make_client(methodology_registry=_registry(DEMO))
    page = client.get(_experiment_href(client.get("/experiments").text)).text
    assert "still-going" not in page  # a live run has no manifest yet, so no experiment


def test_the_experiment_tag_separates_occasions(make_client, tmp_path):
    runs = runs_dir(tmp_path)
    _run(runs, "oct", 1, **{EXPERIMENT_TAG: "october"})
    _run(runs, "dec", 2, **{EXPERIMENT_TAG: "december"})
    page = make_client(methodology_registry=_registry(DEMO)).get("/experiments").text
    assert page.count('href="/experiment/demo.sweep/') == 2
    assert "october" in page and "december" in page


def test_a_run_page_links_its_experiment(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    page = parse(client.get("/run/b1/overview").text)
    (chip,) = [
        link
        for link in page.find_all(role="link")
        if link.attrs["href"].startswith("/experiment/demo.sweep/")
    ]
    assert chip.text == "e1 5 runs"
    assert any(a.tag == "header" for a in ancestors(chip))  # in the run's page header
    other = parse(client.get("/run/unrelated/overview").text)
    assert not [n for n in other.find_all(role="link") if "/experiment/" in n.attrs["href"]]


def test_a_run_pages_long_experiment_chip_is_cut_with_its_tip(make_client, tmp_path):
    """I1: the Run header's experiment chip truncates, as on Test Runs, so a long
    experiment name never pushes the page sideways; the whole name is in its tip."""
    long = "throughput-sweep-" * 7 + "leaf-spine"
    _run(runs_dir(tmp_path), "r1", 1, **{EXPERIMENT_TAG: long})
    page = parse(make_client(methodology_registry=_registry(DEMO)).get("/run/r1/overview").text)
    (chip,) = [n for n in page.find_all(role="link") if "/experiment/" in n.attrs["href"]]
    assert chip.text == f"{long} 1 run"
    host = chip.parent
    assert "truncate-host" in host.attrs["class"].split()
    tips = [n for n in host.iter() if n.attrs.get("class") == "tip"]
    assert len(tips) == 1 and tips[0].raw_text.startswith(long)


def test_the_runs_list_has_an_experiment_column(make_client, demo_runs):
    html = make_client(methodology_registry=_registry(DEMO)).get("/partials/runs").text
    rows = table_rows(parse(html).find(role="table"))
    chips = [
        link
        for row in rows
        for link in row["Experiment"].find_all(role="link")
        if link.attrs["href"].startswith("/experiment/demo.sweep/")
    ]
    assert len(chips) == 5


TWO_RENDERED = (
    "import json,sys,pathlib;"
    "job=json.loads(pathlib.Path(sys.argv[1]).read_text());"
    "out=pathlib.Path(job['out_dir']);"
    "(out/'a.html').write_text('<html>a</html>');(out/'b.html').write_text('<html>b</html>');"
    "(out/'index.json').write_text(json.dumps(["
    "{'id':'x.a','title':'A','status':'rendered','html':'a.html','verdict':None,'reasons':[],'error':None},"
    "{'id':'x.b','title':'B','status':'rendered','html':'b.html','verdict':None,'reasons':[],'error':None}]))"
)


def _poll(client, url, timeout=60.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        r = client.get(url)
        if "data-progress-url" not in r.text:  # no live task panel: the render ended
            return r
        time.sleep(0.1)
    raise AssertionError("render did not finish")


def test_compare_opens_the_named_report_first(make_client, demo_runs):
    client = make_client(
        methodology_registry=_registry(DEMO),
        render_command=(sys.executable, "-c", TWO_RENDERED),
    )
    tab = client.get("/compare/reports?runs=b1,b2&report=x.b").text
    assert 'hx-get="/partials/compare-reports?runs=b1,b2&amp;report=x.b"' in tab
    done = _poll(client, "/partials/compare-reports?runs=b1,b2&report=x.b").text
    assert done.index("x.b") < done.index("x.a")
    first = parse(done).find_all(tag="details")[0]
    assert "x.b" in first.find(tag="summary").text and "open" in first.attrs
    assert first.find(tag="iframe").attrs["src"].startswith("/compare/report/")
    assert "card-header" in first.find(tag="summary").attrs["class"].split()
    # the experiment's report keeps its switch, and it fetches this same view again
    switch = parse(done).find(role="switch")
    assert switch.attrs["data-url"] == "/partials/compare-reports?runs=b1,b2&report=x.b"
    plain = _poll(client, "/partials/compare-reports?runs=b1,b2").text
    assert plain.index("x.a") < plain.index("x.b")  # without report=, render order


def test_compare_of_one_groups_runs_names_the_group_and_each_runs_slot(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    page = client.get("/compare/reports?runs=b1,b2,s300").text
    tree = parse(page)
    (header,) = [n for n in tree.find_all(tag="header") if n.find_all(tag="h1")]
    assert header.find(tag="h1").text == "Compare 3 Runs"
    assert "e1 · rig rig-a" in header.text
    assert _experiment_href(page).startswith("/experiment/demo.sweep/")
    chips = tree.find(role="navigation", name="Runs").find_all(role="link")
    assert [c.attrs["title"] for c in chips] == ["b1", "b2", "s300"]
    labels = [c.children[0].strip() for c in chips]
    assert labels == ["Baseline", "Baseline", "Step 300"]


def test_compare_of_one_groups_runs_has_the_experiment_link_and_span_in_its_meta(
    make_client, demo_runs, utc
):
    """§7: the header's meta line carries the experiment link, then the span."""
    client = make_client(methodology_registry=_registry(DEMO))
    page = client.get("/compare/reports?runs=b1,b2,s300").text
    (meta,) = [n for n in _header(page).iter() if n.attrs.get("class") == "page-meta"]
    link = meta.find(role="link")
    assert link.name == "e1 · rig rig-a"
    assert unescape(link.attrs["href"]) == _experiment_href(client.get("/experiments").text)
    assert meta.text == "e1 · rig rig-a · 2026-10-01 01:00 – 05:00"


def test_compare_across_groups_names_no_group(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    page = client.get("/compare/reports?runs=b1,unrelated").text
    (header,) = [n for n in parse(page).find_all(tag="header") if n.find_all(tag="h1")]
    assert not [n for n in header.find_all(role="link") if "/experiment/" in n.attrs["href"]]


def test_a_methodology_without_a_report_has_a_group_page_without_a_report_link(
    make_client, demo_runs
):
    client = make_client(methodology_registry=_registry(_methodology(report=None)))
    page = client.get(_experiment_href(client.get("/experiments").text)).text
    assert not _report_links(page)
    assert "/compare/reports" not in page
    assert "This methodology names no report." in _header(page).text


def _record(root, name, *, methodology="demo.sweep", plan=None):
    return write_experiment_record(root, name, methodology, plan=plan)


def test_created_experiment_is_listed(make_client, tmp_path):
    _record(tmp_path, "fresh")
    page = make_client(methodology_registry=_registry(DEMO)).get("/experiments").text
    assert _rows(page)["fresh"]["Status"].text == "created"
    href = _experiment_href(page)
    assert make_client(methodology_registry=_registry(DEMO)).get(href).status_code == 200


def test_report_link_waits_for_planned_slots(make_client, tmp_path):
    runs = runs_dir(tmp_path)
    _record(tmp_path, "e1", plan=(["base", "step-200"], True, "rig-a"))
    _run(runs, "b1", 1)
    client = make_client(methodology_registry=_registry(DEMO))
    page = client.get(_experiment_href(client.get("/experiments").text)).text
    assert not _report_links(page)
    assert "step-200" in page  # the unfilled planned slot is listed
    assert _rows(client.get("/experiments").text)["e1"]["Status"].text == "partial"
    _run(runs, "s200", 2, kind="step", step=200)
    page = client.get(_experiment_href(client.get("/experiments").text)).text
    assert len(_report_links(page)) == 1


def test_methodology_filter(make_client, demo_runs):
    other = _methodology().__class__(**{**_methodology().__dict__, "id": "demo.other"})
    _run(demo_runs, "o1", 9, rig="rig-z", **{METHODOLOGY_TAG: "demo.other", EXPERIMENT_TAG: "o"})
    client = make_client(methodology_registry=_registry(DEMO, other))
    both = client.get("/experiments").text
    only = client.get("/experiments?methodology=demo.other").text
    assert "rig rig-a" in both and "rig rig-z" in both
    assert "rig rig-z" in only and "rig rig-a" not in only
    assert "demo.other" in _header(only).text and "demo.other" not in _header(both).text


def test_campaigns_url_is_gone(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    assert client.get("/campaigns").status_code == 404
    assert client.get("/campaign/demo.sweep/000000000000").status_code == 404


def test_plan_event_refreshes_cache(make_client, tmp_path):
    record = _record(tmp_path, "e1", plan=(["base"], True, "rig-a"))
    _run(runs_dir(tmp_path), "b1", 1)
    client = make_client(methodology_registry=_registry(DEMO))
    assert _rows(client.get("/experiments").text)["e1"]["Status"].text == "complete"
    shutil.rmtree(record)  # re-plan: the same record, now planning a second slot
    _record(tmp_path, "e1", plan=(["base", "step-200"], True, "rig-a"))
    assert _rows(client.get("/experiments").text)["e1"]["Status"].text == "partial"


def test_methodologies_page_groups_by_plugin_and_links_to_experiments(make_client, demo_runs):
    registry = _registry(DEMO)
    registry.origins["demo.sweep"] = "fabricgym-demo"
    page = parse(make_client(methodology_registry=registry).get("/methodologies").text)
    assert page.find(role="heading", name="fabricgym-demo")
    link = page.find(role="link", name="Demo sweep")
    assert link.attrs["href"] == "/experiments?methodology=demo.sweep"
    (row,) = table_rows(page.find(role="table"))
    assert row["Methodology"].find(role="link") is link
    assert row["Id"].text == "demo.sweep" and row["Experiments"].text == "1"
    core = _registry(DEMO)
    core.origins["demo.sweep"] = "fabricgym"
    other = make_client(root=demo_runs.parent / "x", methodology_registry=core)
    assert parse(other.get("/methodologies").text).find(role="heading", name="FabricGym core")


def test_an_uninstalled_methodology_says_so_and_has_no_slots_or_report(make_client, tmp_path):
    _run(runs_dir(tmp_path), "g1", 1, **{METHODOLOGY_TAG: "gone.m"})
    client = make_client(methodology_registry=_registry(DEMO))
    listing = client.get("/experiments").text
    assert "gone.m" in listing
    page = client.get(_experiment_href(listing)).text
    assert parse(page).find(role="heading", name="Methodology Not Installed")
    assert not _report_links(page)
    assert 'name="keep"' not in page and 'type="radio"' not in page


def test_the_experiment_name_leads_with_the_label_as_subtitle(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    header = _header(client.get(_experiment_href(client.get("/experiments").text)).text)
    assert header.find(tag="h1").text == "e1"
    assert "Demo sweep · rig rig-a" in header.text


def test_methodologies_with_no_recorded_origin_are_listed_under_other(make_client, demo_runs):
    registry = _registry(DEMO)  # registered directly: no origin
    page = parse(make_client(methodology_registry=registry).get("/methodologies").text)
    (heading,) = [n for n in page.find_all(role="heading", name="Other") if n.tag != "h1"]
    assert page.find(role="link", name="Demo sweep") in list(heading.parent.iter())


def test_candidate_and_unslotted_rows_show_the_run_state(make_client, tmp_path):
    runs = runs_dir(tmp_path)
    _run(runs, "b1", 1)
    _run(runs, "loose", 2, kind="other")
    client = make_client(methodology_registry=_registry(DEMO))
    page = parse(client.get(_experiment_href(client.get("/experiments").text)).text)
    (link,) = page.find_all(role="link", name="b1")  # a slot's candidate: a line of text
    assert link.parent.text.endswith("finished"), link.parent.text
    (loose,) = table_rows(_card(page, "Runs in No Slot").find(role="table"))
    assert loose["Run"].find(role="link").name == "loose"
    assert loose["State"].text == "Finished"


def test_the_compare_header_names_an_experiment_once_when_its_label_is_its_name(
    make_client, tmp_path
):
    runs = runs_dir(tmp_path)
    _run(runs, "g1", 1, **{METHODOLOGY_TAG: "gone.m"})  # uninstalled: labelled by its name
    _run(runs, "g2", 2, **{METHODOLOGY_TAG: "gone.m"})
    client = make_client(methodology_registry=_registry(DEMO))
    page = client.get("/compare/auto?runs=g1,g2").text
    assert parse(page).find(role="link", name="e1") and "e1 · e1" not in page


def test_the_compare_header_shows_a_label_that_differs_from_the_name(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    page = client.get("/compare/auto?runs=b1,b2").text
    assert parse(page).find(role="link", name="e1 · rig rig-a")


# -- ui-refinement.md#results: Experiments, Experiment, Methodologies ----------


def _classes(node: Node) -> list[str]:
    return node.attrs.get("class", "").split()


def _card_of(node: Node) -> Node:
    """The card holding ``node``."""
    (card,) = [a for a in ancestors(node) if "card" in _classes(a)][:1]
    return card


def _card(page: Node, title: str) -> Node:
    """The one card titled ``title``."""
    (card,) = [
        n
        for n in page.iter()
        if "card" in _classes(n)
        and any("card-title" in _classes(t) and t.text == title for t in n.iter())
    ]
    return card


def _badge(cell: Node) -> Node:
    (badge,) = [n for n in cell.iter() if "badge" in _classes(n)]
    return badge


def test_the_experiments_table_sits_in_a_flush_card_with_status_badges(make_client, demo_runs):
    page = parse(make_client(methodology_registry=_registry(DEMO)).get("/experiments").text)
    table = page.find(role="table")
    assert "card-flush" in _classes(_card_of(table))
    (row,) = table_rows(table)
    assert _badge(row["Status"]).text == "complete"
    # The past participle, as the member tables' column (m4).
    assert list(row)[-1] == "Started (UTC)" and "Start (UTC)" not in row


@pytest.mark.parametrize("query", ["", "?methodology=demo.sweep"], ids=["none", "none of it"])
def test_an_empty_experiments_list_is_an_empty_state_in_the_flush_card(
    make_client, tmp_path, query
):
    finished_run(runs_dir(tmp_path), "lonely", tags={"workload": "x"})
    page = parse(make_client(methodology_registry=_registry(DEMO)).get("/experiments" + query).text)
    (empty,) = [n for n in page.iter() if "empty-state" in _classes(n)]
    assert "card-flush" in _classes(_card_of(empty))


def test_no_methodology_installed_is_an_empty_state_in_a_flush_card(make_client, demo_runs):
    """m5: as the Experiments page's empty list, the empty state sits in the flush card
    the plugin tables would."""
    page = parse(make_client(methodology_registry=_registry()).get("/methodologies").text)
    (empty,) = [n for n in page.iter() if "empty-state" in _classes(n)]
    assert "card-flush" in _classes(_card_of(empty))


def _row_link(cell: Node) -> Node:
    """The row holding ``cell`` is a whole-row link (RD3, app.js data-row-link) whose one
    target is the link in ``cell``."""
    tr = cell.parent
    assert tr.tag == "tr" and "data-row-link" in tr.attrs
    (target,) = [n for n in tr.iter() if "data-row-target" in n.attrs]
    assert target is cell.find(role="link")
    return target


def test_an_experiments_row_is_a_link_to_its_experiment(make_client, demo_runs):
    html = make_client(methodology_registry=_registry(DEMO)).get("/experiments").text
    (row,) = table_rows(parse(html).find(role="table"))
    tr = row["Name"].parent
    assert tr.tag == "tr" and "data-row-link" in tr.attrs
    (target,) = [n for n in tr.iter() if "data-row-target" in n.attrs]
    assert target is row["Name"].find(role="link")
    assert target.attrs["href"] == _experiment_href(html)


def test_open_report_is_the_headers_primary_action(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    header = _header(client.get(_experiment_href(client.get("/experiments").text)).text)
    (link,) = header.find_all(role="link", name="Open Report")
    assert "btn-primary" in _classes(link)
    assert any("page-actions" in _classes(a) for a in ancestors(link))


@pytest.mark.parametrize(
    ("plan", "runs", "reason"),
    [
        (None, False, "No run yet."),
        (
            (["base", "step-200"], True, "rig-a"),
            True,
            "The report opens once the experiment is complete: partial now.",
        ),
    ],
    ids=["no run", "partial"],
)
def test_an_unavailable_report_is_a_disabled_open_report_with_its_reason(
    make_client, tmp_path, plan, runs, reason
):
    _record(tmp_path, "e1", plan=plan)
    if runs:
        _run(runs_dir(tmp_path), "b1", 1)
    client = make_client(methodology_registry=_registry(DEMO))
    header = _header(client.get(_experiment_href(client.get("/experiments").text)).text)
    assert not header.find_all(role="link", name="Open Report")
    (button,) = header.find_all(role="button", name="Open Report")
    assert "disabled" in button.attrs and "btn-primary" in _classes(button)
    assert any("page-actions" in _classes(a) for a in ancestors(button))
    assert button.description == reason


@pytest.mark.parametrize(
    ("plan", "runs"),
    [
        ((["base"], True, "rig-a"), True),
        ((["base", "step-200"], True, "rig-a"), True),
        (None, False),
    ],
    ids=["complete", "partial", "no run"],
)
def test_a_methodology_without_a_report_offers_no_open_report(make_client, tmp_path, plan, runs):
    # Whatever the experiment's status, a report that is never named never opens: no
    # Open Report, disabled or not, and no "opens once complete".
    _record(tmp_path, "e1", plan=plan)
    if runs:
        _run(runs_dir(tmp_path), "b1", 1)
    client = make_client(methodology_registry=_registry(_methodology(report=None)))
    header = _header(client.get(_experiment_href(client.get("/experiments").text)).text)
    assert not header.find_all(name="Open Report")
    (actions,) = [n for n in header.iter() if "page-actions" in _classes(n)]
    # Run (a record and an incomplete plan) shares the header's actions with the hint.
    assert actions.text.removeprefix(RUN) == "This methodology names no report."


def test_the_slots_table_sits_in_a_card_with_apply_choices_right_under_it(make_client, demo_runs):
    client = make_client(methodology_registry=_registry(DEMO))
    html = client.get(_experiment_href(client.get("/experiments").text)).text
    page = parse(html)
    card = _card_of(page.find(role="table"))
    form = card.parent
    assert form.tag == "form" and "slot-form" in _classes(form)
    assert form.attrs["method"] == "get"
    (hidden,) = [
        n
        for n in form.iter()
        if n.tag == "input" and n.attrs.get("type") == "hidden" and n.attrs.get("name") == "apply"
    ]
    assert hidden.attrs["value"] == "1"
    apply = form.find(role="button", name="Apply Choices")
    assert apply.attrs["type"] == "submit" and "btn-secondary" in _classes(apply)
    actions = apply.parent
    assert "slot-form-actions" in _classes(actions)
    children = [c for c in form.children if isinstance(c, Node)]
    assert children.index(card) == children.index(actions) - 1  # right under the table
    css = (Path(__file__).resolve().parents[1] / "fabricgym_studio/static/app.css").read_text()
    (rule,) = re.findall(r"^\.slot-form-actions \{([^}]*)\}", css, re.M)
    assert "justify-content: flex-end" in rule


def _member_rows(card: Node) -> list[dict[str, Node]]:
    assert not [n for n in card.iter() if n.tag in ("ul", "li")]  # a table, not a list
    assert "card-flush" in _classes(card)
    return table_rows(card.find(role="table"))


@pytest.mark.parametrize(
    ("title", "methodology", "kind"),
    [("Runs in No Slot", "demo.sweep", "other"), ("Methodology Not Installed", "gone.m", "base")],
)
def test_an_experiments_loose_runs_are_a_table_in_their_card(
    make_client, tmp_path, title, methodology, kind
):
    _run(runs_dir(tmp_path), "b1", 1, kind=kind, **{METHODOLOGY_TAG: methodology})
    client = make_client(methodology_registry=_registry(DEMO))
    page = parse(client.get(_experiment_href(client.get("/experiments").text)).text)
    (row,) = _member_rows(_card(page, title))
    assert list(row) == ["Run", "Started (UTC)", "State"]
    assert _row_link(row["Run"]).attrs["href"] == "/run/b1"  # T5-M4
    assert row["Started (UTC)"].text == "2026-10-01 01:00:00"
    assert "timestamp" in _classes(row["Started (UTC)"])
    assert _badge(row["State"]).text == "Finished"


def test_each_plugin_is_a_card_with_a_table_of_its_methodologies(make_client, demo_runs):
    other = _methodology().__class__(
        **{**_methodology().__dict__, "id": "demo.other", "title": "Other sweep"}
    )
    registry = _registry(DEMO, other)
    registry.origins.update({"demo.sweep": "fabricgym-demo", "demo.other": "fabricgym"})
    page = parse(make_client(methodology_registry=registry).get("/methodologies").text)
    for plugin, title, mid, count in [
        ("fabricgym-demo", "Demo sweep", "demo.sweep", "1"),
        ("FabricGym core", "Other sweep", "demo.other", "0"),
    ]:
        card = _card(page, plugin)
        assert "card-flush" in _classes(card)
        table = card.find(role="table")
        (row,) = table_rows(table)
        assert _row_link(row["Methodology"]).name == title  # T5-M4
        (code,) = row["Id"].find_all(tag="code")
        assert code.text == mid
        assert row["Experiments"].text == count and "num" in _classes(row["Experiments"])
        (th,) = [n for n in table.iter() if n.tag == "th" and n.text == "Experiments"]
        assert "num" in _classes(th)


# --- presets and Create ---


PRESET = Preset(
    name="readme-demo",
    title="Cut one cable (README demo)",
    description="Fail one link and watch the fabric recover.",
    fabric="examples/link-failure-clos.yaml",
)


def _preset_methodology():
    return Methodology(
        id="demo.sweep",
        title="Demo sweep",
        params=_Params,
        key=lambda p, t: "k",
        run_key=lambda m: None,
        slot=_slot,
        label=lambda m: "x",
        plan=lambda p, f, d: Next((), complete=True),
        presets=(PRESET,),
    )


def _deploy(workspace, stem, state="deployed"):
    path = workspace / "fabric" / "deployed" / f"{stem}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"name: {stem}\nstate: {state}\nplatform: p\nnodes: []\nlinks: []\n")


def _recorder(tmp_path, *, exit_code=0, text="created"):
    script = tmp_path / "recorder.py"
    calls = tmp_path / "argv.json"
    script.write_text(
        "import json, sys\n"
        f"open({str(calls)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        f"print({text!r})\n"
        f"sys.exit({exit_code})\n"
    )
    return (sys.executable, str(script)), calls


def _preset_client(make_client, tmp_path, command=None):
    return make_client(
        methodology_registry=_registry(_preset_methodology()),
        **({"lab_command": command} if command else {}),
    )


def test_a_preset_shows_its_title_description_and_a_create_form(make_client, tmp_path, workspace):
    _deploy(workspace, "link-failure-clos")
    _deploy(workspace, "other")
    _deploy(workspace, "gone", state="destroyed")
    page = _preset_client(make_client, tmp_path).get("/methodologies").text
    tree = parse(page)
    assert tree.find_all(text="Cut one cable (README demo)")
    assert "Fail one link and watch the fabric recover." in page
    form = tree.find(tag="form", name="Cut one cable (README demo)")
    assert form.attrs["action"] == "/methodologies/demo.sweep/presets/readme-demo/create"
    assert form.attrs["method"] == "post"
    select = next(n for n in form.iter() if n.tag == "select")
    options = [n for n in select.iter() if n.tag == "option"]
    assert [o.attrs["value"] for o in options] == ["link-failure-clos", "other"]
    assert "selected" in options[0].attrs
    assert field_label(select) == "Target"
    name = next(n for n in form.iter() if n.tag == "input" and n.attrs.get("name") == "name")
    assert "required" in name.attrs and field_label(name) == "Name"


def test_presets_are_grouped_under_their_methodology(make_client, tmp_path, workspace):
    # Two presets of one methodology must read as that methodology's, not as a
    # flat list after the table that mixes every methodology's presets.
    _deploy(workspace, "link-failure-clos")
    second = Preset(name="slow", title="Cut slowly", description="The same, slower.")
    sweep = dataclasses.replace(_preset_methodology(), presets=(PRESET, second))
    other_preset = Preset(name="other-demo", title="Other demo", description="Another one.")
    other = dataclasses.replace(
        _preset_methodology(), id="demo.other", title="Other method", presets=(other_preset,)
    )
    client = make_client(methodology_registry=_registry(sweep, other))
    tree = parse(client.get("/methodologies").text)
    (table,) = [n for n in tree.iter() if n.tag == "table"]
    counts = {r["Id"].text: r["Presets"].text for r in table_rows(table)}
    assert counts == {"demo.sweep": "2", "demo.other": "1"}

    def group_of(form_name: str) -> Node:
        form = tree.find(tag="form", name=form_name)
        (group,) = [a for a in ancestors(form) if "preset-group" in _classes(a)]
        return group

    sweep_group = group_of("Cut one cable (README demo)")
    assert group_of("Cut slowly") is sweep_group
    assert group_of("Other demo") is not sweep_group
    heading = next(n for n in sweep_group.iter() if n.tag in ("h2", "h3"))
    assert "Demo sweep" in heading.text and "(2)" in heading.text
    assert "demo.sweep" in sweep_group.text


def test_a_deployed_files_state_is_parsed_once_while_it_is_unchanged(
    make_client, tmp_path, workspace, monkeypatch
):
    # Deployed files run to megabytes; parsing every one on each page load made
    # the Methodologies page take seconds.
    _deploy(workspace, "link-failure-clos")
    client = _preset_client(make_client, tmp_path)
    parsed: list[str] = []
    real_load = experiment_routes.yaml.load

    def counting_load(stream, Loader):  # noqa: N803 -- yaml's own keyword
        parsed.append(stream if isinstance(stream, str) else "")
        return real_load(stream, Loader=Loader)

    monkeypatch.setattr(experiment_routes.yaml, "load", counting_load)
    client.get("/methodologies")
    client.get("/methodologies")
    assert sum("name: link-failure-clos" in text for text in parsed) == 1


def test_a_deployed_file_that_changes_is_read_again(make_client, tmp_path, workspace):
    _deploy(workspace, "link-failure-clos")
    _deploy(workspace, "other")
    client = _preset_client(make_client, tmp_path)
    assert "other" in _target_values(client)
    _deploy(workspace, "other", state="destroyed")
    assert _target_values(client) == ["link-failure-clos"]


def _target_values(client) -> list[str]:
    form = parse(client.get("/methodologies").text).find(
        tag="form", name="Cut one cable (README demo)"
    )
    select = next(n for n in form.iter() if n.tag == "select")
    return [n.attrs["value"] for n in select.iter() if n.tag == "option"]


def test_the_default_target_matches_the_presets_fabric(make_client, tmp_path, workspace):
    _deploy(workspace, "aaa")
    _deploy(workspace, "link-failure-clos")
    page = _preset_client(make_client, tmp_path).get("/methodologies").text
    selected = [n for n in parse(page).find_all(tag="option") if "selected" in n.attrs]
    assert [n.attrs["value"] for n in selected] == ["link-failure-clos"]


def test_create_runs_the_command_and_redirects_to_the_experiment(make_client, tmp_path, workspace):
    _deploy(workspace, "link-failure-clos")
    command, calls = _recorder(tmp_path)
    _record(tmp_path, "cut-one")  # what the command writes
    client = _preset_client(make_client, tmp_path, command)
    response = client.post(
        "/methodologies/demo.sweep/presets/readme-demo/create",
        data={"name": "cut-one", "target": "link-failure-clos"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    # A web form shows a refusal and writes nothing:
    # a refused create must not leave a record behind.
    assert json.loads(calls.read_text()) == [
        "experiment", "create", "demo.sweep", "--preset", "readme-demo",
        "--name", "cut-one", "--target", "link-failure-clos", "--discard-on-failure",
    ]  # fmt: skip
    assert response.headers["location"].startswith("/experiment/demo.sweep/")
    assert client.get(response.headers["location"]).status_code == 200
    from fabricgym_studio.experiment_routes import experiment_runner, run_id_for

    assert run_id_for("cut-one") == hashlib.sha256(b"cut-one").hexdigest()[:16]
    runner = experiment_runner(client.app)
    assert runner.state_dir == installation.current().bootstrap_dir / "studio-experiments"


def test_a_refused_create_shows_cores_text_and_keeps_the_name(make_client, tmp_path, workspace):
    _deploy(workspace, "link-failure-clos")
    command, _ = _recorder(
        tmp_path, exit_code=2, text="error: an experiment named 'cut-one' exists <b>"
    )
    client = _preset_client(make_client, tmp_path, command)
    response = client.post(
        "/methodologies/demo.sweep/presets/readme-demo/create",
        data={"name": "cut-one", "target": "link-failure-clos"},
        follow_redirects=False,
    )
    assert response.status_code == 422
    assert "error: an experiment named &#39;cut-one&#39; exists &lt;b&gt;" in response.text
    assert 'value="cut-one"' in response.text
    (alert,) = [
        n
        for n in parse(response.text).find_all(role="alert")
        if n.attrs.get("id", "").endswith("-error")
    ]
    assert "exists" in alert.text


def test_an_unknown_preset_or_target_is_refused_without_running(make_client, tmp_path, workspace):
    _deploy(workspace, "link-failure-clos")
    command, calls = _recorder(tmp_path)
    client = _preset_client(make_client, tmp_path, command)
    bad_preset = client.post(
        "/methodologies/demo.sweep/presets/nope/create", data={"name": "a", "target": "x"}
    )
    bad_target = client.post(
        "/methodologies/demo.sweep/presets/readme-demo/create",
        data={"name": "a", "target": "--evil"},
    )
    assert bad_preset.status_code == 404
    assert bad_target.status_code == 422
    assert not calls.exists()


def test_create_under_an_unknown_methodology_is_404_without_running(
    make_client, tmp_path, workspace
):
    _deploy(workspace, "link-failure-clos")
    command, calls = _recorder(tmp_path)
    client = _preset_client(make_client, tmp_path, command)
    response = client.post(
        "/methodologies/no.such/presets/readme-demo/create",
        data={"name": "a", "target": "link-failure-clos"},
    )
    assert response.status_code == 404
    assert "no.such" in response.text
    assert not calls.exists()


def test_no_deployed_topology_says_so_and_links_to_labs(make_client, tmp_path, workspace):
    page = _preset_client(make_client, tmp_path).get("/methodologies").text
    tree = parse(page)
    assert tree.find_all(text="Cut one cable (README demo)")
    assert not tree.find_all(tag="form")
    assert "deployed topology" in page
    assert tree.find_all(role="link", name="Open Labs")[0].attrs["href"] == "/labs"


def _second_lab(workspace, stem, state="deployed"):
    """A second lab, beside the workspace, holding a deployed fabric ``stem``."""
    desc = load_description(workspace)
    root = workspace.parent / "labs" / "second"
    add_lab(workspace, desc, str(root))
    path = root / desc.lab_dir_subdir / "deployed" / f"{stem}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"name: {stem}\nstate: {state}\nplatform: p\nnodes: []\nlinks: []\n")
    return path


def _option_values(page):
    return [n.attrs["value"] for n in parse(page).find_all(tag="option")]


def test_another_labs_deployed_fabric_is_offered_and_posted_by_its_label(
    make_client, tmp_path, workspace
):
    _deploy(workspace, "link-failure-clos")
    _second_lab(workspace, "ring")
    command, calls = _recorder(tmp_path)
    _record(tmp_path, "ring-cut")
    client = _preset_client(make_client, tmp_path, command)
    page = client.get("/methodologies").text
    assert _option_values(page) == ["link-failure-clos", "ring"]
    assert "ring (" in page
    response = client.post(
        "/methodologies/demo.sweep/presets/readme-demo/create",
        data={"name": "ring-cut", "target": "ring"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    argv = json.loads(calls.read_text())
    assert argv[argv.index("--target") + 1] == "ring"


def test_a_label_two_labs_share_is_offered_as_each_files_path(make_client, tmp_path, workspace):
    _deploy(workspace, "link-failure-clos")
    other = _second_lab(workspace, "link-failure-clos")
    command, calls = _recorder(tmp_path)
    _record(tmp_path, "twin")
    client = _preset_client(make_client, tmp_path, command)
    values = _option_values(client.get("/methodologies").text)
    mine = str(workspace / "fabric" / "deployed" / "link-failure-clos.yaml")
    assert sorted(values) == sorted([mine, str(other)])
    response = client.post(
        "/methodologies/demo.sweep/presets/readme-demo/create",
        data={"name": "twin", "target": str(other)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    argv = json.loads(calls.read_text())
    assert argv[argv.index("--target") + 1] == str(other)


def test_a_missing_installation_refuses_create_with_a_message(
    make_client, tmp_path, workspace, monkeypatch
):
    _deploy(workspace, "link-failure-clos")
    command, calls = _recorder(tmp_path)
    client = _preset_client(make_client, tmp_path, command)

    def broken():
        raise installation.InstallationError("no installation here")

    monkeypatch.setattr(installation, "current", broken)
    response = client.post(
        "/methodologies/demo.sweep/presets/readme-demo/create",
        data={"name": "a", "target": "link-failure-clos"},
    )
    assert response.status_code == 422 and not calls.exists()


# Run and live output on the experiment page.


RUN = "Run on t"
"""The Run button's name for a record of ``write_experiment_record``'s default target."""


def _gated(tmp_path):
    """A command that records its argv, prints a step line, and waits for ``gate`` to exist."""
    script = tmp_path / "gated.py"
    calls, gate = tmp_path / "argv.json", tmp_path / "gate"
    script.write_text(
        "import json, os, sys, time\n"
        f"open({str(calls)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        f"open({str(tmp_path / 'starts.log')!r}, 'a').write('start\\n')\n"
        "print('== step one', flush=True)\n"
        f"while not os.path.exists({str(gate)!r}):\n"
        "    time.sleep(0.02)\n"
        "print('== report written', flush=True)\n"
    )
    return (sys.executable, str(script)), calls, gate


def _run_client(make_client, tmp_path, command, *, plan=(["base", "step-200"], True, "rig-a")):
    _record(tmp_path, "e1", plan=plan)
    client = make_client(methodology_registry=_registry(DEMO), lab_command=command)
    return client, _experiment_href(client.get("/experiments").text)


def _progress(client, href, **params):
    return client.get("/partials/experiments/by-name/e1/run/progress", params=params)


def _wait_for(predicate, timeout=10.0):
    end = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def test_run_is_offered_while_the_plan_is_incomplete_and_has_a_record(
    make_client, tmp_path, workspace
):
    command, _, _ = _gated(tmp_path)
    client, href = _run_client(make_client, tmp_path, command)
    tree = parse(client.get(href).text)
    (button,) = tree.find_all(tag="button", name=RUN)
    assert button.attrs["type"] == "submit" and "disabled" not in button.attrs
    form = tree.by_id(button.attrs["form"])
    assert form.attrs["action"] == href + "/run"


def test_run_is_not_offered_to_a_complete_experiment_or_one_without_a_record(
    make_client, tmp_path, demo_runs
):
    client = make_client(methodology_registry=_registry(DEMO))
    page = client.get(_experiment_href(client.get("/experiments").text)).text
    assert not parse(page).find_all(tag="button", name=RUN)


def test_run_starts_the_command_with_the_exact_argv_and_streams_its_output(
    make_client, tmp_path, workspace
):
    command, calls, gate = _gated(tmp_path)
    client, href = _run_client(make_client, tmp_path, command)
    response = client.post(href + "/run", data={"name": "e1"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == href
    from fabricgym_studio.experiment_routes import experiment_runner, run_id_for

    runner = experiment_runner(client.app)
    _wait_for(lambda: calls.exists() and "step one" in (runner.get(run_id_for("e1")).output()))
    assert json.loads(calls.read_text()) == ["experiment", "run", "e1"]
    running = _progress(client, href).json()
    assert (running["state"], running["done"]) == ("running", False)
    assert running["run"] == runner.get(run_id_for("e1")).id
    assert "== step one" in running["output"]["text"]
    assert running["activity"] == "== step one"
    page = client.get(href).text
    (panel,) = [
        n
        for n in parse(page).iter()
        if n.attrs.get("data-task-id") == f"experiment-{run_id_for('e1')}"
    ]
    assert panel.attrs["data-state"] == "running"
    assert "Run e1" in page
    assert parse(page).find_all(tag="button", name=RUN)[0].attrs.get("disabled") is not None
    gate.write_text("go")
    _wait_for(lambda: runner.get(run_id_for("e1")).ended)
    done = _progress(client, href, after=running["output"]["next"], run=running["run"]).json()
    assert (done["state"], done["done"]) == ("finished", True)
    assert done["output"]["text"] == "== report written\n"


def test_a_second_run_while_the_first_is_active_is_409_with_the_message(
    make_client, tmp_path, workspace
):
    from fabricgym_studio.experiment_routes import experiment_runner, run_id_for

    command, calls, gate = _gated(tmp_path)
    client, href = _run_client(make_client, tmp_path, command)
    assert (
        client.post(href + "/run", data={"name": "e1"}, follow_redirects=False).status_code == 303
    )
    runner = experiment_runner(client.app)
    first = runner.get(run_id_for("e1"))
    _wait_for(lambda: calls.exists())
    try:
        again = client.post(href + "/run", data={"name": "e1"}, headers={"HX-Request": "true"})
        assert again.status_code == 409
        assert "e1 is already running" in again.text
        # The refused reply holds no Run button; the panel it shows is the first run's.
        assert not parse(again.text).find_all(tag="button", name=RUN)
        assert "experiment-" + run_id_for("e1") in again.text
        # Never two processes: one active run, the same one, one start of the command.
        assert runner.active() == [first] and runner.get(run_id_for("e1")) is first
        assert (tmp_path / "starts.log").read_text() == "start\n"
        # The page's Run is disabled while it runs.
        (button,) = parse(client.get(href).text).find_all(tag="button", name=RUN)
        assert "disabled" in button.attrs
    finally:
        gate.write_text("go")
        assert first.wait(10) == 0
    assert (tmp_path / "starts.log").read_text() == "start\n"
    assert runner.active() == []


def test_a_fresh_runner_shows_a_logged_run_as_unfinished(make_client, tmp_path, workspace):
    command, _, _ = _gated(tmp_path)
    client, href = _run_client(make_client, tmp_path, command)
    from fabricgym_studio.experiment_routes import experiment_runner, run_id_for

    logs = experiment_runner(client.app).state_dir / "lab-commands"
    logs.mkdir(parents=True, exist_ok=True)
    key = run_id_for("e1")
    (logs / f"{key}.log").write_text("== step one\n")
    (logs / f"{key}.json").write_text(
        json.dumps({"action": "run", "argv": ["experiment", "run", "e1"], "returncode": None})
    )
    doc = _progress(client, href).json()
    assert (doc["state"], doc["done"], doc["run"]) == ("unfinished", True, "logged")
    assert "Run e1" in client.get(href).text


def test_a_logged_create_is_no_run(make_client, tmp_path, workspace):
    command, _, _ = _gated(tmp_path)
    client, href = _run_client(make_client, tmp_path, command)
    from fabricgym_studio.experiment_routes import experiment_runner, run_id_for

    logs = experiment_runner(client.app).state_dir / "lab-commands"
    logs.mkdir(parents=True, exist_ok=True)
    key = run_id_for("e1")
    (logs / f"{key}.log").write_text("created\n")
    (logs / f"{key}.json").write_text(json.dumps({"action": "create", "returncode": 0}))
    assert _progress(client, href).status_code == 404
    assert "data-task-id" not in client.get(href).text


def test_progress_is_404_without_a_run_and_409_for_a_stale_run(make_client, tmp_path, workspace):
    command, _, gate = _gated(tmp_path)
    client, href = _run_client(make_client, tmp_path, command)
    assert _progress(client, href).status_code == 404
    client.post(href + "/run", data={"name": "e1"})
    assert _progress(client, href, run="deadbeef").status_code == 409
    gate.write_text("go")


def test_run_of_another_name_or_without_a_record_is_404(make_client, tmp_path, workspace):
    command, calls, _ = _gated(tmp_path)
    client, href = _run_client(make_client, tmp_path, command)
    assert client.post(href + "/run", data={"name": "other"}).status_code == 404
    assert not calls.exists()


def test_the_page_redraws_its_header_and_body_when_the_run_ends(make_client, tmp_path, workspace):
    from fabricgym_studio.experiment_routes import experiment_runner, run_id_for

    command, _, gate = _gated(tmp_path)
    client, href = _run_client(make_client, tmp_path, command)
    tree = parse(client.get(href).text)
    for ident in ("experiment-head", "experiment-body"):
        node = tree.by_id(ident)
        assert node.attrs["hx-trigger"] == "experiment-changed from:body"
        assert node.attrs["hx-get"] == "/experiments/by-name/e1"
    try:
        reply = client.post(href + "/run", data={"name": "e1"}, headers={"HX-Request": "true"})
        assert reply.headers["HX-Trigger"] == "experiment-changed"
        done_event = parse(reply.text).find(tag="section").attrs["data-done-event"]
        assert done_event == "experiment-changed"
    finally:
        # Release the gated command and reap it, so no process outlives the test.
        gate.write_text("go")
        run = experiment_runner(client.app).get(run_id_for("e1"))
        if run is not None:
            assert run.wait(10) == 0


def test_when_the_run_ends_the_experiment_has_a_new_key_and_its_page_shows_the_result(
    make_client, tmp_path, workspace
):
    from fabricgym_studio.experiment_routes import experiment_runner, run_id_for

    command, calls, gate = _gated(tmp_path)
    client, href = _run_client(make_client, tmp_path, command)
    assert not _report_links(client.get(href).text)
    client.post(href + "/run", data={"name": "e1"})
    runner = experiment_runner(client.app)
    run = runner.get(run_id_for("e1"))
    _wait_for(lambda: calls.exists())
    # The page at the record-only key shows the panel while the run goes on.
    assert f"experiment-{run_id_for('e1')}" in client.get(href).text
    # What the command does before it exits 0: the runs that fill the plan's slots, which
    # give the experiment a comparability key, so a new URL.
    runs = runs_dir(tmp_path)
    _run(runs, "b1", 1)
    _run(runs, "s200", 2, kind="step", step=200)
    gate.write_text("go")
    assert run.wait(10) == 0
    assert client.get(href).status_code == 404  # the old key is gone
    # The panel's poll names the experiment, so it still answers.
    done = _progress(client, href, run=run.id).json()
    assert (done["state"], done["done"]) == ("finished", True)
    # And the redraw's GET (hx-get, by name) lands on the experiment's current page.
    redraw = client.get("/experiments/by-name/e1", headers={"HX-Request": "true"})
    assert redraw.status_code == 200
    current = redraw.headers["HX-Replace-Url"]  # the address bar becomes the new key's URL
    assert current.startswith("/experiment/demo.sweep/") and current != href
    plain = client.get("/experiments/by-name/e1", follow_redirects=False)
    assert (plain.status_code, plain.headers["location"]) == (303, current)
    for html in (redraw.text, client.get(current).text):
        tree = parse(html)
        assert len(_report_links(html)) == 1
        assert not tree.find_all(tag="button", name=RUN)
        assert "planned, no run yet" not in html
        for run_id in ("b1", "s200"):
            assert tree.find_all(role="link", name=run_id)
        assert tree.by_id("experiment-head").find_all(text="complete")


def test_by_name_redirects_to_the_newest_experiment_of_that_name(make_client, tmp_path, workspace):
    command, _, _ = _gated(tmp_path)
    client, href = _run_client(make_client, tmp_path, command)
    first = client.get("/experiments/by-name/e1", follow_redirects=False)
    assert (first.status_code, first.headers["location"]) == (303, href)
    assert client.get("/experiments/by-name/nope").status_code == 404
    assert client.get("/partials/experiments/by-name/nope/run/progress").status_code == 404


# The read-only gate: a studio bound to a non-loopback address starts nothing
# (the lab pages' own refusal).


def test_a_read_only_studio_offers_no_create_and_refuses_it(make_client, tmp_path, workspace):
    from fabricgym_studio.security import NOT_LOOPBACK as READ_ONLY

    _deploy(workspace, "link-failure-clos")
    command, calls = _recorder(tmp_path)
    client = make_client(
        host="0.0.0.0",
        methodology_registry=_registry(_preset_methodology()),
        lab_command=command,
    )
    page = client.get("/methodologies").text
    tree = parse(page)
    assert not tree.find_all(tag="form") and not tree.find_all(
        tag="button", name="Create experiment"
    )
    assert READ_ONLY in unescape(page)
    response = client.post(
        "/methodologies/demo.sweep/presets/readme-demo/create",
        data={"name": "cut-one", "target": "link-failure-clos"},
        follow_redirects=False,
    )
    assert response.status_code == 403
    assert READ_ONLY in unescape(response.text)
    assert not calls.exists()


def test_a_read_only_studio_offers_no_run_and_refuses_it(make_client, tmp_path, workspace):
    from fabricgym_studio.experiment_routes import experiment_runner
    from fabricgym_studio.security import NOT_LOOPBACK as READ_ONLY

    command, calls, _ = _gated(tmp_path)
    _record(tmp_path, "e1", plan=(["base", "step-200"], True, "rig-a"))
    client = make_client(host="0.0.0.0", methodology_registry=_registry(DEMO), lab_command=command)
    href = _experiment_href(client.get("/experiments").text)
    assert not parse(client.get(href).text).find_all(tag="button", name=RUN)
    for headers in ({}, {"HX-Request": "true"}):
        response = client.post(
            href + "/run", data={"name": "e1"}, headers=headers, follow_redirects=False
        )
        assert response.status_code == 403
        assert READ_ONLY in unescape(response.text)
    assert not calls.exists() and experiment_runner(client.app).active() == []


def test_a_refused_duplicate_create_leaves_the_experiments_run_visible(
    make_client, tmp_path, workspace
):
    from fabricgym_studio.experiment_routes import create_id_for, run_id_for

    assert create_id_for("e1") != run_id_for("e1")
    int(create_id_for("e1"), 16)
    _deploy(workspace, "link-failure-clos")
    script = tmp_path / "either.py"
    script.write_text(
        "import sys\n"
        "if sys.argv[1:3] == ['experiment', 'create']:\n"
        "    print('error: exists'); sys.exit(2)\n"
        "print('== ran')\n"
    )
    _record(tmp_path, "e1", plan=(["base", "step-200"], True, "rig-a"))
    client = make_client(
        methodology_registry=_registry(_preset_methodology()),
        lab_command=(sys.executable, str(script)),
    )
    href = _experiment_href(client.get("/experiments").text)
    assert client.post(href + "/run", data={"name": "e1"}).status_code in (200, 303)
    from fabricgym_studio.experiment_routes import experiment_runner

    run = experiment_runner(client.app).get(run_id_for("e1"))
    assert run.wait(10) == 0
    refused = client.post(
        "/methodologies/demo.sweep/presets/readme-demo/create",
        data={"name": "e1", "target": "link-failure-clos"},
    )
    assert refused.status_code == 422 and "error: exists" in refused.text
    page = client.get("/experiments/by-name/e1").text
    assert (
        f"experiment-{run_id_for('e1')}" in page
        and "== ran"
        in client.get("/partials/experiments/by-name/e1/run/progress").json()["output"]["text"]
    )


def test_run_refuses_a_dash_led_name(make_client, tmp_path, workspace):
    command, calls, _ = _gated(tmp_path)
    _record(tmp_path, "--help", plan=(["base", "step-200"], True, "rig-a"))
    client = make_client(methodology_registry=_registry(DEMO), lab_command=command)
    href = _experiment_href(client.get("/experiments").text)
    response = client.post(href + "/run", data={"name": "--help"}, follow_redirects=False)
    assert response.status_code == 422 and "leading dash" in response.text
    assert not calls.exists()


def test_by_name_prefers_the_experiment_with_a_record(make_client, tmp_path, workspace):
    _record(tmp_path, "e1", plan=(["base", "step-200"], True, "rig-a"))
    # A newer experiment of the same name under another methodology, from runs alone.
    finished_run(
        runs_dir(tmp_path),
        "other-run",
        tags={
            "demo.rig": "rig-a",
            "demo.kind": "base",
            METHODOLOGY_TAG: "demo.other",
            EXPERIMENT_TAG: "e1",
        },
        start="2030-01-01T00:00:00+00:00",
    )
    client = make_client(
        methodology_registry=_registry(DEMO, _methodology(id="demo.other")),
        lab_command=_gated(tmp_path)[0],
    )
    rows = client.get("/experiments").text
    assert rows.count('href="/experiment/') == 2
    found = client.get("/experiments/by-name/e1", follow_redirects=False)
    assert found.headers["location"].startswith("/experiment/demo.sweep/")


# --- what an experiment sets up, before it runs ---


def _setup_record(root, name="e1", *, preset="readme-demo"):
    def cap(name, node, interface):
        return {
            "name": name,
            "kind": "clab-rate",
            "target": {"node": node, "interface": interface},
            "params": {"rate": "1gbit"},
            "trigger": {"anchor": {"kind": "run_start"}},
        }

    write_experiment_record(
        root,
        name,
        "demo.sweep",
        target="link-failure-clos",
        preset=preset,
        params={"cycles": 5, "locations": ["leaf1:eth2->spine2"]},
        impairments=[cap("cap-a", "leaf1", "eth1"), cap("cap-b", "spine2", "eth2")],
    )


def _setup_page(make_client, tmp_path, **kw):
    _setup_record(tmp_path, **kw)
    client = make_client(methodology_registry=_registry(_preset_methodology()))
    return parse(client.get(_experiment_href(client.get("/experiments").text)).text)


def test_the_setup_card_names_the_preset_target_parameters_and_impairments(make_client, tmp_path):
    card = _card(_setup_page(make_client, tmp_path), "Setup")
    text = " ".join(card.text.split())
    assert "Cut one cable (README demo)" in text
    assert PRESET.description in text
    pairs = dict(
        zip(
            [" ".join(n.text.split()) for n in card.iter() if n.tag == "dt"],
            [" ".join(n.text.split()) for n in card.iter() if n.tag == "dd"],
            strict=True,
        )
    )
    assert pairs["Target"] == "link-failure-clos"
    assert pairs["cycles"] == "5"
    assert pairs["locations"] == "leaf1:eth2->spine2"
    # Impairments of one kind and settings are one line listing where they apply.
    assert pairs["Impairments"] == (
        "clab-rate rate 1gbit, from the run's start, on 2 places: leaf1 eth1, spine2 eth2"
    )


def test_a_record_without_a_preset_has_no_preset_line(make_client, tmp_path):
    card = _card(_setup_page(make_client, tmp_path, preset=None), "Setup")
    text = card.text.replace(str(tmp_path), "")  # the record's path holds the test's name
    assert "Cut one cable" not in text and "preset" not in text.lower()


def test_run_names_the_target_it_runs_against(make_client, tmp_path, workspace):
    page = _setup_page(make_client, tmp_path)
    (button,) = page.find_all(tag="button", name="Run on link-failure-clos")
    assert button.attrs["type"] == "submit"


def test_slots_with_no_choice_are_a_plain_list_without_apply_choices(make_client, tmp_path):
    _record(tmp_path, "e1", plan=(["base", "step-200"], True, ""))
    client = make_client(methodology_registry=_registry(DEMO))
    page = parse(client.get(_experiment_href(client.get("/experiments").text)).text)
    assert not page.find_all(role="button", name="Apply Choices")
    assert not [n for n in page.iter() if n.tag == "form" and "slot-form" in _classes(n)]
    card = _card(page, "Slots")
    assert [" ".join(li.text.split()) for li in card.iter() if li.tag == "li"] == [
        "base: no run yet",
        "step-200: no run yet",
    ]
    assert "pick slot" not in page.text


def test_a_slot_with_one_run_links_it_in_the_plain_list(make_client, tmp_path):
    _run(runs_dir(tmp_path), "b1", 1)
    client = make_client(methodology_registry=_registry(DEMO))
    page = parse(client.get(_experiment_href(client.get("/experiments").text)).text)
    assert not page.find_all(role="button", name="Apply Choices")
    (item,) = [li for li in _card(page, "Slots").iter() if li.tag == "li"]
    assert item.find(role="link", name="b1").attrs["href"] == "/run/b1"


def _ids_in_order(page: Node) -> list[str]:
    return [n.attrs["id"] for n in page.iter() if n.attrs.get("id")]


def test_setup_sits_above_the_run_output_and_is_open_before_the_first_run(make_client, tmp_path):
    page = _setup_page(make_client, tmp_path)
    card = _card(page, "Setup")
    assert card.tag == "details" and "open" in card.attrs
    ids = _ids_in_order(page)
    # The process reads down the page: what it sets up, then the run, then its slots.
    assert (
        ids.index("experiment-setup")
        < ids.index("experiment-output")
        < ids.index("experiment-body")
    )


def test_setup_folds_once_the_experiment_has_run(make_client, tmp_path):
    _setup_record(tmp_path)
    _run(runs_dir(tmp_path), "b1", 1)
    client = make_client(methodology_registry=_registry(DEMO))  # a run_key, so b1 groups
    hrefs = re.findall(r'href="(/experiment/[^"]+)"', client.get("/experiments").text)
    page = parse(client.get(hrefs[0]).text)
    assert page.find(role="link", name="b1")  # the run is the experiment's
    card = _card(page, "Setup")
    assert card.tag == "details" and "open" not in card.attrs


def test_setup_redraws_with_the_page_when_a_run_starts_or_ends(make_client, tmp_path):
    page = _setup_page(make_client, tmp_path)
    region = page.by_id("experiment-setup")
    assert region.attrs["hx-trigger"] == "experiment-changed from:body"
    assert region.attrs["hx-select"] == "#experiment-setup"


SET_PRESET = Preset(
    name="capped",
    title="Capped cut",
    description="Caps links, then cuts one.",
    params={"cycles": 5, "locations": ["leaf1:eth2->spine2"]},
    impairments=(
        {
            "name": "cap-a",
            "kind": "clab-rate",
            "target": {"node": "leaf1", "interface": "eth1"},
            "params": {"rate": "1gbit"},
            "trigger": {"anchor": {"kind": "run_start"}},
        },
    ),
)


def test_a_preset_shows_what_it_sets_before_create(make_client, tmp_path, workspace, monkeypatch):
    _deploy(workspace, "link-failure-clos")
    monkeypatch.setattr(
        "fabricgym_studio.experiment_routes.methodology_source",
        lambda id, registry: Path("/src/demo/definition.py"),
    )
    methodology = Methodology(
        id="demo.sweep",
        title="Demo sweep",
        params=_Params,
        key=lambda p, t: "k",
        run_key=lambda m: None,
        slot=_slot,
        label=lambda m: "x",
        plan=lambda p, f, d: Next((), complete=True),
        presets=(SET_PRESET,),
    )
    page = make_client(methodology_registry=_registry(methodology)).get("/methodologies").text
    (section,) = [
        n
        for n in parse(page).find_all(tag="section")
        if "Capped cut" in n.text and "preset" in n.attrs.get("class", "").split()
    ]
    pairs = dict(
        zip(
            [" ".join(n.text.split()) for n in section.iter() if n.tag == "dt"],
            [" ".join(n.text.split()) for n in section.iter() if n.tag == "dd"],
            strict=True,
        )
    )
    assert pairs["cycles"] == "5"
    assert pairs["locations"] == "leaf1:eth2->spine2"
    assert pairs["Impairments"] == "clab-rate rate 1gbit, from the run's start, on leaf1 eth1"
    text = " ".join(section.text.split())
    assert "Defined in /src/demo/definition.py" in text
    assert "edit before its first run" in text


def test_a_preset_with_no_source_file_has_no_defined_in_line(make_client, tmp_path, workspace):
    _deploy(workspace, "link-failure-clos")
    page = _preset_client(make_client, tmp_path).get("/methodologies").text
    assert "Defined in" not in page


def test_the_setup_card_names_the_record_and_offers_edit_before_the_first_run(
    make_client, tmp_path
):
    page = _setup_page(make_client, tmp_path)
    card = _card(page, "Setup")
    text = " ".join(card.text.split())
    (found,) = group_experiments(_registry(_preset_methodology()), [], tmp_path)
    assert found.setup is not None and found.setup.path is not None
    assert found.setup.path.parent.name == "e1"
    assert str(found.setup.path) in text
    assert "can be edited until the first run" in text
    link = card.find(role="link", name="Edit Record")
    assert link.attrs["href"] == "/labs/experiment/file?path=e1"


def test_edit_record_is_gone_once_the_experiment_has_run(make_client, tmp_path):
    _setup_record(tmp_path)
    _run(runs_dir(tmp_path), "b1", 1)
    client = make_client(methodology_registry=_registry(DEMO))
    hrefs = re.findall(r'href="(/experiment/[^"]+)"', client.get("/experiments").text)
    card = _card(parse(client.get(hrefs[0]).text), "Setup")
    assert not card.find_all(role="link", name="Edit Record")
    assert "can be edited" not in card.text


def test_edit_record_is_not_offered_without_edit_files(make_client, tmp_path):
    from fabricgym_studio.security import RUN_COMMANDS, Access

    _setup_record(tmp_path)
    client = make_client(
        methodology_registry=_registry(_preset_methodology()),
        access_policy=lambda r: Access(frozenset({RUN_COMMANDS}), "read-only here"),
    )
    page = parse(client.get(_experiment_href(client.get("/experiments").text)).text)
    assert not _card(page, "Setup").find_all(role="link", name="Edit Record")


# A command stopped by a plugin namespace change (plugin-namespaces.md#d8, R4).


def test_create_stopped_by_a_namespace_change_says_how_to_accept_it(
    make_client, tmp_path, workspace
):
    import html

    from fabricgym_studio.tasks import NAMESPACE_CHANGED_NOTE

    _deploy(workspace, "link-failure-clos")
    command, _ = _recorder(tmp_path, exit_code=4, text="error: fabricgym-otg now declares 'x'")
    client = _preset_client(make_client, tmp_path, command)
    response = client.post(
        "/methodologies/demo.sweep/presets/readme-demo/create",
        data={"name": "cut-one", "target": "link-failure-clos"},
        follow_redirects=False,
    )
    assert response.status_code == 422
    assert "error: fabricgym-otg now declares &#39;x&#39;" in response.text
    assert "fabricgym plugins accept" in response.text
    assert html.escape(NAMESPACE_CHANGED_NOTE) in response.text


def test_a_run_stopped_by_a_namespace_change_shows_its_own_panel(make_client, tmp_path, workspace):
    from fabricgym_studio.experiment_routes import experiment_runner, run_id_for

    command, _ = _recorder(tmp_path, exit_code=4, text="error: fabricgym-otg now declares 'x'")
    client, href = _run_client(make_client, tmp_path, command)
    client.post(href + "/run", data={"name": "e1"}, follow_redirects=False)
    runner = experiment_runner(client.app)
    _wait_for(lambda: runner.get(run_id_for("e1")).ended)
    page = client.get(href).text
    assert "Plugin namespace changed" in page
    assert "fabricgym plugins accept" in page and "in a terminal" in page
    assert "exit 4" not in page
    assert _progress(client, href).json()["reason"] == "plugin namespace changed"


def test_a_run_that_fails_otherwise_is_a_plain_failure(make_client, tmp_path, workspace):
    from fabricgym_studio.experiment_routes import experiment_runner, run_id_for

    command, _ = _recorder(tmp_path, exit_code=5, text="boom")
    client, href = _run_client(make_client, tmp_path, command)
    client.post(href + "/run", data={"name": "e1"}, follow_redirects=False)
    runner = experiment_runner(client.app)
    _wait_for(lambda: runner.get(run_id_for("e1")).ended)
    page = client.get(href).text
    assert "exit 5" in page and "Plugin namespace changed" not in page
