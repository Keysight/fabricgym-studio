"""Page routes."""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote, urlencode

import pyarrow as pa
import pyarrow.csv as pacsv
import structlog
from fabricgym.reporting import (
    LineSpec,
    Panel,
    ReportRegistry,
    Requires,
    RunProbe,
    applies,
    eligible,
    run_panel,
    tabs_for,
)
from fabricgym.runs import OTEL_DATA_TABLES, SCHEMAS, QueryError, RunEntry, bind_for_display
from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from plotly.offline import get_plotlyjs_version

from fabricgym_studio import experiment_routes, run_routes
from fabricgym_studio.compare_cache import (
    INDEX_FILE,
    STAGING_DIRNAME,
    cache_root,
    load,
    make_key,
    touch_opened,
)
from fabricgym_studio.compare_header import compare_header
from fabricgym_studio.errors import QUERY_ERROR_STATUS
from fabricgym_studio.findings import findings_shown
from fabricgym_studio.layout import TRAILING_TABS
from fabricgym_studio.plugin_coverage import PLUGINS_DOCS_URL, AffectedPlugin, affected_plugins
from fabricgym_studio.render import draws_chart, panel_html, show_sql_href
from fabricgym_studio.render_jobs import Job
from fabricgym_studio.run_routes import TS_METRICS_SQL, _safe_path, _slug
from fabricgym_studio.security import SANDBOX_HEADERS
from fabricgym_studio.tasks import TaskState, TaskView, format_query_time, task_json
from fabricgym_studio.theme import theme_of

logger = structlog.get_logger(__name__)

PAGE_SIZE = 25
# The tag core writes into every report page (fabricgym's reporting html module), for
# the plotly.js of the plotly both share. A frame on a Reports tab swaps it for Studio's
# own copy, so opening a report never waits on the CDN; the page itself, which Open
# Full Page serves and people save, keeps the CDN. A report made with another plotly.js
# has another tag and keeps its own.
_PLOTLY_CDN_TAG = (
    f'<script src="https://cdn.plot.ly/plotly-{get_plotlyjs_version()}.min.js"></script>'
).encode()
_PLOTLY_LOCAL_TAG = b'<script src="/static/plotly.min.js"></script>'
RESULT_PAGE = 100
_FILTER = (
    "({state:String} = '' OR state = {state:String}) "
    "AND ({workload:String} = '' OR workload = {workload:String}) "
    "AND ({fabric:String} = '' OR fabric = {fabric:String})"
)
RUNS_SQL = (
    "SELECT run_id, descriptive_name, workload, fabric, state, started, duration_s, reason "
    f"FROM run.runs WHERE {_FILTER} "
    "ORDER BY started DESC NULLS LAST, run_id DESC LIMIT {limit:UInt32} OFFSET {offset:UInt32}"
)
COUNT_SQL = f"SELECT count() AS n FROM run.runs WHERE {_FILTER}"
CHOICES_SQL = (
    "SELECT groupUniqArray(workload) AS workloads, groupUniqArray(fabric) AS fabrics FROM run.runs"
)

TIMESERIES_TAB = "Timeseries"
REPORTS_TAB = "Reports"

# One row per (run, bucket): every node/interface series of a run averaged
# into one line, which `compare_frame` rebases to seconds since the run's start.
COMPARE_TS_SQL = (
    "SELECT run_id, toStartOfInterval(fromUnixTimestamp64Milli(timestamp), "
    "INTERVAL {bucket:UInt32} SECOND) AS t, avg(value) AS value FROM run.timeseries "
    "WHERE has({run_ids:Array(String)}, run_id) AND metric = {metric:String} "
    "GROUP BY run_id, t ORDER BY t"
)

# Compare's Open in SQL starts from one of these, over the picked runs. Both
# always run: run.timeseries exists (empty) even when no run has the file.
COMPARE_SAMPLE_TS_SQL = """\
-- Each metric's samples and range, run by run
SELECT metric, run_id, count() AS samples,
       min(value) AS min, avg(value) AS avg, max(value) AS max
FROM run.timeseries
GROUP BY metric, run_id
ORDER BY metric, run_id"""
COMPARE_SAMPLE_RUNS_SQL = """\
-- The picked runs side by side
SELECT run_id, state, started, duration_s, workload, fabric, descriptive_name
FROM run.runs
ORDER BY started"""


