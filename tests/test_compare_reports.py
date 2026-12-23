import sys
import time

import pytest
from fabricgym.reporting import ReportRegistry, report_ids
from fabricgym.runs import runs_dir
from fabricgym.testing import T0_NS, finished_run, write_logs

from tests.a11y import Node, ancestors, field_label, parse
from tests.conftest import manifest_path

pytestmark = pytest.mark.unit

# Writes one rendered report into the job's out_dir, like the real worker.
RENDERED_STANDIN = (
    "import json,sys,pathlib;"
    "job=json.loads(pathlib.Path(sys.argv[1]).read_text());"
    "out=pathlib.Path(job['out_dir']);"
    "(out/'r.html').write_text('<html><body>hello</body></html>');"
    "(out/'index.json').write_text(json.dumps([{'id':'x.r','title':'R','status':'rendered',"
    "'html':'r.html','verdict':'pass','reasons':[],'error':None}]))"
)


def _sections(text: str) -> tuple[list[Node], Node | None]:
    """The report sections, and the one collapsed line of reports that don't apply."""
    details = parse(text).find_all(tag="details")
    refused = [d for d in details if "apply to" in d.find(tag="summary").text]
    return [d for d in details if d not in refused], (refused[0] if refused else None)


def _bare(tmp_path):
    runs = runs_dir(tmp_path)
    finished_run(runs, "a")
    finished_run(runs, "b")
    return tmp_path


