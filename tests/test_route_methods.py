"""Every GET the app serves is reviewed. A GET must be safe to follow from a link, an
image tag or a prefetch, so a new GET route fails here until someone reads its handler
and lists it: in SAFE_GET_ROUTES when it changes nothing, in WORK_GET_ROUTES when it
runs a command or writes cache, with the reason."""

import re

import pytest

from fabricgym_studio import security

pytestmark = pytest.mark.unit

# Handlers read in full: none writes a file, starts a process or changes a lab. Starlette
# adds HEAD to every GET route, so matching GET in `methods` covers HEAD too.
SAFE_GET_ROUTES = frozenset(
    {
        "/openapi.json",  # FastAPI's generated schema
        "/docs",  # Swagger UI page
        "/docs/oauth2-redirect",  # Swagger UI static redirect page
        "/redoc",  # ReDoc page
        "/static/plotly.min.js",  # FileResponse of a packaged file
        "/static/{name}",  # packaged file; rejects any path outside static/ with 404
        "/healthz",  # {"ok": true}
        "/healthz/page",  # renders base.html
        "/",  # runs page: reads the query service
        "/partials/runs",  # same rows as a partial
        "/compare",  # redirect
        "/compare/{tab}",  # reads the query service, renders
        "/partials/compare-timeseries",  # one read-only panel query
        "/partials/render-progress/{digest}",  # reads a job's snapshot; never starts one
        "/sql",  # renders the editor, runs only a registered panel's own SQL
        "/partials/metrics/{table}",  # table names from the query service
        "/run/{run_id}",  # run pages: read the run and the query service
        "/run/{run_id}/{tab}",
        "/partials/panel/{panel_id}",  # one read-only panel query
        "/run/{run_id}/file/{path:path}",  # serves a run file, path confined to the run
        "/run/{run_id}/view/{path:path}",  # renders a run file
        "/run/{run_id}/report/{path:path}",  # serves a saved report
        "/methodologies",  # lists methodologies
        "/experiments",  # lists experiments from the results
        "/experiments/by-name/{name}",  # redirect, or the experiment page
        "/partials/experiments/by-name/{name}/run/progress",  # reads the run's output only
        "/experiment/{methodology_id}/{key}",  # page, or a redirect that canonicalises params
        "/labs",  # lab list: no check command runs here (counts does)
        "/labs/installation",  # reads the installation
        "/labs/{lab_id}",  # lab page: reads files, runs no command
        "/partials/labs/{lab_id}/run",  # the last run's output, read from memory or its log
        "/partials/labs/{lab_id}/run/progress",  # same, as a progress document
        "/labs/{lab_id}/file",  # file page: reads the file and any draft
        "/labs/{lab_id}/raw",  # serves a lab file
        "/design",  # design-system pages; static fixtures only
        "/design/fake-task",
        "/design/fake-task/panel",
        "/design/toast",
        "/design/slow",  # sleeps at most 3 s, then 204
        "/design/unavailable",
    }
)

# GETs that do work. Each says what, and whether security.py refuses it to a foreign
# origin (the page-GET guard: QUERY_GETS / QUERY_GET_PATTERNS).
WORK_GET_ROUTES = {
    # Origin-guarded. Each runs a command the lab description names, as a child process
    # in the workspace, read-only by that command's contract.
    "/partials/labs/counts": "runs each lab's out-of-date check",
    "/partials/labs/shapes": "runs `lab choices`",
    "/partials/labs/{lab_id}/status": "runs the out-of-date check",
    "/partials/labs/{lab_id}/preview": "runs the rebuild preview",
    "/partials/labs/{lab_id}/guide": "runs `lab status` and `lab choices`",
    "/labs/{lab_id}/choices": "runs `lab choices`",
    # Origin-guarded. Reads results through the query service; a SELECT can be costly.
    "/api/query.csv": "runs the caller's SQL",
    # Origin-guarded. A GET starts the render when none exists (a render process and a
    # cache directory written); only Retry (POST) restarts a failed one.
    "/partials/compare-reports": "starts a render job, writes the compare cache",
    "/partials/run-reports": "starts a render job, writes the compare cache",
}

# A work GET security.py need not refuse: it writes only the cache's last-opened stamp.
UNGUARDED_WORK_GET_ROUTES = {
    "/compare/report/{digest}/{path:path}": "touches the render's last-opened stamp (clean --unused-for)",
}


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "x", path)


def _is_guarded(path: str) -> bool:
    concrete = _concrete(path)
    return concrete in security.QUERY_GETS or any(
        p.fullmatch(concrete) for p in security.QUERY_GET_PATTERNS
    )


def _get_paths(app) -> set[str]:
    # The /static/vendor Mount has no `methods`: StaticFiles serves packaged files only
    # (GET and HEAD, no writes), so it is not walked.
    paths = set()
    for route in app.routes:
        methods = getattr(route, "methods", None)
        if methods and "GET" in methods:
            paths.add(route.path)
    return paths


def test_every_get_route_is_on_the_safe_list(make_client):
    app = make_client().app
    reviewed = SAFE_GET_ROUTES | WORK_GET_ROUTES.keys() | UNGUARDED_WORK_GET_ROUTES.keys()
    found = _get_paths(app)
    assert not found - reviewed, (
        f"GET routes nobody reviewed: {sorted(found - reviewed)}. Read the handler; list it in "
        "SAFE_GET_ROUTES if it changes nothing, else in WORK_GET_ROUTES with its guard."
    )
    assert not reviewed - found, f"listed but not served: {sorted(reviewed - found)}"


def test_the_lists_do_not_overlap():
    safe, work, ungu = SAFE_GET_ROUTES, set(WORK_GET_ROUTES), set(UNGUARDED_WORK_GET_ROUTES)
    assert not (safe & work or safe & ungu or work & ungu)


def test_every_work_get_is_refused_to_a_foreign_origin_except_the_stamp_touch():
    unguarded = [p for p in WORK_GET_ROUTES if not _is_guarded(p)]
    assert not unguarded, f"work GETs a foreign origin may trigger: {unguarded}"
    assert not [p for p in UNGUARDED_WORK_GET_ROUTES if _is_guarded(p)], "now guarded: move it"


def test_no_safe_route_is_marked_origin_guarded():
    # security.py's guard list names work; a route in both says the review disagrees with it.
    assert not [p for p in SAFE_GET_ROUTES if _is_guarded(p)]