COMPARE_TS_PANEL = "fabricgym.compare_timeseries"


def timeseries_panel(metric: str) -> Panel:
    """Compare's Timeseries chart as a panel, so it takes the compare path
    (one averaged line per run, elapsed seconds, "No data" naming). Not
    registered: a registered panel would also add a tab to the run page,
    which has its own Timeseries tab."""
    return Panel(
        id=COMPARE_TS_PANEL,
        title=metric,
        sql=COMPARE_TS_SQL,
        tab=TIMESERIES_TAB,
        chart=LineSpec(title=metric, x="t", y="value", color_by="run_id", source_key="panel"),
        requires=Requires(tables=("run.timeseries",)),
        time_column="t",
    )


def compare_tabs(
    panel_labels: list[str], probes: Sequence[RunProbe], *, reports: bool
) -> list[tuple[str, str]]:
    """(slug, label) in the run page's order without Overview and Files:
    panel tabs, Timeseries, Reports, then Logs and Traces."""
    head = [label for label in panel_labels if label not in TRAILING_TABS]
    tail = [label for label in panel_labels if label in TRAILING_TABS]
    middle = []
    if any("run.timeseries" in p.tables for p in probes):
        middle.append(TIMESERIES_TAB)
    if reports:
        middle.append(REPORTS_TAB)
    return [(_slug(label), label) for label in head + middle + tail]


def _render(request: Request, name: str, context: dict) -> HTMLResponse:
    response: HTMLResponse = request.app.state.templates.TemplateResponse(request, name, context)
    return response


_RENDER_STATES: dict[str, TaskState] = {
    "waiting": "queued",
    "running": "running",
    "failed": "failed",
    "done": "finished",
}


def _render_task(
    job: Job, digest: str, *, subject: str = "", final_url: str | None = None
) -> TaskView:
    """A render job as its task panel draws it: its steps are reports, its queue renders,
    and a failure's text is the panel's well. ``subject`` (the title's end) and
    ``final_url`` (the reports partial the panel is drawn in) matter only to the drawn
    panel: the progress route passes neither, as its document carries no title or URL."""
    return TaskView(
        id=f"render-{digest}",
        title=f"Rendering Reports · {subject}",
        icon="chart-column",
        state=_RENDER_STATES[job.state],
        started_at=job.started,
        duration=_failed_for(job),
        steps=job.progress,
        activity=None,
        queue_ahead=job.queue_ahead,
        reason=None,
        progress_url=f"/partials/render-progress/{digest}",
        final_url=final_url,
        detail=job.failure if job.state == "failed" else None,
        position=None,
        now=time.time(),
        queue_noun="render",
    )


def _failed_for(job: Job) -> float | None:
    """How long a failed render ran, for its panel's elapsed time and end; ``None`` for any
    other job, or a failed one that never started (its worker could not be launched)."""
    if job.state != "failed" or job.started is None or job.ended is None:
        return None
    return job.ended - job.started


def _sql_task() -> TaskView:
    """The task panel sql.html keeps hidden for a slow query (ui-refinement.md#other-waits):
    static/app.js shows it 2 s into a query and ticks its elapsed time from the request's
    start. A query has no server record, so the panel has nothing to poll."""
    return TaskView(
        id="sql-query",
        title="Running Query",
        icon="play",
        state="running",
        started_at=None,
        duration=None,
        steps=None,
        activity="Running the query",
        queue_ahead=None,
        reason=None,
        progress_url=None,
        final_url=None,
        detail=None,
        position=None,
        now=time.time(),
    )


