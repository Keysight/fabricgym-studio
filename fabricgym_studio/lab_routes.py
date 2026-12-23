"""The Labs tab: the labs list, Add Lab, each lab's status and the Installation section
(docs/designs/ui-refinement.md#labs-list).

The installation is looked up on every request (``installation.current()`` caches it), so the
studio starts, and these pages explain what is missing, even when there is no installation
yet. ``lab_context`` is the dependency every lab page uses: it raises ``LabSetupError`` when
the installation or its description cannot be used, and one handler turns that into the
explanation instead of the page. The command runner is created on first use and kept per
installation, for the same reason.
"""

from __future__ import annotations

import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from fabricgym import installation
from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from fabricgym_studio.errors import error_response
from fabricgym_studio.feedback import toast_header
from fabricgym_studio.lab.actions import command_for
from fabricgym_studio.lab.commands import (
    COUNT_TIMEOUT_S,
    CommandError,
    CommandRunner,
    Run,
    build_argv,
    run_json,
)
from fabricgym_studio.lab.description import (
    Command,
    Description,
    DescriptionError,
    load_description,
    version_warning,
)
from fabricgym_studio.lab.guide import GuideFailure, lab_choices
from fabricgym_studio.lab.labs import Lab, LabError, add_lab, check_lab_name, list_labs
from fabricgym_studio.lab.pipelines import Pipeline, build_view, default_site, scan
from fabricgym_studio.lab.preview import PREVIEWABLE
from fabricgym_studio.lab.shapes import init_new_lab, type_cards
from fabricgym_studio.security import MANAGE_LABS, RUN_COMMANDS, Access, access
from fabricgym_studio.tasks import format_duration

COUNT_WORKERS = 8
"""How many labs' out-of-date checks the Labs list runs at once. Each is a CLI start, about
a second of its own, so run one after another the list waits for the sum of them."""
SETUP_HINT = "Run `fabricgym setup` to create or refresh the installation, then reload this page."
ACTION_TITLES = {
    "build": "Build",
    "discover": "Discover",
    "deploy": "Deploy",
    "cleanup": "Cleanup",
    "forget": "Mark Destroyed",
    "scaffold": "Create",
    "smoke": "Smoke Test",
    "lab-init": "Use Lab Type",
    "remove": "Remove File",
}
"""How a command is named: its confirmation's title and its task panel's start with it, and
a running lab's status on the Labs list."""


class LabSetupError(Exception):
    """There is no usable installation or description; the message explains what to do."""


@dataclass(frozen=True)
class LabContext:
    workspace: Path
    desc: Description
    labs: list[Lab]
    labs_error: str | None
    version_warning: str | None
    access: Access
    """What this request may change (security.access): every gate asks it for one permission."""


def lab_context(request: Request) -> LabContext:
    """The installation's workspace, description and labs, or ``LabSetupError``."""
    try:
        workspace = installation.current().workspace
    except installation.InstallationError as exc:
        raise LabSetupError(str(exc)) from exc
    try:
        desc = load_description(workspace)
        desc.labs_file()  # every lab page needs it; a description without one is unusable
        labs, labs_error = list_labs(workspace, desc)
    except KeyError as exc:
        raise LabSetupError(
            f"the installation description lists no {exc.args[0]!r} file, which the labs need"
        ) from exc
    except (DescriptionError, LabError) as exc:
        raise LabSetupError(str(exc)) from exc
    return LabContext(
        workspace=workspace,
        desc=desc,
        labs=labs,
        labs_error=labs_error,
        version_warning=version_warning(desc),
        access=access(request),
    )


def lab_runner(app: FastAPI) -> CommandRunner:
    """The app's command runner, kept in ``app.state.lab_runner`` for the current installation's
    bootstrap directory (where its logs and marker go) and replaced if that directory changes."""
    try:
        state_dir = installation.current().bootstrap_dir
    except installation.InstallationError as exc:
        raise LabSetupError(str(exc)) from exc
    runner: CommandRunner | None = app.state.lab_runner
    if runner is None or runner.state_dir != state_dir:
        runner = CommandRunner(state_dir, prefix=app.state.lab_command)
        app.state.lab_runner = runner
    return runner


