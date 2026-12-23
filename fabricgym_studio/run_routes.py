"""The run page and its tabs.

Overview, the eligible panel tabs, Timeseries, Logs/Traces, Reports and Files,
plus the panel partial the tabs lazy-load, the file viewer
(``/run/{id}/view/{path}``) and two read-only file routes: one rooted at the
run directory, one at the run's ``results/reports/<run_id>`` directory, which
``fabricgym run --report`` writes outside the run."""

from __future__ import annotations

import json
import re
import stat
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fabricgym.reporting import (
    LineSpec,
    RunProbe,
    bucket_seconds,
    eligible,
    render_chart,
    rendered_reports,
    run_panel,
    run_reports_dir,
    tabs_for,
)
from fabricgym.runs import QueryError, RunEntry, run_name
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from fabricgym_studio import experiment_routes
from fabricgym_studio.file_view import (
    KIND_LABELS,
    FileLinks,
    TooLarge,
    build_tree,
    kind_of,
    safe_path,
    view_file,
)
from fabricgym_studio.layout import TRAILING_TABS
from fabricgym_studio.plugin_coverage import PLUGINS_DOCS_URL, affected_plugins
from fabricgym_studio.render import draws_chart, figure_html, panel_html, show_sql_href
from fabricgym_studio.security import SANDBOX_HEADERS
from fabricgym_studio.theme import theme_of

HTMX_STOP_POLLING = 286
SEVERITY_PARAM = "{severity:String}"
SEVERITIES = (
    "SELECT DISTINCT SeverityText AS severity FROM otel.otel_logs "
    "WHERE has({run_ids:Array(String)}, run_id) AND SeverityText != '' ORDER BY severity"
)
RUN_ROW_SQL = "SELECT started, duration_s FROM run.runs WHERE has({run_ids:Array(String)}, run_id)"
TS_METRICS_SQL = (
    "SELECT DISTINCT metric FROM run.timeseries "
    "WHERE has({run_ids:Array(String)}, run_id) ORDER BY metric"
)
TS_SERIES_SQL = (
    "SELECT toStartOfInterval(fromUnixTimestamp64Milli(timestamp), "
    "INTERVAL {bucket:UInt32} SECOND) AS t, "
    "concat(node, ' ', interface) AS series, avg(value) AS value FROM run.timeseries "
    "WHERE has({run_ids:Array(String)}, run_id) AND metric = {metric:String} "
    "GROUP BY t, series ORDER BY t"
)


def _render(request: Request, name: str, context: dict, status_code: int = 200) -> HTMLResponse:
    response: HTMLResponse = request.app.state.templates.TemplateResponse(
        request, name, context, status_code=status_code
    )
    return response


def _slug(label: str) -> str:
    return re.sub(r"\W+", "-", label.lower()).strip("-")


def _entry(request: Request, run_id: str) -> RunEntry:
    entries = request.app.state.service.entries([run_id])
    if not entries:
        raise HTTPException(404, f"no run {run_id!r}")
    entry: RunEntry = entries[0]
    return entry


def _probe(request: Request, entry: RunEntry) -> RunProbe:
    probe: RunProbe = request.app.state.probes.get(request.app.state.service, [entry])[entry.run_id]
    return probe


def _shown_verdict(sidecar: Mapping[str, Any]) -> str | None:
    """The verdict to show as a chip; none for a report without criteria (a
    schema-1 sidecar recorded "unevaluable" for those)."""
    verdict = sidecar.get("verdict")
    if verdict == "no_criteria" or (verdict == "unevaluable" and not sidecar.get("criteria")):
        return None
    return verdict


def _reports(request: Request, entry: RunEntry) -> list[dict[str, Any]]:
    """Each rendered report the run has, linked through the route that serves its
    directory: the run's own ``reports/`` through the Files route, the results
    root's report directory for the run (where ``fabricgym run --report`` writes)
    through ``run_report``."""
    run_id = quote(entry.run_id, safe="")
    out = []
    for report in rendered_reports(entry.path, request.app.state.results_root, entry.run_id):
        rel = report.html.relative_to(report.root).as_posix()
        if report.location == "run":
            href = f"/run/{run_id}/file/" + quote(report.html.relative_to(entry.path).as_posix())
        else:
            href = f"/run/{run_id}/report/" + quote(rel)
        out.append(
            {
                "href": href,
                "title": report.sidecar.get("title") or rel,
                "verdict": _shown_verdict(report.sidecar),
            }
        )
    return out