def _poll(client, url, timeout=120.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        r = client.get(url)
        if "data-progress-url" not in r.text:  # no live task panel: the render ended
            return r
        time.sleep(0.1)
    raise AssertionError("render did not finish")


def test_bare_runs_land_on_reports(make_client, tmp_path):
    client = make_client(root=_bare(tmp_path))
    r = client.get("/compare/auto?runs=a,b", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/compare/reports?runs=a,b"


def test_reports_tab_container_loads_the_partial(make_client, tmp_path):
    page = make_client(root=_bare(tmp_path)).get("/compare/reports?runs=a,b").text
    assert 'href="/compare/reports?runs=a,b"' in page
    assert 'hx-get="/partials/compare-reports?runs=a,b"' in page and 'hx-trigger="load"' in page


def test_real_worker_renders_and_lists_refusals(make_client, tmp_path):
    client = make_client(root=_bare(tmp_path))
    done = _poll(client, "/partials/compare-reports?runs=a,b")
    assert "fabricgym.workload_diagnostics" in done.text
    # bare manifests: no installed report applies (core's and any plugin's), and nothing renders
    installed = len(report_ids(report_registry=ReportRegistry()))
    assert f"{installed} reports don't apply to these runs" in done.text
    assert "No report applies to these runs." in done.text and "<iframe" not in done.text
    assert "load delay:2s" not in done.text and "task-panel" not in done.text  # finished
    cached = [
        p for p in (tmp_path / ".fabricgym-studio" / "compare").iterdir() if p.name != ".staging"
    ]
    assert len(cached) == 1


def test_a_compare_render_in_progress_is_a_task_panel_that_ends_in_its_results(
    make_client, tmp_path
):
    url = "/partials/compare-reports?runs=a,b"
    client = make_client(
        root=_bare(tmp_path),
        render_command=(sys.executable, "-c", "import time; time.sleep(0.5); " + RENDERED_STANDIN),
    )
    (panel,) = parse(client.get(url).text).find_all(role="region")
    assert panel.name == "Rendering Reports · 2 runs"
    assert panel.attrs["data-final-url"] == url
    assert panel.attrs["data-final-target"] == "#compare-reports"
    assert panel.find(role="progressbar", name="Reports rendered")
    # What the panel fetches at the end fills #compare-reports; it holds no second one.
    done = _poll(client, url)
    assert "<iframe" in done.text and 'id="compare-reports"' not in done.text
    assert not parse(done.text).find_all(role="region")


def test_reversed_order_is_a_separate_render(make_client, tmp_path):
    client = make_client(
        root=_bare(tmp_path), render_command=(sys.executable, "-c", RENDERED_STANDIN)
    )
    _poll(client, "/partials/compare-reports?runs=a,b")
    _poll(client, "/partials/compare-reports?runs=b,a")
    cached = [
        p for p in (tmp_path / ".fabricgym-studio" / "compare").iterdir() if p.name != ".staging"
    ]
    assert len(cached) == 2


def test_rendered_report_is_framed_and_served_sandboxed(make_client, tmp_path):
    client = make_client(
        root=_bare(tmp_path), render_command=(sys.executable, "-c", RENDERED_STANDIN)
    )
    done = _poll(client, "/partials/compare-reports?runs=a,b")
    frame = parse(done.text).find(tag="iframe")
    assert frame.attrs["sandbox"] == "allow-scripts" and "style" not in frame.attrs
    src = frame.attrs["data-src"]
    page = client.get(src)
    assert page.status_code == 200 and "hello" in page.text
    assert page.headers["content-security-policy"] == "sandbox allow-scripts"
    digest = src.split("/")[3]
    assert (tmp_path / ".fabricgym-studio" / "compare" / digest / "last-opened").is_file()


@pytest.mark.parametrize(
    "url",
    [
        "/compare/report/0000000000000000/r.html",
        "/compare/report/..%2F..%2F{manifest}",
        "/compare/report/ZZZZ/r.html",
    ],
)
def test_unknown_or_crafted_report_paths_are_404(make_client, tmp_path, url):
    client = make_client(
        root=_bare(tmp_path), render_command=(sys.executable, "-c", RENDERED_STANDIN)
    )
    _poll(client, "/partials/compare-reports?runs=a,b")
    manifest = manifest_path(tmp_path, "a").relative_to(tmp_path).as_posix()
    assert client.get(url.format(manifest=manifest)).status_code == 404


def test_failed_render_offers_retry_and_is_not_resubmitted_by_polling(make_client, tmp_path):
    client = make_client(
        root=_bare(tmp_path),
        render_command=(sys.executable, "-c", "import sys, time; time.sleep(0.3); sys.exit(9)"),
    )
    done = _poll(client, "/partials/compare-reports?runs=a,b")
    assert "exit status 9" in done.text
    assert 'hx-post="/partials/compare-reports?runs=a,b"' in done.text
    again = client.get("/partials/compare-reports?runs=a,b")
    assert "exit status 9" in again.text  # a GET shows the failure; it does not start a new job
    retried = client.post(
        "/partials/compare-reports?runs=a,b", headers={"Origin": "http://testserver"}
    )
    assert retried.status_code == 200
    assert "exit status 9" not in retried.text  # a fresh job, waiting or running


def test_reports_partial_rejects_bad_run_sets(make_client, tmp_path):
    client = make_client(root=_bare(tmp_path))
    for runs in ("a", "a,a", "a,nope"):
        assert client.get(f"/partials/compare-reports?runs={runs}").status_code == 400


def test_auto_prefers_a_panel_tab_over_reports_and_lands_on_trailing_tabs(make_client, tmp_path):
    runs = runs_dir(tmp_path)
    for name in ("a", "b"):
        write_logs(finished_run(runs, name), [(T0_NS, "INFO", f"{name} logs")])
    r = make_client().get("/compare/auto?runs=a,b", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/compare/logs?runs=a,b"


def test_damaged_cached_render_is_rerendered_not_404(make_client, tmp_path):
    client = make_client(
        root=_bare(tmp_path), render_command=(sys.executable, "-c", RENDERED_STANDIN)
    )
    done = _poll(client, "/partials/compare-reports?runs=a,b")
    src = parse(done.text).find(tag="iframe").attrs["data-src"]
    digest = src.split("/")[3]
    (tmp_path / ".fabricgym-studio" / "compare" / digest / "r.html").unlink()
    again = _poll(client, "/partials/compare-reports?runs=a,b")
    page = client.get(src)
    assert page.status_code == 200 and "hello" in page.text
    assert parse(again.text).find(tag="iframe").attrs["sandbox"] == "allow-scripts"


# A worker whose one report errored: the job finishes done, but is not kept.
ERRORED_STANDIN = (
    "import json,sys,pathlib;"
    "job=json.loads(pathlib.Path(sys.argv[1]).read_text());"
    "out=pathlib.Path(job['out_dir']);"
    "(out/'index.json').write_text(json.dumps([{'id':'x.r','title':'R','status':'error',"
    "'html':None,'verdict':None,'reasons':[],'error':'boom'}]))"
)


def test_done_but_uncached_render_offers_retry_that_starts_a_fresh_job(make_client, tmp_path):
    client = make_client(
        root=_bare(tmp_path), render_command=(sys.executable, "-c", ERRORED_STANDIN)
    )
    done = _poll(client, "/partials/compare-reports?runs=a,b")
    (banner,) = [n for n in parse(done.text).find_all(role="status") if "Shown, not kept" in n.text]
    retry = banner.find(role="button", name="Retry")
    assert retry.attrs["hx-post"] == "/partials/compare-reports?runs=a,b"
    retried = client.post(
        "/partials/compare-reports?runs=a,b", headers={"Origin": "http://testserver"}
    )
    assert retried.status_code == 200
    final = _poll(client, "/partials/compare-reports?runs=a,b")
    assert "Shown, not kept" in final.text and "boom" in final.text


REFUSED_STANDIN = (
    "import json,sys,pathlib;"
    "job=json.loads(pathlib.Path(sys.argv[1]).read_text());"
    "out=pathlib.Path(job['out_dir']);"
    "(out/'index.json').write_text(json.dumps([{'id':'x.r','title':'R','status':'refused',"
    "'html':None,'verdict':None,'reasons':['not applicable'],'error':None}]))"
)


def test_all_refused_render_is_marked_opened_when_shown(make_client, tmp_path):
    client = make_client(
        root=_bare(tmp_path), render_command=(sys.executable, "-c", REFUSED_STANDIN)
    )
    done = _poll(client, "/partials/compare-reports?runs=a,b")
    assert "not applicable" in done.text and "<iframe" not in done.text
    cached = [
        p for p in (tmp_path / ".fabricgym-studio" / "compare").iterdir() if p.name != ".staging"
    ]
    assert len(cached) == 1
    assert (cached[0] / "last-opened").is_file()


@pytest.mark.parametrize(
    "headers", [{"sec-fetch-site": "cross-site"}, {"origin": "http://evil.example"}]
)
def test_cross_site_get_of_the_reports_partial_starts_no_render(make_client, tmp_path, headers):
    client = make_client(
        root=_bare(tmp_path), render_command=(sys.executable, "-c", RENDERED_STANDIN)
    )
    r = client.get("/partials/compare-reports?runs=a,b", headers=headers)
    assert r.status_code == 403
    assert not client.app.state.render_jobs._jobs  # nothing was submitted
    same = client.get(
        "/partials/compare-reports?runs=a,b", headers={"sec-fetch-site": "same-origin"}
    )
    assert same.status_code == 200
    assert len(client.app.state.render_jobs._jobs) == 1
    _poll(client, "/partials/compare-reports?runs=a,b")


MIXED_STANDIN = (
    "import json,sys,pathlib;"
    "job=json.loads(pathlib.Path(sys.argv[1]).read_text());"
    "out=pathlib.Path(job['out_dir']);"
    "(out/'a.html').write_text('<p>a</p>');"
    "o=lambda i,t,s,h=None,r=(),e=None:{'id':i,'title':t,'status':s,'html':h,'verdict':None,"
    "'reasons':list(r),'error':e};"
    "(out/'index.json').write_text(json.dumps(["
    "o('x.a','Applies','rendered','a.html'),"
    "o('x.b','Bee report','refused',r=['needs a baseline run']),"
    "o('x.c','Sea report','refused',r=['not a sweep']),"
    "o('x.d','Dee report','error',e='boom')]))"
)


def test_reports_that_do_not_apply_collapse_into_one_counted_line(make_client, tmp_path):
    client = make_client(root=_bare(tmp_path), render_command=(sys.executable, "-c", MIXED_STANDIN))
    text = _poll(client, "/partials/compare-reports?runs=a,b").text
    shown, hidden = _sections(text)
    # applicable and failed reports are cards; a failure is a bug, never hidden
    shown_text = " ".join(s.text for s in shown)
    assert "Applies" in shown_text and "boom" in shown_text and "Dee report" in shown_text
    assert "Bee report" not in shown_text and "Sea report" not in shown_text
    assert hidden.find(tag="summary").text == "2 reports don't apply to these runs"
    assert "needs a baseline run" in hidden.text and "not a sweep" in hidden.text


TEN_REFUSED_STANDIN = (
    "import json,sys,pathlib;"
    "job=json.loads(pathlib.Path(sys.argv[1]).read_text());"
    "out=pathlib.Path(job['out_dir']);"
    "(out/'index.json').write_text(json.dumps([{'id':f'x.r{i}','title':f'Report {i}',"
    "'status':'refused','html':None,'verdict':None,'reasons':[f'reason {i}'],'error':None}"
    " for i in range(10)]))"
)


def test_ten_reports_that_do_not_apply_are_one_muted_card(make_client, tmp_path):
    client = make_client(
        root=_bare(tmp_path), render_command=(sys.executable, "-c", TEN_REFUSED_STANDIN)
    )
    text = _poll(client, "/partials/compare-reports?runs=a,b").text
    shown, hidden = _sections(text)
    assert shown == []
    assert {"card", "muted"} <= set(hidden.attrs["class"].split())
    assert "open" not in hidden.attrs  # folded until opened
    summary = hidden.find(tag="summary")
    assert "card-header" in summary.attrs["class"].split()
    assert summary.text == "10 reports don't apply to these runs"
    assert summary.name == "10 reports don't apply to these runs"
    assert all(f"reason {i}" in hidden.text for i in range(10))


def test_compare_reports_show_findings_is_a_switch_in_the_section_header(make_client, tmp_path):
    client = make_client(
        root=_bare(tmp_path), render_command=(sys.executable, "-c", RENDERED_STANDIN)
    )
    tree = parse(_poll(client, "/partials/compare-reports?runs=a,b").text)
    switch = tree.find(role="switch")
    assert field_label(switch) == "Show findings" and "data-findings-toggle" in switch.attrs
    assert switch.attrs["data-target"] == "#compare-reports"
    (header,) = [a for a in ancestors(switch) if "section-header" in a.attrs.get("class", "")]
    assert header.find(role="heading").text == "Reports"


def test_one_report_that_does_not_apply_reads_in_the_singular(make_client, tmp_path):
    client = make_client(
        root=_bare(tmp_path), render_command=(sys.executable, "-c", REFUSED_STANDIN)
    )
    text = _poll(client, "/partials/compare-reports?runs=a,b").text
    assert "1 report doesn" in text and "<details" in text


def test_each_report_is_a_section_that_starts_collapsed_and_loads_on_open(make_client, tmp_path):
    client = make_client(root=_bare(tmp_path), render_command=(sys.executable, "-c", MIXED_STANDIN))
    text = _poll(client, "/partials/compare-reports?runs=a,b").text
    sections, _ = _sections(text)
    assert len(sections) == 2  # the rendered report and the failed one, each collapsible
    rendered = next(s for s in sections if "Applies" in s.text)
    assert "open" not in rendered.attrs  # collapsed until clicked
    # the report is not loaded until its section is opened
    frame = rendered.find(tag="iframe")
    assert "src" not in frame.attrs and frame.attrs["data-src"].startswith("/compare/report/")
    assert "style" not in frame.attrs
    # every card's summary is named by its own title: one id each, none shared
    named = [d.find(tag="summary") for d in parse(text).find_all(tag="details")]
    ids = [s.attrs["aria-labelledby"] for s in named]
    assert len(set(ids)) == len(ids) == 3
    assert [s.name for s in named] == [
        "Applies x.a",
        "Dee report x.d Failed",
        "2 reports don't apply to these runs",
    ]
    failed = next(s for s in sections if "Dee report" in s.text)
    assert failed.find(tag="summary").text == "Dee report x.d Failed"  # the failed badge
    (alert,) = failed.find_all(role="alert")
    assert alert.text.startswith("Report failed") and "boom" in alert.text


def test_the_script_gives_a_redrawn_switch_back_its_focus():
    """A Show findings switch that held focus gets it back after its area is redrawn (its
    own fetch, or the render's final swap), only when the swap dropped focus to the page, and
    without scrolling it."""
    from pathlib import Path

    import fabricgym_studio as web

    script = (Path(web.__file__).parent / "static" / "app.js").read_text()
    keeper = script.split("let findingsFocused", 1)[1].split("\n});", 2)
    focusin, onload = keeper[0], keeper[1]
    assert 'closest("[data-findings-toggle]")' in focusin
    assert "htmx.onLoad" in onload
    assert 'querySelector("[data-findings-toggle]")' in onload
    assert "active !== document.body" in onload
    assert "focus({ preventScroll: true })" in onload


def test_the_script_loads_a_report_when_its_section_opens():
    from pathlib import Path

    import fabricgym_studio as web

    script = (Path(web.__file__).parent / "static" / "app.js").read_text()
    handler = script.split('"toggle"', 1)[1]
    assert 'classList.contains("report")' in handler and "dataset.src" in handler
    assert (
        handler.split("},", 1)[1].lstrip().startswith("true")
    )  # capture phase: toggle doesn't bubble


def _plotly_standin(version: str) -> str:
    """A worker writing one report whose page loads plotly.js `version` from the CDN, as core's do."""
    page = (
        f'<html><head><script src="https://cdn.plot.ly/plotly-{version}.min.js"></script>'
        "</head><body>chart</body></html>"
    )
    return (
        "import json,sys,pathlib;"
        "job=json.loads(pathlib.Path(sys.argv[1]).read_text());"
        "out=pathlib.Path(job['out_dir']);"
        f"(out/'r.html').write_text({page!r});"
        "(out/'index.json').write_text(json.dumps([{'id':'x.r','title':'R','status':'rendered',"
        "'html':'r.html','verdict':'pass','reasons':[],'error':None}]))"
    )


def _rendered(make_client, tmp_path, version):
    client = make_client(
        root=_bare(tmp_path), render_command=(sys.executable, "-c", _plotly_standin(version))
    )
    done = parse(_poll(client, "/partials/compare-reports?runs=a,b").text)
    frame = done.find(tag="iframe")
    (full,) = [a for a in done.find_all(role="link") if a.name.startswith("Open Full Page")]
    return client, frame.attrs["data-src"], full.attrs["href"]


def test_an_embedded_report_loads_studios_own_plotly_js(make_client, tmp_path):
    from plotly.offline import get_plotlyjs_version

    client, src, _ = _rendered(make_client, tmp_path, get_plotlyjs_version())
    assert src.endswith("/r.html?embed=1")
    page = client.get(src)
    assert '<script src="/static/plotly.min.js"></script>' in page.text
    assert "cdn.plot.ly" not in page.text
    assert page.headers["content-security-policy"] == "sandbox allow-scripts"
    assert page.headers["content-type"].startswith("text/html")


def test_open_full_page_serves_the_report_as_written_with_the_cdn(make_client, tmp_path):
    from plotly.offline import get_plotlyjs_version

    client, src, href = _rendered(make_client, tmp_path, get_plotlyjs_version())
    assert href == src.removesuffix("?embed=1") and "embed" not in href
    digest = href.split("/")[3]
    written = (tmp_path / ".fabricgym-studio" / "compare" / digest / "r.html").read_bytes()
    page = client.get(href)
    assert page.content == written and b"https://cdn.plot.ly/plotly-" in page.content
    assert page.headers["content-security-policy"] == "sandbox allow-scripts"


def test_a_report_made_with_another_plotly_js_keeps_its_cdn_copy_when_embedded(
    make_client, tmp_path
):
    client, src, _ = _rendered(make_client, tmp_path, "2.35.2")
    page = client.get(src)
    assert '<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>' in page.text
    assert "/static/plotly.min.js" not in page.text
