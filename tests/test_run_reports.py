"""The run page's Reports tab renders every registered report over the one run
on demand, through the same render jobs and cache as compare."""

import json
import re
import sys

import pytest
from fabricgym.reporting import ReportRegistry, report_ids, run_reports_dir
from fabricgym.runs import runs_dir
from fabricgym.testing import finished_run

from fabricgym_studio.tasks import Steps
from tests.a11y import Node, ancestors, field_label, parse, table_rows
from tests.conftest import installed_reports, saved_report
from tests.test_compare_reports import ERRORED_STANDIN, RENDERED_STANDIN, _poll

pytestmark = pytest.mark.unit

PARTIAL = "/partials/run-reports?run=r"


def _one(tmp_path):
    runs = runs_dir(tmp_path)
    finished_run(runs, "r")
    return tmp_path


def _refused(text: str) -> Node:
    """The one collapsed section listing the reports that don't apply."""
    (section,) = [
        n for n in parse(text).find_all(tag="details") if "apply to" in n.find(tag="summary").text
    ]
    return section


def _renders(tmp_path):
    return [
        p for p in (tmp_path / ".fabricgym-studio" / "compare").iterdir() if p.name != ".staging"
    ]


def test_reports_tab_is_always_present_and_loads_the_partial(make_client, tmp_path):
    client = make_client(root=_one(tmp_path))
    assert 'href="/run/r/reports"' in client.get("/run/r/overview").text
    page = client.get("/run/r/reports").text
    assert f'hx-get="{PARTIAL}"' in page and 'hx-trigger="load"' in page


def test_real_worker_renders_the_one_run_and_lists_refusals(make_client, tmp_path):
    client = make_client(root=_one(tmp_path))
    done = _poll(client, PARTIAL)
    # bare manifest: no installed report applies (core's and any plugin's), and nothing renders
    installed = len(report_ids(report_registry=ReportRegistry()))
    assert f"{installed} reports don't apply to this run" in done.text
    assert "fabricgym.workload_diagnostics" in done.text and "<iframe" not in done.text
    assert "load delay:2s" not in done.text and "task-panel" not in done.text
    (render,) = _renders(tmp_path)
    assert json.loads((render / "key.json").read_text())["run_ids"] == ["r"]


def test_a_render_in_progress_is_a_task_panel_polled_in_place(make_client, tmp_path):
    client = make_client(
        root=_one(tmp_path),
        render_command=(sys.executable, "-c", "import time; time.sleep(5)"),
    )
    first = client.get(PARTIAL).text
    assert "load delay:2s" not in first  # the panel's controller polls, not an htmx reload
    (panel,) = parse(first).find_all(role="region", name="Rendering Reports · this run")
    assert panel.attrs["data-progress-url"].startswith("/partials/render-progress/")
    assert panel.attrs["data-final-url"] == PARTIAL
    assert panel.attrs["data-final-target"] == "#run-reports"
    assert panel.attrs["data-poll"] == "2"
    assert panel.find(role="progressbar", name="Reports rendered")
    # Polling is silent (spec §4): no live region in what is re-sent.
    assert not panel.find_all(role="status") and not panel.find_all(role="alert")


def test_rendered_report_is_framed_and_served_sandboxed(make_client, tmp_path):
    client = make_client(
        root=_one(tmp_path), render_command=(sys.executable, "-c", RENDERED_STANDIN)
    )
    done = _poll(client, PARTIAL)
    tree = parse(done.text)
    frame = tree.find(tag="iframe")
    assert frame.attrs["sandbox"] == "allow-scripts" and "style" not in frame.attrs
    src = frame.attrs["data-src"]
    summary = tree.find(tag="summary")
    assert "Pass" in summary.text  # the verdict badge
    # the frame asks for the embedded form; Open Full Page, the page as core wrote it
    assert src.endswith("?embed=1")
    assert tree.find(role="link", name="Open Full Page").attrs["href"] == src.removesuffix(
        "?embed=1"
    )
    page = client.get(src)
    assert page.status_code == 200 and "hello" in page.text
    assert page.headers["content-security-policy"] == "sandbox allow-scripts"