def _tabs(request: Request, entry: RunEntry, probe: RunProbe) -> list[tuple[str, str]]:
    """Overview, panel tabs, Timeseries, Logs/Traces, Reports, Files (spec §6 Eligibility)."""
    panel_tabs = tabs_for(request.app.state.panels.all(), [probe])
    leading = [t for t in panel_tabs if t not in TRAILING_TABS]
    trailing = [t for t in panel_tabs if t in TRAILING_TABS]
    tabs = [("overview", "Overview")] + [(_slug(t), t) for t in leading]
    if "run.timeseries" in probe.tables:
        tabs.append(("timeseries", "Timeseries"))
    tabs += [(_slug(t), t) for t in trailing]
    tabs.append(("reports", "Reports"))  # rendered on demand, so always present
    tabs.append(("files", "Files"))
    return tabs


def _kv(value: object) -> str:
    """A key/value cell: scalars as text, containers as compact JSON (escaped by Jinja)."""
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, default=str, sort_keys=True)
    return str(value)


def _overview(manifest: dict | None) -> list[dict[str, Any]] | None:
    """Timing, validation and telemetry-export sections; None when there is no manifest."""
    if manifest is None:
        return None
    timing = manifest.get("timing")
    validation = manifest.get("validation")
    export: dict[str, object] = {}
    if "telemetry_export_status" in manifest:
        export["Prometheus export"] = manifest["telemetry_export_status"]
    otel = manifest.get("telemetry_otel")
    if isinstance(otel, dict):
        export.update({f"OTLP {k}": v for k, v in otel.items()})
    elif otel is not None:
        export["OTLP"] = otel
    sections = []
    for title, values in (
        ("Timing", timing if isinstance(timing, dict) else {}),
        ("Validation", validation if isinstance(validation, dict) else {}),
        ("Telemetry export", export),
    ):
        sections.append({"title": title, "rows": [(str(k), _kv(v)) for k, v in values.items()]})
    return sections


def _header(request: Request, entry: RunEntry) -> dict[str, Any]:
    """The run's name and its duration (finished) or time elapsed (live)."""
    manifest = entry.manifest or {}
    name = run_name(manifest)
    timing = manifest.get("timing") or {}
    duration = timing.get("duration_seconds") if isinstance(timing, dict) else None
    rows = request.app.state.service.query(
        RUN_ROW_SQL, {"run_ids": [entry.run_id]}, run_ids=[entry.run_id]
    ).table.to_pylist()
    row = rows[0] if rows else {}
    if entry.state == "live":
        # The first OTel datapoint is a true UTC instant. run.runs.started for a
        # live run comes from the run id, host-local wall time read as UTC, so
        # it is used only until telemetry lands.
        probe = _probe(request, entry)
        started: datetime | None = (
            datetime.fromtimestamp(probe.start_ms / 1000, tz=timezone.utc)
            if probe.start_ms is not None
            else row.get("started")
        )
        elapsed = None if started is None else max(0.0, time.time() - started.timestamp())
        return {"name": name, "duration_label": "Elapsed", "duration": elapsed}
    if not isinstance(duration, (int, float)):
        duration = row.get("duration_s")
    return {"name": name, "duration_label": "Duration", "duration": duration}


def _severities(request: Request, entry: RunEntry) -> list[str]:
    result = request.app.state.service.query(
        SEVERITIES, {"run_ids": [entry.run_id]}, run_ids=[entry.run_id]
    )
    return [str(s) for s in result.table.column("severity").to_pylist()]