def staleness_argvs(desc: Description, lab: Lab) -> list[list[str]]:
    """The description's out-of-date checks for ``lab``: one per kind that has one, with the lab
    filled in. Kinds that share an argument list share one run."""
    argvs: dict[tuple[str, ...], list[str]] = {}
    for kind in desc.kinds:
        if kind.staleness is None or not kind.staleness.argv:
            continue
        cmd = Command(
            argv=kind.staleness.argv,
            effect="reads-lab",
            placeholders={},
            needs_acceptance=None,
            plan=None,
        )
        argv = build_argv(
            cmd,
            {"lab": str(lab.root)},
            files={},
            user={},
            part_pattern=desc.part_pattern,
            default_site=default_site(desc),
        )
        argvs.setdefault(tuple(argv), argv)
    return list(argvs.values())


def pipeline_count(desc: Description, lab: Lab) -> int | None:
    """How many of the lab's files are of a kind with an out-of-date check (the bound kind: one
    per pipeline); None for a lab that has no pipelines or cannot be read."""
    if lab.problem is not None:
        return None
    return sum(
        1
        for f in scan(lab, desc)
        if f.kind is not None and f.kind.staleness is not None and f.kind.staleness.argv
    )


def _status_rows(out: Any) -> list[dict[str, Any]]:
    if not isinstance(out, list) or not all(isinstance(r, dict) and "status" in r for r in out):
        raise CommandError("unexpected output: expected a list of status rows")
    return out


def lab_status_rows(request: Request, ctx: LabContext, lab: Lab) -> list[dict[str, Any]] | None:
    """Every row the description's out-of-date checks print for ``lab``, or None when the
    description has no check. ``CommandError`` (or ``ArgvError``) when a check fails."""
    argvs = staleness_argvs(ctx.desc, lab)
    if not argvs:
        return None
    rows: list[dict[str, Any]] = []
    for argv in argvs:
        out = run_json(
            argv, cwd=ctx.workspace, prefix=request.app.state.lab_command, timeout_s=COUNT_TIMEOUT_S
        )
        rows += _status_rows(out)
    return rows


STATUS_TEXT = {
    "current": "current",
    "stale": "out of date",
    "adopted": "adopted",
    "unresolvable": "unresolvable",
    "error": "error",
}
"""How each out-of-date check status reads on a pipeline."""
STALE_BOUND = "The spec changed since this was built"
"""Beside a stale bound file, when the check gives no reason of its own."""
NO_CHECK = "The installation describes no out-of-date check."
"""Why a lab has no status: under its Pipelines heading, and its Labs-list cell's tip."""
STALE_DEPLOYED = "Its bound file changed since the deploy"
"""Beside a deployed file whose recorded bound hash is not its bound file's."""


def status_id(pipeline: Pipeline) -> str:
    """The DOM id of a pipeline's out-of-date mark, shared by the page and the status partial."""
    key = f"{pipeline.fabric}\0{pipeline.site}".encode()
    return "status-" + hashlib.sha256(key).hexdigest()[:12]


def stage_note_id(pipeline: Pipeline, stage: str) -> str:
    """The DOM id of a stage's note (``bound`` or ``deployed``): the status partial marks
    it stale out of band, and the rail's dot is drawn from that mark."""
    return f"{status_id(pipeline)}-{stage}-note"


def pipeline_status(
    p: Pipeline, row: dict[str, Any] | None, failed: bool, previewable: bool
) -> dict[str, Any]:
    """One pipeline's marks from the out-of-date check: its header badge (``id``,
    ``status``, ``reason``), and its Bound and Deployed stages' notes, each stale or not.
    The bound file is stale when its check row says so; a deployed file when its recorded
    bound hash is not its bound file's (known without the check). Either makes the header
    Out of date (unless it is adopted or unresolvable, which keep their badge), its reason
    beside the stage's file rather than on the header. With no check, or no ``row`` for it,
    only a deployed file can be stale. A failed check is the lab's: its reason is in the
    page's summary, and each pipeline is "Not checked" (``unchecked``). A pipeline with no
    spec file says "Spec missing" (nothing can build it) where it would otherwise be quiet
    or not checked; out of date, adopted, unresolvable and a check error keep their badge,
    shown as such. ``out_of_date`` is whether it counts as
    out of date, which the lab's count is made of. ``preview`` is the pipeline's names
    (``fabric``, ``site``) for its Bound stage's Preview, when
    the description can preview (``previewable``) and the check's row says the bound file
    itself is stale or adopted (a stale deployed file alone would rebuild nothing); else
    None."""
    deployed_stale = any(d.stale for d in p.deployed)
    bound_stale = row is not None and row["status"] == "stale"
    reason = row.get("reason") if row is not None else None
    if failed:
        status, reason = "unchecked", None
    elif row is None:
        status = "stale" if deployed_stale else "current"
    else:
        status = str(row["status"]) if row["status"] in STATUS_TEXT else "error"
        # Adopted and unresolvable are shown as such, never as out of date: a
        # stale deployed file then shows on its Deployed stage only.
        if deployed_stale and status == "current":
            status = "stale"
    bound_reason = reason if bound_stale and isinstance(reason, str) and reason else STALE_BOUND
    out_of_date = status == "stale"
    offer = previewable and not failed and row is not None and row["status"] in PREVIEWABLE
    if p.spec is None and status in ("current", "unchecked"):
        status, reason = "spec-missing", None
    return {
        "id": status_id(p),
        "status": status,
        "out_of_date": out_of_date,
        "text": STATUS_TEXT.get(status, status),
        "reason": None if status in ("stale", "spec-missing") else reason,
        "notes": [
            {"id": stage_note_id(p, "bound"), "stale": bound_stale, "text": bound_reason},
            {"id": stage_note_id(p, "deployed"), "stale": deployed_stale, "text": ""},
        ],
        "preview": {"fabric": p.fabric, "site": p.site} if offer and p.bound is not None else None,
        # The check's own word on the bound file (not the header's, which a stale deployed
        # file also sets), for Build: off when a rebuild would write the same topology.
        "bound_status": None if failed or row is None else row["status"],
    }