def _report_cards(tree: Node) -> list[Node]:
    return [d for d in tree.find_all(tag="details") if "report" in d.attrs["class"].split()]


def test_a_rendered_report_is_a_card_whose_summary_is_its_header_row(make_client, tmp_path):
    """The header row carries the title, the id, the verdict badge and "Open Full Page"
    (a quiet link to a new tab); the body is the frame alone (ui-refinement.md#results)."""
    client = make_client(
        root=_one(tmp_path), render_command=(sys.executable, "-c", RENDERED_STANDIN)
    )
    tree = parse(_poll(client, PARTIAL).text)
    (card,) = _report_cards(tree)
    assert "card" in card.attrs["class"].split()
    summary, *body = [c for c in card.children if isinstance(c, Node)]
    assert summary.tag == "summary" and "card-header" in summary.attrs["class"].split()
    (title,) = [n for n in summary.iter() if "card-title" in n.attrs.get("class", "").split()]
    assert title.text.startswith("R ")
    assert summary.find_all(text="x.r") and summary.find_all(text="Pass")  # id, badge
    link = summary.find(role="link", name="Open Full Page")
    assert link.attrs["target"] == "_blank" and link.attrs["rel"] == "noopener"
    assert "btn-quiet" in link.attrs["class"].split()
    (actions,) = [a for a in ancestors(link) if "card-actions" in a.attrs.get("class", "")]
    assert actions.parent is summary  # the row's right-hand group
    # The summary is named by its title group alone, not by the link inside it.
    assert summary.attrs["aria-labelledby"] == title.attrs["id"] == "report-x-r"
    assert summary.name == "R x.r Pass" and "Open Full Page" not in summary.name
    assert [n.tag for n in body] == ["iframe"]
    (frame,) = body
    assert "report-frame" in frame.attrs["class"].split()
    # its size is the stylesheet's (--size-report-frame), never the markup's
    assert not {"style", "height", "width"} & set(frame.attrs)


@pytest.mark.parametrize("rendered", [True, False], ids=["rendered", "rendering"])
def test_show_findings_is_a_switch_in_the_reports_section_header(make_client, tmp_path, rendered):
    command = RENDERED_STANDIN if rendered else "import time; time.sleep(5)"
    client = make_client(root=_one(tmp_path), render_command=(sys.executable, "-c", command))
    tree = parse((_poll(client, PARTIAL) if rendered else client.get(PARTIAL)).text)
    (switch,) = tree.find_all(role="switch")
    assert switch.tag == "input" and switch.attrs["type"] == "checkbox"
    assert field_label(switch) == "Show findings"
    # app.js's hook: the cookie, then the partial fetched again into its target
    assert "data-findings-toggle" in switch.attrs
    assert switch.attrs["data-url"] == PARTIAL and switch.attrs["data-target"] == "#run-reports"
    (header,) = [a for a in ancestors(switch) if "section-header" in a.attrs.get("class", "")]
    assert header.find(role="heading").text == "Reports"
    assert not tree.find_all(role="checkbox")  # one control, read as a switch


def test_saved_reports_are_still_listed_beside_the_render(make_client, tmp_path):
    _one(tmp_path)
    runs = runs_dir(tmp_path)
    saved_report(
        run_reports_dir(tmp_path, "r"), "s", "<h1>Saved</h1>", title="Saved one", verdict="fail"
    )
    page = make_client().get("/run/r/reports").text
    assert "Saved one" in page and "/run/r/report/s.html" in page
    assert f'hx-get="{PARTIAL}"' in page