def _timeseries(request: Request, entry: RunEntry, probe: RunProbe, metric: str) -> dict:
    """The Timeseries tab's context. A file chDB cannot read is an error card
    in a tab that still renders, like a failing panel."""
    service = request.app.state.service
    ids = [entry.run_id]
    context: dict[str, Any] = {
        "metrics": [],
        "metric": metric,
        "figure": None,
        "ts_error": None,
        "truncated": False,
    }
    try:
        listed = service.query(TS_METRICS_SQL, {"run_ids": ids}, run_ids=ids)
        context["metrics"] = listed.table.column("metric").to_pylist()
        context["truncated"] = listed.truncated
        if metric:
            series = service.query(
                TS_SERIES_SQL,
                {
                    "run_ids": ids,
                    "metric": metric,
                    "bucket": bucket_seconds(probe.start_ms, probe.end_ms),
                },
                run_ids=ids,
            )
            context["truncated"] = context["truncated"] or series.truncated
            frame = series.table.to_pandas()
            if not frame.empty:
                spec = LineSpec(
                    title=metric, x="t", y="value", color_by="series", source_key="panel"
                )
                context["figure"] = figure_html(render_chart(spec, frame), theme_of(request))
    except QueryError as exc:
        context["ts_error"] = str(exc)
    return context


def _safe_path(root: Path, path: str) -> Path:
    """``root / path``, or 404 when it resolves (symlinks included) outside ``root``."""
    if (target := safe_path(root, path)) is None:
        raise HTTPException(404, f"no file {path!r}")
    return target


def _run_links(entry: RunEntry) -> FileLinks:
    """The viewer, raw and download URLs for files under the run directory."""
    run_id = quote(entry.run_id, safe="")
    return FileLinks(
        view=lambda rel: f"/run/{run_id}/view/{quote(rel)}",
        raw=lambda rel: f"/run/{run_id}/file/{quote(rel)}",
        download=lambda rel: f"/run/{run_id}/file/{quote(rel)}?download=1",
        root_label=entry.run_id,
        root_href=f"/run/{run_id}/files",
    )


def _files(entry: RunEntry) -> list[dict[str, Any]]:
    """Every file in the run directory. A live run compacts its OTel parts as
    this walks, so an entry that vanishes between listing and stat is skipped."""
    root = entry.path.resolve()
    out = []
    for p in sorted(entry.path.rglob("*")):
        try:
            info = p.stat()
            inside = p.resolve().is_relative_to(root)
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode) or not inside:
            continue
        out.append(
            {
                "path": p.relative_to(entry.path).as_posix(),
                "size": info.st_size,
                "kind_label": KIND_LABELS[kind_of(p)],
            }
        )
    return out


def _run_context(request: Request, entry: RunEntry, tab: str) -> dict[str, Any]:
    """What every run-page template needs: header, tab bar, polling, experiments."""
    probe = _probe(request, entry)
    return {
        "active": "runs",
        "entry": entry,
        "header": _header(request, entry),
        "tabs": _tabs(request, entry, probe),
        "tab": tab,
        "poll": entry.state == "live",
        "probe_error": probe.error,
        "experiments": experiment_routes.chips_for(request, [entry.run_id]).get(entry.run_id, []),
        "affected_plugins": affected_plugins(
            entry.manifest, request.app.state.installed_plugins, request.app.state.namespaces
        ),
        "plugins_docs_url": PLUGINS_DOCS_URL,
    }