def _runs_columns(
    request: Request, run_ids: list[str]
) -> tuple[list[str], dict[str, dict[str, object]]]:
    app = request.app
    panels = [p for p in app.state.panels.all() if p.kind == "runs_column"]
    if not panels or not run_ids:
        return [p.title for p in panels], {}
    probes = list(
        app.state.probes.get(app.state.service, app.state.service.entries(run_ids)).values()
    )
    values: dict[str, dict[str, object]] = {}
    for panel in panels:
        outcome = run_panel(panel, app.state.service, probes)
        if outcome.frame is not None and not outcome.frame.empty:
            for row in outcome.frame.to_dict("records"):
                values.setdefault(str(row["run_id"]), {})[panel.title] = row.get("value")
    return [p.title for p in panels], values


def _applicable_reports(request: Request, entries: Sequence[RunEntry]) -> dict[str, list[str]]:
    """Per run id, the titles of the registered reports that apply to that run
    alone (``applies()``: report-level requirements only), cached per run
    fingerprint and report set so the list's polling recomputes nothing."""
    from fabricgym.reporting import StoredRun

    reports = request.app.state.reports
    ids = tuple(reports.names())
    cache: dict = request.app.state.report_counts
    out: dict[str, list[str]] = {}
    for entry in entries:
        key = (entry.fingerprint, ids)
        if key not in cache:
            run = StoredRun.from_dir(entry.path, label=entry.run_id)
            titles = []
            for report_id in ids:
                report = reports.get(report_id)
                try:
                    if not applies(report, [run]):
                        titles.append(report.title)
                except Exception as exc:  # noqa: BLE001 - one report must not break the list
                    logger.warning(
                        "runs_list_applies_failed",
                        report=report_id,
                        run=entry.run_id,
                        error=str(exc),
                    )
            cache[key] = titles
        out[entry.run_id] = cache[key]
    return out


def _suggestions(
    request: Request, entry: RunEntry, outcomes: Sequence[Any]
) -> dict[str, list[str]]:
    """For each refused report that declares ``suggest``: the runs that would make
    it apply alongside ``entry``, known finished runs only, never ``entry`` itself.
    A ``suggest`` that raises is logged and offers nothing."""
    reports = request.app.state.reports
    known = reports.names()
    refused = [o.id for o in outcomes if o.status == "refused" and o.id in known]
    wanting = [r for r in (reports.get(i) for i in refused) if r.suggest is not None]
    if not wanting:
        return {}
    manifests = {
        e.run_id: e.manifest
        for e in request.app.state.service.entries()
        if e.state == "finished" and e.manifest is not None
    }
    if entry.run_id not in manifests:
        return {}
    out: dict[str, list[str]] = {}
    for report in wanting:
        assert report.suggest is not None
        try:
            ids = report.suggest(entry.run_id, manifests)
        except Exception as exc:  # noqa: BLE001 - a hint must never break the tab
            logger.warning(
                "report_suggest_failed", report=report.id, run=entry.run_id, error=str(exc)
            )
            continue
        keep = [i for i in dict.fromkeys(ids) if i in manifests and i != entry.run_id]
        if keep:
            out[report.id] = keep
    return out


def _no_criteria_ids(reports: ReportRegistry) -> set[str]:
    return {i for i in reports.names() if not reports.get(i).criteria}


def _ids(runs: str) -> list[str]:
    return [r for r in runs.split(",") if r]


def _scope_ids(request: Request, scope: str, runs: str) -> list[str] | None:
    if scope == "live":
        return [e.run_id for e in request.app.state.service.entries() if e.state == "live"]
    if scope == "picked":
        return _ids(runs)
    return None


def _json_error(detail: str, status: int) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


async def _query_body(request: Request) -> dict:
    # A browser can send text/plain cross-origin without a preflight; JSON it cannot.
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(415, "request body must be sent as Content-Type: application/json")
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "request body must be JSON") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "request body must be a JSON object")
    return body