def test_saved_reports_are_a_table_of_report_and_verdict_in_a_card(make_client, tmp_path):
    _one(tmp_path)
    directory = run_reports_dir(tmp_path, "r")
    saved_report(directory, "s", "<h1>Saved</h1>", title="Saved one", verdict="fail")
    saved_report(directory, "t", "<h1>Other</h1>", title="Saved two")
    tree = parse(make_client().get("/run/r/reports").text)
    (card,) = [
        n for n in tree.find_all(tag="section") if n.find_all(role="heading", name="Saved Reports")
    ]
    assert "card" in card.attrs["class"].split()
    table = card.find(role="table")
    rows = {row["Report"].text: row for row in table_rows(table)}
    assert set(rows) == {"Saved one", "Saved two"}
    link = rows["Saved one"]["Report"].find(role="link", name="Saved one")
    assert link.attrs["href"] == "/run/r/report/s.html"
    assert rows["Saved one"]["Verdict"].text == "Fail"  # the verdict badge's words
    assert rows["Saved two"]["Verdict"].text == ""  # no verdict, no badge


def test_failed_render_offers_retry_on_the_run_partial(make_client, tmp_path):
    client = make_client(
        root=_one(tmp_path),
        render_command=(sys.executable, "-c", "import sys, time; time.sleep(1.2); sys.exit(9)"),
    )
    done = _poll(client, PARTIAL)
    (panel,) = parse(done.text).find_all(role="region", name="Rendering Reports · this run")
    assert panel.attrs["data-state"] == "failed" and "exit status 9" in panel.text
    # How long it ran, in words (design-language.md#words), and when it ended.
    (elapsed,) = [n for n in panel.iter() if "data-task-elapsed" in n.attrs]
    assert re.fullmatch(r"[1-9]\d* s", elapsed.text), elapsed.text
    (when,) = [n for n in panel.iter() if "data-task-when" in n.attrs]
    assert when.text.startswith("at ")
    digest = panel.attrs["data-task-id"].removeprefix("render-")
    progress = client.get(f"/partials/render-progress/{digest}").json()
    assert progress["state"] == "failed" and progress["duration"] >= 1.2
    assert panel.find(role="button", name="Retry").attrs["hx-post"] == PARTIAL
    assert "exit status 9" in client.get(PARTIAL).text  # a GET does not start a new job
    retried = client.post(PARTIAL, headers={"Origin": "http://testserver"})
    assert retried.status_code == 200 and "exit status 9" not in retried.text


def test_uncached_render_banner_retries_the_run_partial(make_client, tmp_path):
    client = make_client(
        root=_one(tmp_path), render_command=(sys.executable, "-c", ERRORED_STANDIN)
    )
    done = _poll(client, PARTIAL)
    (banner,) = [n for n in parse(done.text).find_all(role="status") if "Shown, not kept" in n.text]
    assert banner.find(role="button", name="Retry").attrs["hx-post"] == PARTIAL


def test_unknown_run_is_404(make_client, tmp_path):
    client = make_client(root=_one(tmp_path))
    r = client.get("/partials/run-reports?run=nope")
    assert r.status_code == 404 and "nope" in r.text  # names the run, not a missing route
    assert not client.app.state.render_jobs._jobs


@pytest.mark.parametrize(
    "headers", [{"sec-fetch-site": "cross-site"}, {"origin": "http://evil.example"}]
)
def test_cross_site_get_starts_no_render(make_client, tmp_path, headers):
    client = make_client(
        root=_one(tmp_path), render_command=(sys.executable, "-c", RENDERED_STANDIN)
    )
    assert client.get(PARTIAL, headers=headers).status_code == 403
    assert not client.app.state.render_jobs._jobs


def test_compare_still_refuses_a_single_run(make_client, tmp_path):
    client = make_client(root=_one(tmp_path))
    assert client.get("/partials/compare-reports?runs=r").status_code == 400
    assert client.get("/compare/reports?runs=r").status_code == 400
    assert not client.app.state.render_jobs._jobs