def register(app: FastAPI) -> None:
    @app.get("/run/{run_id}")
    def run_root(run_id: str) -> RedirectResponse:
        return RedirectResponse(f"/run/{quote(run_id, safe='')}/overview", status_code=303)

    @app.get("/run/{run_id}/{tab}", response_class=HTMLResponse)
    def run_tab(request: Request, run_id: str, tab: str, metric: str = "") -> HTMLResponse:
        entry = _entry(request, run_id)
        probe = _probe(request, entry)
        labels = dict(_tabs(request, entry, probe))
        if tab not in labels:
            raise HTTPException(404, f"run {run_id!r} has no {tab!r} tab")
        context = _run_context(request, entry, tab)
        if tab == "overview":
            context["manifest"] = entry.manifest
            context["sections"] = _overview(entry.manifest)
            context["probe"] = probe
            manifest_rel = (
                None
                if entry.manifest_path is None
                else entry.manifest_path.relative_to(entry.path).as_posix()
            )
            context["manifest_href"] = (
                None if manifest_rel is None else _run_links(entry).view(manifest_rel)
            )
            try:
                context["manifest_tree"] = (
                    None
                    if entry.manifest is None or manifest_rel is None
                    else build_tree(
                        entry.manifest,
                        root=entry.path,
                        current=manifest_rel,
                        links=_run_links(entry),
                    )
                )
            except TooLarge:
                context["manifest_tree"] = None
        elif tab == "timeseries":
            context.update(_timeseries(request, entry, probe, metric))
        elif tab == "reports":
            context["reports"] = _reports(request, entry)
        elif tab == "files":
            context["files"] = _files(entry)
        else:
            panels = [
                p
                for p in request.app.state.panels.all()
                if p.kind == "chart" and p.tab == labels[tab] and eligible(p, probe)
            ]
            context["panels"] = panels
            context["sql_hrefs"] = {p.id: show_sql_href(p.id, [entry.run_id]) for p in panels}
            context["charts"] = {p.id for p in panels if draws_chart(p)}
            context["slug"] = _slug
            if any(SEVERITY_PARAM in p.sql for p in panels):
                context["severities"] = _severities(request, entry)
        return _render(request, "run.html", context)

    @app.get("/partials/panel/{panel_id}", response_class=HTMLResponse)
    def panel_partial(
        request: Request, panel_id: str, runs: str, mode: str = "run", severity: str = ""
    ) -> HTMLResponse:
        try:
            panel = request.app.state.panels.get(panel_id)
        except KeyError:
            raise HTTPException(404, f"no panel {panel_id!r}") from None
        service = request.app.state.service
        ids = list(dict.fromkeys(r for r in runs.split(",") if r))
        entries = service.entries(ids)
        probed = request.app.state.probes.get(service, entries)
        # Request order, not catalog scan order: it drives trace, colour and "No data" order.
        probes = [probed[i] for i in ids if i in probed]
        params = {"severity": severity} if SEVERITY_PARAM in panel.sql else None
        outcome = run_panel(panel, service, probes, params=params)
        # Finished runs never poll (spec §5): 286 tells htmx to stop the
        # element's "every 5s" once no run in the card is live any more.
        stop = "hx-request" in request.headers and not any(e.state == "live" for e in entries)
        return _render(
            request,
            "_panel_card.html",
            panel_html(outcome, mode, probes, theme_of(request)),
            status_code=HTMX_STOP_POLLING if stop else 200,
        )

    @app.get("/run/{run_id}/file/{path:path}")
    def run_file(request: Request, run_id: str, path: str, download: bool = False) -> FileResponse:
        target = _safe_path(_entry(request, run_id).path, path)
        if download:
            return FileResponse(
                target,
                headers=SANDBOX_HEADERS,
                filename=target.name,
                content_disposition_type="attachment",
            )
        return FileResponse(target, headers=SANDBOX_HEADERS)

    @app.get("/run/{run_id}/view/{path:path}", response_class=HTMLResponse)
    def run_view(request: Request, run_id: str, path: str, view: str = "tree") -> HTMLResponse:
        entry = _entry(request, run_id)
        try:
            fv = view_file(entry.path, path, _run_links(entry), view)
        except FileNotFoundError:
            raise HTTPException(404, f"no file {path!r}") from None
        context = _run_context(request, entry, "files")
        context["poll"] = False
        context["fv"] = fv
        return _render(request, "run.html", context)

    @app.get("/run/{run_id}/report/{path:path}")
    def run_report(request: Request, run_id: str, path: str) -> FileResponse:
        entry = _entry(request, run_id)
        root = run_reports_dir(request.app.state.results_root, entry.run_id)
        return FileResponse(_safe_path(root, path), headers=SANDBOX_HEADERS)
