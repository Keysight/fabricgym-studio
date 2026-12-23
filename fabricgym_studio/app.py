"""The dashboard's FastAPI app. Routes
are thin: data comes from the QueryService and panels, HTML from templates."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

import plotly
from fabricgym.methodologies import MethodologyRegistry, discover_methodologies
from fabricgym.reporting import (
    PanelRegistry,
    ProbeCache,
    ReportRegistry,
    discover_panels,
    discover_reports,
)
from fabricgym.runs import (
    QueryError,
    QueryService,
    installed_namespaces,
    installed_plugin_packages,
    open_query_service,
)
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from fabricgym_studio import (
    design_routes,
    experiment_routes,
    lab_file_routes,
    lab_page_routes,
    lab_routes,
    routes,
    security,
)
from fabricgym_studio.errors import (
    http_error_handler,
    query_error_handler,
    validation_error_handler,
)
from fabricgym_studio.feedback import TOAST_TONES
from fabricgym_studio.file_view import human_size
from fabricgym_studio.lab.actions import permission_for
from fabricgym_studio.lab.commands import DEFAULT_PREFIX
from fabricgym_studio.lab.effects import EFFECTS, WRITES_NOTHING
from fabricgym_studio.tasks import (
    NAMESPACE_CHANGED_NOTE,
    NAMESPACE_CHANGED_REASON,
    TRIMMED_LINE,
    format_duration,
    task_display,
)
from fabricgym_studio.theme import theme_context
from fabricgym_studio.ui import badge_for, home_short, kind_title, tone_icon, ui_id

HERE = Path(__file__).parent
PLOTLY_JS = Path(plotly.__file__).parent / "package_data" / "plotly.min.js"


def create_app(
    results_root: Path,
    *,
    service: QueryService | None = None,
    panel_registry: PanelRegistry | None = None,
    methodology_registry: MethodologyRegistry | None = None,
    report_registry: ReportRegistry | None = None,
    host: str = "127.0.0.1",
    extra_hosts: Sequence[str] = (),
    render_workers: int = 1,
    render_command: Sequence[str] | None = None,
    lab_command: Sequence[str] | None = None,
    installed_plugins: Mapping[str, str] | None = None,
    namespaces: frozenset[str] | None = None,
    access_policy: security.AccessPolicy | None = None,
) -> FastAPI:
    """The dashboard over the results root ``results_root``: runs from its
    ``runs/``, reports from its ``reports/`` and compare renders from its
    ``.fabricgym-studio/compare/``.

    ``host`` is the bind address: requests must name it or a loopback name in
    ``Host``. ``extra_hosts`` admits more names; tests pass ``testserver``.

    ``report_registry`` is the reports the pages list and key renders on; by
    default every installed report, discovered once here and not per request.
    The render worker, a separate process, discovers for itself.

    ``lab_command`` is the program and leading arguments the Labs pages run core's commands
    through (default ``python -m fabricgym``); tests pass a stand-in.

    ``access_policy`` says what a request may change (security.access); None is the bind
    policy, everything on a loopback bind and nothing otherwise. Tests grant some."""
    if panel_registry is None:
        panel_registry = discover_panels()
    if methodology_registry is None:
        methodology_registry = discover_methodologies()
    if report_registry is None:
        report_registry = discover_reports(ReportRegistry())
    results_root = Path(results_root)
    if service is None:
        service = open_query_service(results_root)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        app.state.render_jobs.shutdown()
        service.close()

    app = FastAPI(title="FabricGym results", lifespan=lifespan)
    app.state.service = service
    app.state.panels = panel_registry
    app.state.reports = report_registry
    app.state.probes = ProbeCache(panel_registry)
    app.state.report_counts = {}  # (run fingerprint, report ids) -> applicable report titles
    app.state.methodologies = methodology_registry
    app.state.experiment_cache = {}  # (run fingerprints, methodology ids, records) -> experiments, one entry
    app.state.results_root = results_root
    app.state.installed_plugins = (
        {p.name: p.version for p in installed_plugin_packages()}
        if installed_plugins is None
        else dict(installed_plugins)
    )
    app.state.namespaces = installed_namespaces() if namespaces is None else namespaces

    from fabricgym_studio.compare_cache import cache_root
    from fabricgym_studio.render_jobs import RenderJobs

    def _still_valid(key) -> bool:
        """True when every run's fingerprint is what the job was keyed on."""
        current = {e.run_id: e.fingerprint for e in service.entries(list(key.run_ids))}
        return bool(tuple(current.get(r) for r in key.run_ids) == key.fingerprints)

    jobs_kwargs: dict = {"workers": render_workers, "still_valid": _still_valid}
    if render_command is not None:
        jobs_kwargs["command"] = tuple(render_command)
    app.state.render_jobs = RenderJobs(cache_root(results_root), **jobs_kwargs)
    app.state.bind_host = host
    # Who may change things (security.access); None is the bind policy, a test's grants some.
    app.state.access_policy = access_policy
    app.state.lab_command = tuple(lab_command) if lab_command is not None else DEFAULT_PREFIX
    app.state.allowed_hosts = security.allowed_hosts(host, extra_hosts)
    app.state.templates = Jinja2Templates(
        directory=str(HERE / "templates"), context_processors=[theme_context]
    )
    # Our own CSS and JS change between releases; a content hash in the URL
    # makes a browser fetch the new file instead of reusing a cached one.
    app.state.templates.env.filters["human_size"] = human_size
    app.state.templates.env.filters["kind_title"] = kind_title
    app.state.templates.env.filters["home_short"] = home_short
    app.state.templates.env.filters["duration"] = format_duration
    app.state.templates.env.globals["asset"] = {
        name: f"/static/{name}?v="
        + hashlib.sha256((HERE / "static" / name).read_bytes()).hexdigest()[:10]
        for name in (
            "tokens.css",
            "app.css",
            "app.js",
            "task.js",
            "lab.js",
            "vendor/lucide/sprite.svg",
            # The editor bundle: a browser holding an older one (no diff view) must not reuse it.
            "vendor/editor/editor.js",
            "vendor/editor/editor.css",
        )
    }
    # What the component macros (templates/_ui.html) read; they never see page context.
    app.state.templates.env.globals.update(
        effects=EFFECTS,
        writes_nothing=WRITES_NOTHING,
        badge_for=badge_for,
        tone_icon=tone_icon,
        ui_id=ui_id,
        task_display=task_display,
        task_trimmed_line=TRIMMED_LINE,
        namespace_changed_reason=NAMESPACE_CHANGED_REASON,
        namespace_changed_note=NAMESPACE_CHANGED_NOTE,
        toast_tones=TOAST_TONES,
        permission_for=permission_for,
    )
    app.add_exception_handler(QueryError, query_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    security.install(app, app.state.allowed_hosts)
    app.mount(
        "/static/vendor", StaticFiles(directory=str(HERE / "static" / "vendor")), name="vendor"
    )

    @app.get("/static/plotly.min.js")
    def plotly_js() -> FileResponse:
        return FileResponse(PLOTLY_JS, media_type="application/javascript")

    @app.get("/static/{name}")
    def static(name: str) -> FileResponse:
        path = (HERE / "static" / name).resolve()
        if path.parent != (HERE / "static").resolve() or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True}

    @app.get("/healthz/page", response_class=HTMLResponse)
    def healthz_page(request: Request) -> HTMLResponse:
        response: HTMLResponse = app.state.templates.TemplateResponse(
            request, "base.html", {"active": None}
        )
        return response

    routes.register(app)
    experiment_routes.register(app)
    lab_routes.register(app)
    lab_page_routes.register(app)  # after lab_routes: /labs/installation is not a lab id
    lab_file_routes.register(app)
    design_routes.register(app)
    return app