SUGGEST_STANDIN = (
    "import json,sys,pathlib;"
    "job=json.loads(pathlib.Path(sys.argv[1]).read_text());"
    "out=pathlib.Path(job['out_dir']);"
    "(out/'index.json').write_text(json.dumps([{'id':'demo.suggests','title':'Needs a partner',"
    "'status':'refused','html':None,'verdict':None,'reasons':['needs a good run'],'error':None}]))"
)


@pytest.fixture
def suggesting_report():
    """The installed reports plus one that, refused, suggests the tree's runs tagged kind=good."""
    from fabricgym import reporting

    def suggest(run_id, manifests):
        if manifests[run_id].get("tags", {}).get("kind") == "boom":
            raise RuntimeError("bad suggest")
        good = [rid for rid, m in manifests.items() if m.get("tags", {}).get("kind") == "good"]
        return [*good, "no-such-run"]

    report = reporting.Report("demo.suggests", "Needs a partner", sections=[], suggest=suggest)
    return installed_reports(report)


def _tree(tmp_path, kind="plain"):
    runs = runs_dir(tmp_path)
    finished_run(runs, "r", tags={"workload": "demo", "kind": kind})
    finished_run(runs, "g1", tags={"workload": "demo", "kind": "good"})
    finished_run(runs, "g2", tags={"workload": "demo", "kind": "good"})
    return tmp_path


def test_a_refused_report_links_to_a_compare_with_its_suggested_runs(
    make_client, tmp_path, suggesting_report
):
    client = make_client(
        report_registry=suggesting_report,
        root=_tree(tmp_path),
        render_command=(sys.executable, "-c", SUGGEST_STANDIN),
    )
    text = _poll(client, PARTIAL).text
    link = _refused(text).find(role="link", name="Compare with 2 suggested runs")
    runs = link.attrs["href"].removeprefix("/compare/reports?runs=").split(",")
    assert runs[0] == "r" and sorted(runs[1:]) == [
        "g1",
        "g2",
    ]  # this run first; unknown ids dropped


def test_a_suggest_that_raises_offers_no_link(make_client, tmp_path, suggesting_report):
    client = make_client(
        report_registry=suggesting_report,
        root=_tree(tmp_path, kind="boom"),
        render_command=(sys.executable, "-c", SUGGEST_STANDIN),
    )
    text = _poll(client, PARTIAL).text
    assert "needs a good run" in text and "suggested run" not in text


def test_a_report_without_suggest_offers_no_link(make_client, tmp_path):
    client = make_client(
        root=_tree(tmp_path), render_command=(sys.executable, "-c", SUGGEST_STANDIN)
    )
    assert "suggested run" not in _poll(client, PARTIAL).text


def _saved(tmp_path, stem, title, **sidecar):
    saved_report(run_reports_dir(tmp_path, "r"), stem, "<p>x</p>", title=title, **sidecar)


def test_a_saved_report_without_criteria_shows_no_verdict_chip(make_client, tmp_path):
    _one(tmp_path)
    runs = runs_dir(tmp_path)
    _saved(tmp_path, "a", "Characterizes", verdict="no_criteria", criteria=[])
    _saved(tmp_path, "b", "Old characterizes", verdict="unevaluable", criteria=[])  # schema 1
    _saved(tmp_path, "c", "Judged", verdict="pass", criteria=[{"id": "x", "status": "pass"}])
    page = make_client().get("/run/r/reports").text
    rows = table_rows(parse(page).find(role="table"))
    verdicts = {row["Report"].text: row["Verdict"].text for row in rows}
    assert verdicts == {"Characterizes": "", "Old characterizes": "", "Judged": "Pass"}
    assert "unevaluable" not in page


NO_CRITERIA_STANDIN = (
    "import json,sys,pathlib;"
    "job=json.loads(pathlib.Path(sys.argv[1]).read_text());"
    "out=pathlib.Path(job['out_dir']);"
    "(out/'r.html').write_text('<p>r</p>');"
    "(out/'index.json').write_text(json.dumps([{'id':'x.r','title':'R','status':'rendered',"
    "'html':'r.html','verdict':'no_criteria','reasons':[],'error':None}]))"
)