def _finite(value: Any) -> Any:
    """``value`` with NaN and infinities as None, at any depth (JSON has neither)."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    return value


def _plain(value: Any, kind: pa.DataType) -> Any:
    """A nested Arrow value as JSON-ready Python: maps become objects."""
    if value is None:
        return None
    if pa.types.is_map(kind):
        return {str(k): _plain(v, kind.item_type) for k, v in value}
    if pa.types.is_list(kind) or pa.types.is_large_list(kind) or pa.types.is_fixed_size_list(kind):
        return [_plain(v, kind.value_type) for v in value]
    if pa.types.is_struct(kind):
        return {f.name: _plain(value.get(f.name), f.type) for f in kind}
    return _finite(value)


def _is_nested(kind: pa.DataType) -> bool:
    return bool(
        pa.types.is_map(kind)
        or pa.types.is_list(kind)
        or pa.types.is_large_list(kind)
        or pa.types.is_fixed_size_list(kind)
        or pa.types.is_struct(kind)
    )


def csv_ready(table: pa.Table) -> pa.Table:
    """``table`` with every Map, Array and Tuple column as JSON text, which CSV can hold."""
    for index, field in enumerate(table.schema):
        if _is_nested(field.type):
            text = [
                None if v is None else json.dumps(_plain(v, field.type), default=str)
                for v in table.column(index).to_pylist()
            ]
            table = table.set_column(index, field.name, pa.array(text, pa.string()))
    return table


def _affected(request: Request, manifest) -> tuple[AffectedPlugin, ...]:
    state = request.app.state
    return affected_plugins(manifest, state.installed_plugins, state.namespaces)


def register(app: FastAPI) -> None:
    @app.get("/", response_class=HTMLResponse)
    def runs_page(request: Request) -> HTMLResponse:
        choices = request.app.state.service.query(CHOICES_SQL).table.to_pylist()[0]
        return _render(
            request,
            "runs.html",
            {
                "active": "runs",
                "workloads": sorted(w for w in choices["workloads"] if w),
                "fabrics": sorted(f for f in choices["fabrics"] if f),
                "results_root": request.app.state.results_root,
            },
        )

    @app.get("/partials/runs", response_class=HTMLResponse)
    def runs_partial(
        request: Request, page: int = 0, state: str = "", workload: str = "", fabric: str = ""
    ) -> HTMLResponse:
        service = request.app.state.service
        filters = {"state": state, "workload": workload, "fabric": fabric}
        total = service.query(COUNT_SQL, filters).table.to_pylist()[0]["n"]
        pages = max(1, -(-total // PAGE_SIZE))
        page = min(max(page, 0), pages - 1)
        rows = service.query(
            RUNS_SQL, {**filters, "limit": PAGE_SIZE, "offset": page * PAGE_SIZE}
        ).table.to_pylist()
        titles, extra = _runs_columns(request, [r["run_id"] for r in rows])
        page_entries = service.entries([r["run_id"] for r in rows])
        report_titles = _applicable_reports(request, page_entries)
        experiment_chips = experiment_routes.chips_for(request, [r["run_id"] for r in rows])
        affected_by_run = {
            e.run_id: found for e in page_entries if (found := _affected(request, e.manifest))
        }
        any_live = any(e.state == "live" for e in service.entries())

        def page_url(n: int) -> str:
            return "/partials/runs?" + urlencode({"page": n, **filters})

        return _render(
            request,
            "_runs_table.html",
            {
                "self_url": page_url(page),
                "prev_url": page_url(page - 1),
                "next_url": page_url(page + 1),
                "filtered": any(filters.values()),
                "rows": rows,
                "extra_titles": titles,
                "extra": extra,
                "report_titles": report_titles,
                "experiment_chips": experiment_chips,
                "affected_by_run": affected_by_run,
                "page": page,
                "pages": pages,
                "total": total,
                "filters": filters,
                "poll": "every 10s" if any_live else "every 60s",
            },
        )

    @app.get("/compare")
    def compare_redirect(run: list[str] = Query(default=[])) -> RedirectResponse:
        return RedirectResponse(
            "/compare/auto?runs=" + ",".join(quote(r, safe="") for r in dict.fromkeys(run)),
            status_code=303,
        )

    @app.get("/compare/{tab}", response_class=HTMLResponse)
    def compare(
        request: Request, tab: str, runs: str = "", metric: str = "", report: str = ""
    ) -> Response:
        # Request order is kept everywhere (the catalog scans newest first).
        ids = runs.split(",")
        if len(set(ids)) != len(ids) or "" in ids:
            raise HTTPException(400, "runs must be distinct, non-empty, comma-separated ids")
        if len(ids) < 2:
            raise HTTPException(400, "pick two or more runs to compare")
        service = request.app.state.service
        by_id = {e.run_id: e for e in service.entries(ids)}
        unknown = [i for i in ids if i not in by_id]
        if unknown:
            raise HTTPException(400, f"unknown runs: {', '.join(unknown)}")
        entries = [by_id[i] for i in ids]
        probes = list(request.app.state.probes.get(service, entries).values())
        labels = tabs_for(request.app.state.panels.all(), probes)
        tabs = compare_tabs(labels, probes, reports=True)
        runs_qs = ",".join(quote(i, safe="") for i in ids)
        if tab == "auto":
            # Reports opens only when it is the only tab (it sorts before Logs/Traces).
            landing = next((slug for slug, label in tabs if label != REPORTS_TAB), tabs[0][0])
            return RedirectResponse(f"/compare/{landing}?runs={runs_qs}", status_code=303)
        label = dict(tabs).get(tab)
        if label is None:
            raise HTTPException(404, f"no {tab!r} tab for these runs")
        header = compare_header(entries, experiment_routes.experiments(request))
        context = {
            "active": "runs",
            "tabs": tabs,
            "tab": tab,
            "header": header,
            "experiment_href": (
                experiment_routes.href(header.experiment) if header.experiment else ""
            ),
            "run_ids": ids,
            "affected_by_label": [
                (chip.label, found)
                for chip, entry in zip(header.chips, entries, strict=True)
                if (found := _affected(request, entry.manifest))
            ],
            "plugins_docs_url": PLUGINS_DOCS_URL,
            "runs_qs": runs_qs,
            "report_qs": "&report=" + quote(report, safe="") if report else "",
            "panels": [],
            "poll": any(e.state == "live" for e in entries),
            "sql_href": f"/sql?runs={runs_qs}&sql="
            + quote(
                COMPARE_SAMPLE_TS_SQL
                if any("run.timeseries" in p.tables for p in probes)
                else COMPARE_SAMPLE_RUNS_SQL,
                safe="",
            ),
        }
        if label == TIMESERIES_TAB:
            context["metrics"] = []
            context["metric"] = metric
            context["ts_error"] = None
            # The chart is not a registered panel: the SQL page binds it by its metric.
            context["ts_sql_href"] = show_sql_href(COMPARE_TS_PANEL, ids, metric=metric)
            try:
                listed = service.query(TS_METRICS_SQL, {"run_ids": ids}, run_ids=ids)
                context["metrics"] = listed.table.column("metric").to_pylist()
            except QueryError as exc:
                context["ts_error"] = str(exc)
        elif label == REPORTS_TAB:
            pass  # the tab's container loads /partials/compare-reports
        else:
            panels = [
                p
                for p in request.app.state.panels.all()
                if p.kind == "chart" and p.tab == label and any(eligible(p, pr) for pr in probes)
            ]
            context["panels"] = panels
            # Each card's Show SQL names the runs it draws, in the page's order.
            by_run = {pr.run_id: pr for pr in probes}
            context["sql_hrefs"] = {
                p.id: show_sql_href(
                    p.id, [i for i in ids if i in by_run and eligible(p, by_run[i])]
                )
                for p in panels
            }
            context["charts"] = {p.id for p in panels if draws_chart(p)}
        return _render(request, "compare.html", context)

    @app.get("/partials/compare-timeseries", response_class=HTMLResponse)
    def compare_timeseries(request: Request, runs: str, metric: str) -> HTMLResponse:
        service = request.app.state.service
        ids = list(dict.fromkeys(r for r in runs.split(",") if r))
        probed = request.app.state.probes.get(service, service.entries(ids))
        probes = [probed[i] for i in ids if i in probed]  # request order
        outcome = run_panel(timeseries_panel(metric), service, probes, params={"metric": metric})
        context = panel_html(outcome, "compare", probes, theme_of(request))
        # Eligibility is per table, not per metric: a run with timeseries data
        # but none for this metric is still "no data", so name it too.
        drawn = set() if outcome.frame is None else set(outcome.frame.get("run_id", ()))
        if outcome.error is None:
            context["missing"] = [p.run_id for p in probes if p.run_id not in drawn]
        return _render(request, "_panel_card.html", context)

    def _render_job(request: Request, entries: Sequence[RunEntry], *, retry: bool):
        """Start or join the render job for ``entries`` in order; callers decide
        how many runs a set may hold."""
        state = request.app.state
        key = make_key(
            entries,
            state.reports.names(),
            state.installed_plugins,
            show_findings=findings_shown(request),
        )
        jobs = request.app.state.render_jobs
        job = jobs.get(key.digest())
        # A GET shows a failed job as failed; only Retry (POST) starts it again.
        # A done, cached job whose files were damaged on disk is rendered again;
        # a done-uncached job is not (the poller would re-render it forever).
        damaged = (
            job is not None
            and job.state == "done"
            and job.cached
            and load(cache_root(request.app.state.results_root), key) is None
        )
        if retry or job is None or damaged:
            job = jobs.submit(
                key,
                [e.path for e in entries],
                cacheable=all(e.state == "finished" for e in entries),
            )
        return key, job

    def _reports_partial(
        request: Request,
        entries: Sequence[RunEntry],
        *,
        retry: bool,
        url: str,
        target: str,
        subject: str,
        refers_to: str,
        suggest_for: RunEntry | None = None,
        first: str = "",
    ) -> HTMLResponse:
        key, job = _render_job(request, entries, retry=retry)
        # The render runs in another thread; read one consistent copy of it.
        job = request.app.state.render_jobs.snapshot(job)
        if job.state == "done" and job.cached and job.result_dir is not None:
            # A render whose reports were all refused serves no file, yet being
            # shown counts as being opened (clean --unused-for reads this).
            touch_opened(job.result_dir, time.time())
        outcomes = list(job.outcomes or ())
        context = {
            "job": job,
            "show_findings": key.show_findings,
            # report= on compare: that report listed first and opened on arrival
            "first": first,
            "ordered": sorted(outcomes, key=lambda o: o.id != first) if first else outcomes,
            "digest": key.digest(),
            "url": url,
            "target": target,
            "subject": subject,
            "refers_to": refers_to,
            "task": (
                None
                if job.state == "done"
                else _render_task(job, key.digest(), subject=subject, final_url=url)
            ),
            "suggestions": (
                _suggestions(request, suggest_for, job.outcomes)
                if suggest_for is not None and job.state == "done"
                else {}
            ),
            "this_run": suggest_for.run_id if suggest_for is not None else None,
            # renders cached before the no_criteria verdict recorded "unevaluable"
            # for a report without criteria; no chip for those either
            "no_criteria_ids": _no_criteria_ids(request.app.state.reports),
        }
        return _render(request, "_render_reports.html", context)

    @app.get("/partials/render-progress/{digest}")
    def render_progress(request: Request, digest: str) -> dict:
        """The progress document of a render's task panel (tasks.py ``task_json``). It
        reads the job only: a render starts from its reports partial, never from here."""
        if not re.fullmatch(r"[0-9a-f]{16}", digest):
            raise HTTPException(404, "no such render")
        jobs = request.app.state.render_jobs
        job = jobs.get(digest)
        if job is None:
            raise HTTPException(404, "no such render")
        return task_json(_render_task(jobs.snapshot(job), digest), request)

    def _compare_partial(
        request: Request, runs: str, *, retry: bool, report: str = ""
    ) -> HTMLResponse:
        ids = runs.split(",")
        by_id = {e.run_id: e for e in request.app.state.service.entries(ids)}
        if len(set(ids)) != len(ids) or len(ids) < 2 or any(i not in by_id for i in ids):
            raise HTTPException(400, "runs must be two or more distinct, known run ids")
        runs_qs = ",".join(quote(i, safe="") for i in ids)
        return _reports_partial(
            request,
            [by_id[i] for i in ids],
            retry=retry,
            url=f"/partials/compare-reports?runs={runs_qs}"
            + (f"&report={quote(report, safe='')}" if report else ""),
            target="compare-reports",
            subject=f"{len(ids)} runs",
            refers_to="these runs",
            first=report,
        )

    @app.get("/partials/compare-reports", response_class=HTMLResponse)
    def compare_reports(request: Request, runs: str, report: str = "") -> HTMLResponse:
        return _compare_partial(request, runs, retry=False, report=report)

    @app.post("/partials/compare-reports", response_class=HTMLResponse)
    def compare_reports_retry(request: Request, runs: str, report: str = "") -> HTMLResponse:
        return _compare_partial(request, runs, retry=True, report=report)

    def _run_partial(request: Request, run: str, *, retry: bool) -> HTMLResponse:
        entry = run_routes._entry(request, run)
        return _reports_partial(
            request,
            [entry],
            retry=retry,
            url=f"/partials/run-reports?run={quote(entry.run_id, safe='')}",
            target="run-reports",
            subject="this run",
            refers_to="this run",
            suggest_for=entry,
        )

    @app.get("/partials/run-reports", response_class=HTMLResponse)
    def run_reports(request: Request, run: str) -> HTMLResponse:
        return _run_partial(request, run, retry=False)

    @app.post("/partials/run-reports", response_class=HTMLResponse)
    def run_reports_retry(request: Request, run: str) -> HTMLResponse:
        return _run_partial(request, run, retry=True)

    @app.get("/compare/report/{digest}/{path:path}")
    def compare_report(request: Request, digest: str, path: str, embed: bool = False) -> Response:
        # The digest is checked before it reaches the filesystem.
        if not re.fullmatch(r"[0-9a-f]{16}", digest):
            raise HTTPException(404, "no such compare render")
        directory = request.app.state.render_jobs.result_dir(digest)
        if directory is None:
            candidate = cache_root(request.app.state.results_root) / digest
            directory = candidate if (candidate / INDEX_FILE).is_file() else None
        if directory is None:
            raise HTTPException(404, "no such compare render")
        target = _safe_path(directory, path)
        if directory.parent.name != STAGING_DIRNAME:
            touch_opened(directory, time.time())
        if embed and target.suffix == ".html":
            page = target.read_bytes().replace(_PLOTLY_CDN_TAG, _PLOTLY_LOCAL_TAG)
            return Response(page, media_type="text/html; charset=utf-8", headers=SANDBOX_HEADERS)
        return FileResponse(target, headers=SANDBOX_HEADERS)

    @app.get("/sql", response_class=HTMLResponse)
    def sql_page(
        request: Request, runs: str = "", panel: str = "", sql: str = "", metric: str = ""
    ) -> HTMLResponse:
        ids = _ids(runs) or None
        service = request.app.state.service
        if panel:
            # Compare's Timeseries chart is no registered panel: it is bound by its metric.
            params = {"metric": metric} if panel == COMPARE_TS_PANEL else None
            try:
                p = (
                    timeseries_panel(metric)
                    if panel == COMPARE_TS_PANEL
                    else request.app.state.panels.get(panel)
                )
            except KeyError:
                raise HTTPException(404, f"no panel {panel!r}") from None
            entries = service.entries(ids)
            probes = list(request.app.state.probes.get(service, entries).values())
            outcome = run_panel(p, service, probes, params=params)
            sql = bind_for_display(p.sql, outcome.params)
        tables = service.describe(ids)
        grouped = {s: [t for t in tables if t.schema == s] for s in SCHEMAS}
        all_runs = [e.run_id for e in service.entries()]
        return _render(
            request,
            "sql.html",
            {
                "active": "sql",
                "grouped": grouped,
                "sql": sql,
                "runs": runs,
                "all_runs": all_runs,
                "scope": "picked" if ids else "all",
                "sql_task": _sql_task(),
            },
        )

    @app.get("/partials/metrics/{table}", response_class=HTMLResponse)
    def metric_names(request: Request, table: str, runs: str = "") -> HTMLResponse:
        if table not in OTEL_DATA_TABLES or not table.startswith("otel_metrics_"):
            raise HTTPException(404)
        names = (
            request.app.state.service.query(
                f"SELECT DISTINCT MetricName AS name FROM otel.{table} ORDER BY name",
                run_ids=_ids(runs) or None,
            )
            .table.column("name")
            .to_pylist()
        )
        return _render(request, "_metric_names.html", {"table": table, "names": names})

    @app.post("/partials/sql-result", response_class=HTMLResponse)
    def sql_result(
        request: Request,
        sql: str = Form(...),
        scope: str = Form("all"),
        runs: str = Form(""),
        page: int = Form(0),
    ) -> HTMLResponse:
        # The footer's time is the whole call: a table built on first use is built inside
        # it, and the result's own elapsed_s leaves that build out.
        started = time.perf_counter()
        try:
            result = request.app.state.service.query(sql, run_ids=_scope_ids(request, scope, runs))
        except QueryError as exc:
            return _render(request, "_sql_result.html", {"error": str(exc)})
        elapsed = time.perf_counter() - started
        table = result.table
        pages = max(1, -(-table.num_rows // RESULT_PAGE))
        page = min(max(page, 0), pages - 1)
        rows = table.slice(page * RESULT_PAGE, RESULT_PAGE).to_pylist()
        return _render(
            request,
            "_sql_result.html",
            {
                "error": None,
                "columns": table.schema.names,
                "rows": [[("" if v is None else str(v)) for v in r.values()] for r in rows],
                "count": table.num_rows,
                "took": format_query_time(elapsed),
                "truncated": result.truncated,
                "page": page,
                "pages": pages,
                # The query shown, echoed for the pager (RD6).
                "sql": sql,
                "scope": scope,
                "runs": runs,
            },
        )

    @app.post("/api/query")
    async def api_query(request: Request) -> JSONResponse:
        # Every failure here is JSON {"detail": ...}: a bad body is a 400, never an HTML page.
        try:
            body = await _query_body(request)
            sql, params, runs = body.get("sql"), body.get("params") or {}, body.get("runs")
            if not isinstance(sql, str) or not sql.strip():
                raise HTTPException(400, "'sql' must be a non-empty string")
            if not isinstance(params, dict):
                raise HTTPException(400, "'params' must be an object")
            if runs is not None and not (
                isinstance(runs, list) and all(isinstance(r, str) for r in runs)
            ):
                raise HTTPException(400, "'runs' must be a list of run ids")
            result = request.app.state.service.query(sql, params, run_ids=runs)
        except HTTPException as exc:
            return _json_error(str(exc.detail), exc.status_code)
        except QueryError as exc:
            return _json_error(str(exc), QUERY_ERROR_STATUS[exc.kind])
        rows = [_finite(list(r.values())) for r in result.table.to_pylist()]
        return JSONResponse(
            jsonable_encoder(
                {
                    "columns": result.table.schema.names,
                    "rows": rows,
                    "truncated": result.truncated,
                    "elapsed_s": result.elapsed_s,
                }
            )
        )

    @app.get("/api/query.csv")
    def api_query_csv(
        request: Request, sql: str = "", scope: str = "all", runs: str = ""
    ) -> Response:
        if not sql.strip():
            return _json_error("'sql' must be a non-empty string", 400)
        try:
            result = request.app.state.service.query(sql, run_ids=_scope_ids(request, scope, runs))
        except QueryError as exc:
            return _json_error(str(exc), QUERY_ERROR_STATUS[exc.kind])
        sink = pa.BufferOutputStream()
        try:
            pacsv.write_csv(csv_ready(result.table), sink)
        except pa.ArrowException as exc:
            return _json_error(f"the result cannot be written as CSV: {exc}", 400)
        return Response(
            sink.getvalue().to_pybytes(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="query.csv"'},
        )

    run_routes.register(app)