def row_for(p: Pipeline, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The check row of pipeline ``p``: the one naming its bound file, else its label."""
    real = os.path.realpath(p.bound.path) if p.bound is not None else None
    return next(
        (r for r in rows if isinstance(r.get("path"), str) and os.path.realpath(r["path"]) == real),
        None,
    ) or next((r for r in rows if r.get("label") == p.label), None)


def lab_statuses(
    desc: Description, lab: Lab, rows: list[dict[str, Any]] | None, failed: bool = False
) -> tuple[list[dict[str, Any]], int]:
    """Every pipeline's ``pipeline_status`` and how many things in the lab are out of date:
    the pipelines whose header says so or any of whose deployed files is stale (an adopted
    pipeline keeps its header badge, but its stale deployed file still counts), and the
    stale check rows no pipeline claims (another kind's check, a site's). The lab page's
    summary and the Labs list's count are both this number, so they never disagree."""
    view = build_view(scan(lab, desc), desc)
    previewable = command_for(desc, "preview") is not None
    statuses, claimed = [], []
    for p in view.pipelines:
        row = row_for(p, rows) if rows is not None else None
        if row is not None:
            claimed.append(row)
        statuses.append(pipeline_status(p, row, failed, previewable))
    stale = sum(
        1
        for p, s in zip(view.pipelines, statuses, strict=True)
        if s["out_of_date"] or any(d.stale for d in p.deployed)
    )
    stale += sum(
        1 for r in rows or [] if r.get("status") == "stale" and not any(r is c for c in claimed)
    )
    return statuses, stale


def early_status(lab: Lab, running: Run | None) -> dict[str, Any] | None:
    """A lab's status when the page can tell it without a check, in this order of precedence:
    a problem (it beats a running command: the lab cannot be used either way), a command
    running. None: the check decides."""
    cell: dict[str, Any] = {"id": lab.id}
    if lab.problem is not None:
        return {**cell, "kind": "problem", "state": lab.problem_kind, "reason": lab.problem}
    if running is not None:
        title = ACTION_TITLES.get(running.action, running.action.capitalize())
        now = time.time()
        return {
            **cell,
            "kind": "running",
            "text": f"{title} running",
            "elapsed": format_duration(now - running.started_at),
            "started_at": running.started_at,
            "now": now,
        }
    return None


def _failure(exc: Exception) -> str:
    """A failed check's reason, as the status badges show it beside "Check failed"."""
    return str(exc.args[0] if exc.args else exc)[:500]


def lab_check(
    request: Request, ctx: LabContext, lab: Lab
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """The lab's out-of-date check: its rows (None when there is no check) and, when it
    failed, why (a failed check must never fail the page)."""
    try:
        return lab_status_rows(request, ctx, lab), None
    except Exception as exc:
        return None, _failure(exc)


def summary_cell(
    lab: Lab,
    statuses: list[dict[str, Any]],
    stale: int,
    rows: list[dict[str, Any]] | None,
    failure: str | None,
) -> dict[str, Any]:
    """A lab's status after ``early_status`` (a problem, a command running), from its check:
    the one precedence the Labs list's cell and the lab page's header both draw
    (ui-refinement.md#labs-list; R-F2-4). ``kind``: unknown (the check failed; ``title``
    says why), stale (``text`` is the count), empty (no pipelines and nothing out of date:
    "No pipelines", never "Up to date"), none (nothing to check; ``title`` says why), ok."""
    cell: dict[str, Any] = {"id": lab.id, "kind": "none", "text": "\N{EN DASH}", "title": None}
    if failure is not None:
        cell.update(kind="unknown", text="?", title=failure)
    elif stale:
        cell.update(kind="stale", text=str(stale))
    elif not statuses:
        cell.update(kind="empty", text="No pipelines")
    elif rows is None:  # nothing checked, and no deployed file is stale
        cell["title"] = NO_CHECK
    else:
        cell.update(kind="ok", text="0")
    return cell


def _count_for(
    request: Request, ctx: LabContext, lab: Lab, running: Run | None = None
) -> dict[str, Any]:
    """A lab's status cell (templates/_labs_status_cell.html): ``early_status``, else its
    ``summary_cell``."""
    early = early_status(lab, running)
    if early is not None:
        return early
    rows, failure = lab_check(request, ctx, lab)
    try:
        statuses, stale = lab_statuses(ctx.desc, lab, rows, failure is not None)
    except Exception as exc:  # a failed count must never fail the page
        return summary_cell(lab, [], 0, None, _failure(exc))
    return summary_cell(lab, statuses, stale, rows, failure)


def _running(app: FastAPI) -> dict[str, Run]:
    """Each lab running a command now, by id."""
    return {run.lab_id: run for run in lab_runner(app).active()}


def file_href(path: str) -> str:
    return f"/labs/installation/file?path={quote(path, safe='/')}"


def _installation_files(ctx: LabContext) -> list[dict[str, Any]]:
    return [
        {
            "id": f.id,
            "path": f.path,
            "href": file_href(f.path),
            "exists": (ctx.workspace / f.path).exists(),
        }
        for f in ctx.desc.installation_files
    ]


def render(request: Request, name: str, context: dict[str, Any], status: int = 200) -> HTMLResponse:
    """``name`` rendered as a Labs-tab page or partial (``lab_page_routes`` uses it too)."""
    response: HTMLResponse = request.app.state.templates.TemplateResponse(
        request, name, {"active": "labs", **context}, status_code=status
    )
    return response


def _page(request: Request, ctx: LabContext, **extra: Any) -> dict[str, Any]:
    labs_file = next((f for f in ctx.desc.installation_files if f.id == "labs"), None)
    running = _running(request.app)
    return {
        "setup_error": None,
        "ctx": ctx,
        "labs_href": file_href(labs_file.path) if labs_file else None,
        "pipelines": {lab.id: pipeline_count(ctx.desc, lab) for lab in ctx.labs},
        # What each row's status cell shows before the counts partial fills the rest in, by
        # row: a root listed twice has one id, and its second row says so.
        "early": [early_status(lab, running.get(lab.id)) for lab in ctx.labs],
        "read_only_add": ctx.access.why_not(MANAGE_LABS),
        "installation_files": _installation_files(ctx),
        "installation_only": False,
        "error": None,
        "typed": "",
        **extra,
    }


def setup_error_handler(request: Request, exc: Exception) -> Response:
    """A lab page cannot work without an installation: say why instead of failing."""
    assert isinstance(exc, LabSetupError)
    if request.url.path.startswith("/partials/"):
        return error_response(request, 503, str(exc))
    status = 200 if request.method == "GET" else 409
    return render(
        request, "labs.html", {"setup_error": str(exc), "hint": SETUP_HINT}, status=status
    )


def register(app: FastAPI) -> None:
    app.state.lab_runner = None
    app.add_exception_handler(LabSetupError, setup_error_handler)

    @app.get("/labs", response_class=HTMLResponse)
    def labs_page(request: Request) -> HTMLResponse:
        return render(request, "labs.html", _page(request, lab_context(request)))

    @app.post("/labs", response_model=None)
    def add_lab_route(request: Request, path: str = Form(""), shape: str = Form("")) -> Response:
        denied = access(request).why_not(MANAGE_LABS)
        if denied is not None:
            return error_response(request, 403, denied)
        # Posted by htmx (ui-refinement.md#other-waits, #labs-list), the answer is in place:
        # the labs page, from which the form takes #labs-body (the list, and a fresh closed
        # dialog in place of the open one), with a toast; a refusal redraws only the
        # dialog's field row, its error under the field, and toasts nothing, so the dialog
        # stays open. Posted plainly: a redirect, or the page with the error and its dialog
        # drawn open, as before.
        in_place = "hx-request" in request.headers
        ctx = lab_context(request)
        try:
            check_lab_name(ctx.desc, path)
            lab = add_lab(ctx.workspace, ctx.desc, path)
        except LabError as exc:
            refused = render(
                request, "labs.html", _page(request, ctx, error=str(exc), typed=path), status=400
            )
            if in_place:
                refused.headers.update(
                    {
                        "HX-Retarget": "#add-lab-row",
                        "HX-Reselect": "#add-lab-row",
                        "HX-Reswap": "outerHTML",
                    }
                )
            return refused
        outcome = (
            init_new_lab(
                ctx,
                lab,
                shape,
                prefix=request.app.state.lab_command,
                may_run=access(request).why_not(RUN_COMMANDS),
            )
            if shape
            else None
        )
        if outcome is None or (not outcome.notes and outcome.failure is None):
            if not in_place:
                return RedirectResponse("/labs", status_code=303)
            added = render(request, "labs.html", _page(request, lab_context(request)))
            tone, text = "success", f"Added {lab.name}"
            if outcome is not None:
                text += " with its spec" + (" and site" if outcome.ran > 1 else "")
            added.headers.update(toast_header(tone, text))
            return added
        # The lab stays added; what did not run, or the failed command's output, is drawn on
        # the page (plain or in place) as a note.
        answer = render(
            request,
            "labs.html",
            _page(
                request, lab_context(request), add_notes=outcome.notes, add_failure=outcome.failure
            ),
        )
        if in_place:
            answer.headers.update(toast_header("warning", f"Added {lab.name}, with a note"))
        return answer

    @app.get("/partials/labs/shapes", response_class=HTMLResponse)
    def shapes(request: Request) -> HTMLResponse:
        """The lab-type cards in the Add Lab dialog: core's ``lab choices`` shapes, run for the
        workspace after the page (a child process with a time limit)."""
        denied = access(request).why_not(MANAGE_LABS)
        if denied is not None:
            return error_response(request, 403, denied)  # type: ignore[return-value]
        ctx = lab_context(request)
        choices = lab_choices(ctx, None, prefix=request.app.state.lab_command)
        failure = choices if isinstance(choices, GuideFailure) else None
        types = [] if failure else type_cards(choices)  # type: ignore[arg-type]
        return render(request, "_add_lab_types.html", {"types": types, "failure": failure})

    @app.get("/labs/installation", response_class=HTMLResponse)
    def installation_page(request: Request) -> HTMLResponse:
        return render(
            request, "labs.html", _page(request, lab_context(request), installation_only=True)
        )

    @app.get("/partials/labs/counts", response_class=HTMLResponse)
    def counts(request: Request, running: list[str] = Query(default=[])) -> HTMLResponse:
        """Every lab's status cell; or, from the poll (``running`` names the labs that were
        running when the poller was drawn), only the cells that may have changed: a lab
        running now, and one that has stopped since, which gets its real status once. An
        idle lab's out-of-date check is not run again every 10 s."""
        ctx = lab_context(request)
        active = _running(request.app)
        # A second entry for a root keeps the status the page drew (its cell has no id of
        # its own here): the first entry's cell is the one with the lab's id.
        listed = [lab for lab in ctx.labs if lab.problem_kind != "duplicate"]
        if running:
            were = set(running)
            listed = [lab for lab in listed if lab.id in active or lab.id in were]
        # Side by side, in the list's order: the wait is the slowest lab's, not the sum.
        with ThreadPoolExecutor(max_workers=min(COUNT_WORKERS, max(len(listed), 1))) as pool:
            cells = list(
                pool.map(lambda lab: _count_for(request, ctx, lab, active.get(lab.id)), listed)
            )
        # While a command runs in any lab, the cells that may change are fetched again every
        # 10 s (silently: a timer is no user's request), so its cell shows it end; none
        # running, no poll.
        now_running = [c["id"] for c in cells if c["kind"] == "running"]
        poll_url = (
            "/partials/labs/counts?" + urlencode({"running": now_running}, doseq=True)
            if now_running
            else None
        )
        return render(request, "_labs_counts.html", {"cells": cells, "poll_url": poll_url})