def test_a_rendered_report_without_criteria_shows_no_verdict_chip(make_client, tmp_path):
    client = make_client(
        root=_one(tmp_path), render_command=(sys.executable, "-c", NO_CRITERIA_STANDIN)
    )
    summary = parse(_poll(client, PARTIAL).text).find(tag="summary")
    (title,) = [n for n in summary.iter() if "card-title" in n.attrs.get("class", "").split()]
    assert title.text == "R x.r"  # the title and id, no verdict badge
    assert summary.text == "R x.r Open Full Page"


def test_pages_do_no_discovery_per_request(make_client, tmp_path, suggesting_report, monkeypatch):
    # Discovery runs once, when the app is made; a runs-list poll or a reports
    # partial reads the app's registries only. Each discovering function is
    # counted both in its public namespace and wherever a dashboard module bound
    # it at import, so a per-request call through either is caught.
    from fabricgym import methodologies, reporting

    from fabricgym_studio import app, experiment_routes, routes, run_routes

    client = make_client(
        report_registry=suggesting_report,
        root=_tree(tmp_path),
        render_command=(sys.executable, "-c", SUGGEST_STANDIN),
    )
    calls: list[str] = []
    for namespace, name in [
        (reporting, "report_ids"),
        (reporting, "load_report"),
        (reporting, "discover_reports"),
        (reporting, "discover_panels"),
        (methodologies, "discover_methodologies"),
        (methodologies, "methodology_ids"),
        (methodologies, "load_methodology"),
    ]:
        real = getattr(namespace, name)

        def counted(*args, _real=real, _name=name, **kwargs):
            calls.append(_name)
            return _real(*args, **kwargs)

        monkeypatch.setattr(namespace, name, counted)
        for module in (app, routes, run_routes, experiment_routes):
            monkeypatch.setattr(module, name, counted, raising=False)
    assert client.get("/").status_code == 200
    assert client.get("/partials/runs").status_code == 200
    assert "Compare with 2 suggested runs" in _poll(client, PARTIAL).text  # reaches _suggestions
    assert calls == []


def test_show_findings_follows_the_viewers_cookie(make_client, tmp_path):
    client = make_client(
        root=_one(tmp_path), render_command=(sys.executable, "-c", RENDERED_STANDIN)
    )
    shown = parse(_poll(client, PARTIAL).text).find(role="switch")
    assert "data-findings-toggle" in shown.attrs and "checked" in shown.attrs
    client.cookies.set("fabricgym-findings", "hide")
    hidden = parse(_poll(client, PARTIAL).text).find(role="switch")
    assert "data-findings-toggle" in hidden.attrs and "checked" not in hidden.attrs
    keys = sorted(
        json.loads((r / "key.json").read_text()).get("show_findings", True)
        for r in _renders(tmp_path)
    )
    assert keys == [False, True]  # one render per choice, each cached on its own key


class StubJobs:
    """Stands in for ``RenderJobs``: every submitted key becomes ``job`` (its state,
    progress, queue place and failure), so the partial is drawn for a known job."""

    def __init__(self, **job):
        self.job = job
        self.jobs = {}

    def get(self, digest):
        return self.jobs.get(digest)

    def submit(self, key, run_dirs, *, cacheable):
        from fabricgym_studio.render_jobs import Job

        made = Job(key, submitted=100.0, **{"state": "running", **self.job})
        self.jobs[key.digest()] = made
        return made

    def snapshot(self, job):
        return job

    def result_dir(self, digest):
        return None

    def shutdown(self):
        pass


def _stubbed(make_client, tmp_path, **job):
    client = make_client(root=_one(tmp_path))
    client.app.state.render_jobs = StubJobs(**job)
    return client


THREE_OF_EIGHT = {"started": 1000.0, "progress": Steps(2, 8, "Collective Sweep", unit="Report")}


def test_a_running_render_counts_reports_on_its_bar(make_client, tmp_path):
    client = _stubbed(make_client, tmp_path, **THREE_OF_EIGHT)
    tree = parse(client.get(PARTIAL).text)
    (panel,) = tree.find_all(role="region", name="Rendering Reports · this run")
    bar = panel.find(role="progressbar", name="Reports rendered")
    assert (bar.attrs["aria-valuenow"], bar.attrs["aria-valuemax"]) == ("2", "8")
    (step,) = [n for n in panel.iter() if "data-task-step" in n.attrs]
    assert step.text == "Report 3 of 8 · Collective Sweep"
    assert panel.attrs["data-started-at"] == "1000.0"


def test_a_waiting_render_reads_its_place_in_the_queue(make_client, tmp_path):
    client = _stubbed(make_client, tmp_path, state="waiting", queue_ahead=1)
    (panel,) = parse(client.get(PARTIAL).text).find_all(role="region")
    assert panel.attrs["data-state"] == "queued"
    assert "Queued · 1 render ahead" in panel.text
    bar = panel.find(role="progressbar", name="Reports rendered")
    assert bar.attrs["data-mode"] == "queued" and "aria-valuenow" not in bar.attrs


def test_a_failed_render_keeps_its_panel_with_the_failure_in_a_well(make_client, tmp_path):
    client = _stubbed(make_client, tmp_path, state="failed", started=1000.0, failure="boom: out")
    (panel,) = parse(client.get(PARTIAL).text).find_all(role="region")
    assert panel.attrs["data-state"] == "failed" and "data-progress-url" not in panel.attrs
    well = panel.find(tag="pre")
    assert well.text == "boom: out"
    assert well.name == "Failure"  # the well holds the failure, not a task's output
    retry = panel.find(role="button", name="Retry")
    assert retry.attrs["hx-post"] == PARTIAL and retry.attrs["hx-target"] == "#run-reports"


def test_a_cached_render_shows_no_panel(make_client, tmp_path):
    client = _stubbed(make_client, tmp_path, state="done", cached=True, outcomes=[])
    tree = parse(client.get(PARTIAL).text)
    assert not tree.find_all(role="progressbar") and not tree.find_all(role="region")


def test_the_progress_route_sends_the_panels_progress_document(make_client, tmp_path):
    client = _stubbed(make_client, tmp_path, **THREE_OF_EIGHT)
    (panel,) = parse(client.get(PARTIAL).text).find_all(role="region")
    doc = client.get(panel.attrs["data-progress-url"]).json()
    assert doc["state"] == "running" and doc["done"] is False
    assert doc["steps"] == {"done": 2, "total": 8, "label": "Collective Sweep", "unit": "Report"}
    assert doc["started_at"] == 1000.0 and doc["queue_ahead"] is None
    assert doc["display"]["step_line"] == "Report 3 of 8 · Collective Sweep"
    assert doc["display"]["bar"] == {"mode": "determinate", "fraction": 0.25, "value": 2, "max": 8}
    assert doc["output"] is None


def test_the_progress_route_of_a_waiting_render_and_of_a_failed_one(make_client, tmp_path):
    client = _stubbed(make_client, tmp_path, state="waiting", queue_ahead=2)
    url = parse(client.get(PARTIAL).text).find(role="region").attrs["data-progress-url"]
    doc = client.get(url).json()
    assert doc["state"] == "queued" and doc["display"]["step_line"] == "Queued · 2 renders ahead"
    (job,) = client.app.state.render_jobs.jobs.values()
    job.state, job.failure = "failed", "boom"
    doc = client.get(url).json()
    assert doc["state"] == "failed" and doc["done"] is True


@pytest.mark.parametrize("digest", ["0123456789abcdef", "nope", "0123456789ABCDEF"])
def test_the_progress_route_of_an_unknown_render_is_404(make_client, tmp_path, digest):
    client = make_client(root=_one(tmp_path))
    assert client.get(f"/partials/render-progress/{digest}").status_code == 404
