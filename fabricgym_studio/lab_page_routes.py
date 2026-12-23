"""One lab's page: its pipelines drawn as vertical stages, the commands run behind confirmations,
the command output panel, the out-of-date marks and Move to Workspace
.

The labs list, its counts and the Installation section stay in ``lab_routes``, which also owns
``lab_context``, ``lab_runner`` and the out-of-date check this page shares with the counts.
Registered after ``lab_routes``, so ``/labs/installation`` is never taken for a lab id.

A confirmation and its run are tied by ``confirmed``, a hash of the exact argument list the
dialog showed: ``/run`` rebuilds the list from the form and refuses an action that needs a
confirmation when the hash is missing (400) or names another list (409).

A Smoke Test runs no description command: its argument list is core's ``smoke_argv`` for the
fit the form names, read from ``lab status`` again by ``/confirm`` and again by ``/run``, which
run it only while core still says the fit is ready (else 409, the dialog drawn again). Its
token is the hash of that list, as any confirmation's.

A rebuild preview (``lab.preview``) is not a command: it is read by its own route as a short
captured command, outside the runner and its lock, and ``/confirm`` and ``/run`` refuse it.
Its Accept is tied to the texts shown by their fingerprint, as a confirmation is to its list.
"""

from __future__ import annotations

import contextlib
import hmac
import os
import shlex
import shutil
import signal
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from markupsafe import Markup
from starlette.concurrency import run_in_threadpool

from fabricgym_studio.errors import error_response
from fabricgym_studio.feedback import toast_header
from fabricgym_studio.lab import access
from fabricgym_studio.lab.actions import (
    ActionError,
    NameRefused,
    NotLocalPipeline,
    Prepared,
    command_for,
    confirm_token,
    path_for,
    permission_for,
    plan_argv,
    prepare,
    runs_at_once,
    scaffold_kinds,
    user_placeholders,
)
from fabricgym_studio.lab.commands import (
    MAX_BUFFER,
    ArgvError,
    BusyError,
    CommandError,
    LoggedRun,
    Run,
    needs_acceptance,
    run_json,
    stopped_by_namespace_change,
)
from fabricgym_studio.lab.description import Command, Description, kind_words
from fabricgym_studio.lab.drafts import draft_path
from fabricgym_studio.lab.effects import EFFECTS
from fabricgym_studio.lab.guide import (
    UNUSED_KINDS,
    ButtonKey,
    GuideFailure,
    SmokeRefused,
    core_refuses,
    guide_view,
    init_blockers,
    lab_command_argv,
    pipeline_label,
    slot_id,
    smoke_argv,
    smoke_command,
    smoke_preset,
)
from fabricgym_studio.lab.guide import lab_choices as core_lab_choices
from fabricgym_studio.lab.guide import lab_status as core_lab_status
from fabricgym_studio.lab.labs import Lab, lab_file_href
from fabricgym_studio.lab.pipelines import (
    BOUND,
    DEPLOYED,
    DISCOVERED,
    SITE,
    SPEC,
    LabFile,
    LabView,
    Pipeline,
    build_view,
    default_site,
    file_label,
    new_pipeline_choices,
    scan,
)
from fabricgym_studio.lab.plugins import Hook, PluginFile, discover_hooks, plugin_files
from fabricgym_studio.lab.preview import (
    ADOPTED_BUTTON,
    ADOPTED_REFUSED,
    ADOPTED_WARNING,
    GOING_STALE,
    NO_CHANGES,
    PREVIEW_CHANGED,
    Preview,
    take_preview,
)
from fabricgym_studio.lab.shapes import type_cards
from fabricgym_studio.lab_routes import (
    ACTION_TITLES,
    NO_CHECK,
    STALE_DEPLOYED,
    STATUS_TEXT,
    LabContext,
    early_status,
    file_href,
    lab_check,
    lab_context,
    lab_runner,
    lab_statuses,
    render,
    row_for,
    stage_note_id,
    status_id,
    summary_cell,
)
from fabricgym_studio.security import MANAGE_LABS, RUN_COMMANDS
from fabricgym_studio.tasks import (
    NAMESPACE_CHANGED_REASON,
    TRIMMED_LINE,
    TaskState,
    TaskView,
    task_json,
)

CHANGED = "the command changed since you confirmed it; confirm again"
PLAN_TIMEOUT_S = 30.0
"""How long a command's plan (cleanup's) may take before its dialog shows the timeout."""
SHIPPED_NOTE = Markup(
    "Setup shipped this file; <code>fabricgym setup</code> keeps your modified copy on "
    "refresh rather than replacing it"
)
"""The shipped note's words, the command as code (markup: the template draws it as is): a
shipped file's banner on its file page, and its tag's tip in the Workspace Files table."""
PROBLEM_TITLES = {
    "missing": "This lab's directory is missing",
    "incomplete": "This lab's subdirectory is missing",
    "duplicate": "This lab is listed twice",
}
"""A lab problem's banner title (``Lab.problem_kind``); its body is the problem itself, and
its action opens the labs file, where each of them is put right."""
NO_SPEC = "No spec file to build from"
"""Why a pipeline with no spec file has Build off: its tip."""
CHECKING = "Checking whether a rebuild would change it"
"""Why Build is off as the page is drawn: the out-of-date check (about a second, most of it
the CLI starting) answers in the status partial, which turns it on or leaves it off."""
UP_TO_DATE = "Up to date: a rebuild writes the same topology"
"""Why Build is off when the check says the bound file is current: core's check is the build
itself, run in memory and compared by content hash, so a rebuild would write nothing new."""
REDEPLOY_NOTE = (
    "Once rebuilt, the deployed fabric is out of date until you clean up and deploy again"
)
"""Build's tip on a pipeline with a live deploy: rebuilding is how a deployed fabric is
changed, and it leaves the deploy out of date (``fabricgym run`` refuses it) until then."""
DEPLOYED_OFF = "Deployed: clean up first to deploy again"
"""Why Deploy is off while the pipeline's deployed file is live (deployed or failed): core
refuses a deploy over an undestroyed one on physical platforms, and containerlab has the lab
already, so Cleanup is the next step."""
PREVIEW_ONLY = "a preview writes nothing and runs only from its Preview, never as a command"
"""Why ``/confirm`` and ``/run`` refuse ``action=preview``."""
NO_PREVIEW = "the installation description has no command to preview"
EDITOR_BASE = "/static/vendor/editor/"
"""Where the editor bundle and its workers are served: the file page's editor, and the
rebuild preview's diff (_preview_dialog.html), which lab.js loads on the first preview."""
NO_VERDICT = (
    "the out-of-date check gave no status for this bound file, so Accept cannot tell "
    "whether it is adopted"
)
"""Why Accept refuses when the check ran but no row answers for the pipeline's bound file."""


def _find_lab(ctx: LabContext, lab_id: str) -> Lab:
    lab = next((lab for lab in ctx.labs if lab.id == lab_id), None)
    if lab is None:
        raise HTTPException(404, f"no lab {lab_id!r} is listed")
    return lab


def running_key(run: Any, keys: list[ButtonKey]) -> ButtonKey | None:
    """Which of the drawn buttons ``keys`` is the command ``run`` now running: the one with
    its action and its label (a run keeps what it acts on as ``label``). None when nothing
    runs, when the run has no label (a new pair's Build, a scaffold), or when its key is not
    exactly one button's: then no button is busy (all are disabled), never the wrong one."""
    if run is None or not run.label:
        return None
    key = (run.action, run.label)
    return key if keys.count(key) == 1 else None


def _live(p: Pipeline) -> bool:
    """Whether the pipeline has a live deploy: a deployed file that is not destroyed."""
    return any(not d.destroyed for d in p.deployed)


def _build_note(p: Pipeline) -> str | None:
    """What Build's tip adds on a pipeline with a live deploy (REDEPLOY_NOTE), else None."""
    return REDEPLOY_NOTE if _live(p) else None


def _build_slots(
    request: Request, ctx: LabContext, lab: Lab, statuses: list[dict[str, Any]]
) -> dict[str, Any]:
    """What the status partial needs to draw each pipeline's Build again, out of band, with
    the check's answer: off with its reason when there is no spec or the bound file is current
    (UP_TO_DATE), else on (also when the check failed: then nothing is known). The command
    context is the page's, as the button is the same macro."""
    _files, view = _lab_files(ctx, lab)
    by_id = {s["id"]: s for s in statuses}
    running = next((r for r in lab_runner(request.app).active() if r.lab_id == lab.id), None)
    builds = []
    for p in view.pipelines:
        s = by_id.get(status_id(p))
        if s is None:
            continue
        blocked = NO_SPEC if p.spec is None else None
        if blocked is None and s.get("bound_status") == "current":
            blocked = UP_TO_DATE
        builds.append(
            {
                "entry": {
                    "sid": status_id(p),
                    "vals": _vals(fabric=p.fabric, site=p.site, label=p.label),
                },
                "blocked": blocked,
                "note": _build_note(p),
            }
        )
    return {
        "ctx": ctx,
        "builds": builds,
        "commands": {"build": command_for(ctx.desc, "build")},
        "runs_at_once": runs_at_once,
        "running": running,
        "busy_key": running_key(running, [("build", p.label) for p in view.pipelines]),
    }


def _hooks(app: FastAPI) -> tuple[dict[str, Hook], list[str]]:
    """The installed plugin hooks, loaded once per app (loading imports the plugins)."""
    if app.state.lab_hooks is None:
        app.state.lab_hooks = discover_hooks()
    hooks: tuple[dict[str, Hook], list[str]] = app.state.lab_hooks
    return hooks


def _shared(f: LabFile) -> bool:
    """A file of a kind the description says is shared setup (so it may be moved to the
    Workspace lab, for every lab). A pipeline's own files stay in their lab."""
    return f.kind is not None and f.kind.shared


def _vals(**values: str) -> dict[str, str]:
    return {k: v for k, v in values.items() if v}


def _lab_files(ctx: LabContext, lab: Lab) -> tuple[list[LabFile], LabView]:
    files = scan(lab, ctx.desc) if lab.problem is None else []
    return files, build_view(files, ctx.desc)


def _create_offers(
    desc: Description, lab: Lab, files: list[LabFile], view: LabView
) -> tuple[bool, list[str]]:
    """What the empty Pipelines state points at (lab.html, _lab_guide.html): whether Create
    has its Pipeline row (a spec and a site to build together, and Build), and the kinds a
    pipeline needs that the lab has no file of yet and Create can make ("a site and a
    fabric spec")."""
    choices = new_pipeline_choices(view)
    scaffolds = [] if lab.is_workspace else scaffold_kinds(desc)
    kinds = {f.kind.kind for f in files if f.kind is not None}
    to_create = [
        " ".join(kind_words(k.kind))
        for k, _ in scaffolds
        if k.kind in (SITE, SPEC) and k.kind not in kinds
    ]
    pipeline_row = bool(command_for(desc, "build") and choices and not lab.is_workspace)
    return pipeline_row, to_create


def _plugin_href(lab: Lab, pf: PluginFile) -> str:
    base = Path(os.path.realpath(lab.fabric_dir))
    real = Path(os.path.realpath(pf.path))
    return lab_file_href(
        lab.id, real.relative_to(base).as_posix() if real.is_relative_to(base) else str(real)
    )


def _made(
    ctx: LabContext, lab: Lab, run: Run | None, form: Mapping[str, str]
) -> dict[str, str] | None:
    """The file a finished, successful Create (a scaffold, ``form`` its form) wrote: its path
    in the lab (``rel``) and its editor page (``href``), from the kind's pattern and the name.
    None for any other run."""
    if run is None or not run.ended or run.returncode != 0 or run.action != "scaffold":
        return None
    found = next(
        ((k, part) for k, part in scaffold_kinds(ctx.desc) if k.kind == form.get("kind")), None
    )
    if found is None:
        return None
    kind, part = found
    rel = path_for(kind, {part: form.get("name", "")})
    return {"rel": rel, "href": lab_file_href(lab.id, rel)} if rel else None


def _created(request: Request, ctx: LabContext, lab: Lab) -> dict[str, str] | None:
    """The lab's last command when it was a Create (a scaffold) that finished: its run, the
    Create row's form, the name it created, and the file it made (``rel``, ``href``). The
    page's redraw carries it, so static/lab.js does not put that name back into the row it
    was typed in (R-F2-8), and the row names the file with an Edit link: after a Create the
    page stays where it was, so the file is reached from there."""
    run = lab_runner(request.app).get(lab.id)
    stored = request.app.state.lab_forms.get(lab.id)
    if stored is None or stored[0] is not run or not stored[1].get("kind"):
        return None
    form = stored[1]
    made = _made(ctx, lab, run, form)
    if made is None or run is None:
        return None
    return {
        "run": run.id,
        "form": f"create-kind-{form['kind']}",
        "name": form.get("name", ""),
        **made,
    }


def _problem(ctx: LabContext, lab: Lab) -> dict[str, Any] | None:
    """A lab problem as its page draws it (the page draws nothing below it): the header's
    badge (the Labs list's cell), the banner's title and body, and the labs file's link."""
    if lab.problem is None or lab.problem_kind is None:
        return None
    labs_file = next((f for f in ctx.desc.installation_files if f.id == "labs"), None)
    return {
        "cell": early_status(lab, None),
        "title": PROBLEM_TITLES[lab.problem_kind],
        "text": lab.problem,
        "href": file_href(labs_file.path) if labs_file else None,
    }


def _lab_page(request: Request, ctx: LabContext, lab: Lab) -> dict[str, Any]:
    """Everything ``lab.html`` draws: the pipelines with their buttons' form values, the files
    outside them, the plugin files under their sites, and the warnings."""
    desc = ctx.desc
    files, view = _lab_files(ctx, lab)
    sites = [f for f in files if f.kind is not None and f.kind.kind == SITE]
    hooks, warnings = _hooks(request.app)
    plugins: list[PluginFile] = []
    if hooks and sites and not lab.is_workspace:
        plugins, _schemas, call_warnings = plugin_files(lab, sites, hooks)
        warnings = [*warnings, *call_warnings]
    by_site: dict[Path, list[dict[str, Any]]] = {}
    for pf in plugins:
        by_site.setdefault(pf.site, []).append({"file": pf, "href": _plugin_href(lab, pf)})
    plugin_reals = {Path(os.path.realpath(pf.path)) for pf in plugins}
    runner = lab_runner(request.app)
    running = next((r for r in runner.active() if r.lab_id == lab.id), None)
    commands = {
        a: command_for(desc, a) for a in ("build", "discover", "deploy", "cleanup", "forget")
    }
    keys: list[ButtonKey] = []  # every command button drawn, for the running rule
    pipelines = []
    builtin = default_site(desc)
    # With an out-of-date check, Build is drawn off until the status partial has its answer.
    checked = lab.problem is None and desc.kind(BOUND).staleness is not None
    # The setup guide (_lab_guide.html) is drawn on a lab whose description has lab status.
    guided = lab.problem is None and not lab.is_workspace and "status" in desc.lab_commands
    for p in view.pipelines:
        deployed = []
        # The pipeline's own deployed file (named after its bound file) first, then stale
        # ones, then the rest: Deploy and its attention mark sit on the first line, beside
        # the reason they refer to.
        for d in sorted(p.deployed, key=lambda d: (d.linked_by != "parts", not d.stale)):
            parts = d.file.parts
            label = file_label(d.file, desc)
            deployed.append(
                {
                    "link": d,
                    "label": label,
                    "vals": _vals(
                        action="cleanup",
                        fabric=parts.get("fabric", ""),
                        site=parts.get("site", ""),
                        label=label,
                    ),
                }
            )
        live_labels = [file_label(d.file, desc) for d in p.deployed if not d.destroyed]
        keys += [(a, label) for label in live_labels for a in ("cleanup", "forget")]
        keys += [("build", p.label)] + ([("discover", p.label)] if p.site_file else [])
        keys += [("deploy", p.label)] if p.bound else []
        pipelines.append(
            {
                "p": p,
                "sid": status_id(p),
                "vals": _vals(fabric=p.fabric, site=p.site, label=p.label),
                "deployed": deployed,
                "stale_deployed": any(d.stale for d in p.deployed),
                "no_spec": NO_SPEC if p.spec is None else None,
                "build_blocked": NO_SPEC if p.spec is None else (CHECKING if checked else None),
                "build_note": _build_note(p),
                "deploy_blocked": DEPLOYED_OFF if _live(p) else None,
                # The description's default site (core's built-in one) has no file to show,
                # edit or discover; the Inputs stage names it instead of a missing file.
                "builtin_site": p.site_file is None and p.site == builtin,
                "bound_note": stage_note_id(p, "bound"),
                "deployed_note": stage_note_id(p, "deployed"),
                "plugins": by_site.get(p.site_file.path, []) if p.site_file else [],
                "guide_slot": slot_id(p.fabric, p.site) if guided else None,
            }
        )
    # Open when the lab charts one pipeline; with several they start closed (lab.js applies the
    # same rule once the guide has drawn any pipelines of its own).
    for entry in pipelines:
        entry["open"] = len(pipelines) == 1
    unlinked = []
    for u in view.unlinked_deployed:
        label = file_label(u.file, desc)
        parts = u.file.parts
        vals = _vals(
            action="cleanup",
            fabric=parts.get("fabric", ""),
            site=parts.get("site", ""),
            label=label,
        )
        unlinked.append({"u": u, "vals": None if u.destroyed else vals})
        keys += [] if u.destroyed else [("cleanup", label)]
    # The Workspace lab draws no pipelines: the files that belong in a lab (neither shared
    # setup nor shipped) are listed under its Pipelines heading instead, and a live
    # deployment among them keeps its Cleanup.
    misplaced: list[dict[str, Any]] = []
    if lab.is_workspace:
        destroyed = {d.file.rel for p in view.pipelines for d in p.deployed if d.destroyed}
        destroyed |= {u.file.rel for u in view.unlinked_deployed if u.destroyed}
        for f in files:
            if f.kind is None or f.kind.shared or f.shipped:
                continue
            cleanup: dict[str, str] | None = None
            if f.kind.kind == DEPLOYED and commands["cleanup"] and f.rel not in destroyed:
                label = file_label(f, desc)
                cleanup = _vals(
                    action="cleanup",
                    fabric=f.parts.get("fabric", ""),
                    site=f.parts.get("site", ""),
                    label=label,
                )
                keys += [("cleanup", label)]
            misplaced.append({"f": f, "vals": cleanup, "destroyed": f.rel in destroyed})
    choices = new_pipeline_choices(view)
    new_specs = sorted({s for s, _ in choices})
    new_sites = sorted({t for _, t in choices})
    scaffolds = [] if lab.is_workspace else scaffold_kinds(desc)
    pipeline_row, to_create = _create_offers(desc, lab, files, view)
    return {
        "ctx": ctx,
        "lab": lab,
        "files": files,
        "view": view,
        "pipelines": pipelines,
        "unlinked": unlinked,
        "other": [f for f in view.other if Path(os.path.realpath(f.path)) not in plugin_reals],
        "unpaired_plugins": [
            entry
            for site in sites
            if not any(p.site_file == site for p in view.pipelines)
            for entry in by_site.get(site.path, [])
        ],
        "warnings": warnings,
        "commands": commands,
        "runs_at_once": runs_at_once,
        "running": running,
        "busy_key": running_key(running, keys),
        "stale_deployed_text": STALE_DEPLOYED,
        "new_specs": new_specs,
        "new_sites": new_sites,
        # Whether Create has its Pipeline row: _create.html draws it, and the empty
        # Pipelines state points at it (lab.html).
        "pipeline_row": pipeline_row,
        "scaffolds": scaffolds,
        "to_create": to_create,
        "movable": [] if lab.is_workspace else [f for f in files if _shared(f)],
        "misplaced": misplaced,
        "workspace_files": [f for f in files if f.rel not in {m["f"].rel for m in misplaced}],
        "href": lambda path: lab_file_href(lab.id, path),
        # The banner on a page some of whose changes this request may not make.
        "read_only": None if ctx.access.everything else ctx.access.reason,
        "shipped_note": SHIPPED_NOTE,
        "titles": ACTION_TITLES,
        "problem": _problem(ctx, lab),
        "created": None if lab.is_workspace else _created(request, ctx, lab),
        "guided": guided,
    }


def _plan_view(raw: Any) -> dict[str, Any]:
    """Core's destroy plan as the dialog shows it: refusals first, then each node's steps in
    the order they run. ``CommandError`` when the output is not a plan."""
    steps = raw.get("steps") if isinstance(raw, dict) else None
    if not isinstance(steps, list) or not all(
        isinstance(s, dict) and isinstance(s.get("summary"), str) for s in steps
    ):
        raise CommandError("unexpected output: expected a plan with a list of steps")
    refusals = [s for s in steps if s.get("action") == "refuse"]
    nodes: dict[str | None, list[dict[str, Any]]] = {}
    for s in steps:
        if s.get("action") != "refuse":
            node = s.get("node")
            nodes.setdefault(node if isinstance(node, str) else None, []).append(s)
    error = raw.get("plan_error")
    return {
        "platform": raw.get("platform"),
        "refusals": refusals,
        "nodes": list(nodes.items()),
        # A forget's plan: why the teardown it leaves could not be planned (core's words).
        "error": error if isinstance(error, str) and error else None,
    }


def _shown(argv: list[str]) -> str:
    return shlex.join(argv)


def _prepare(request: Request, ctx: LabContext, lab: Lab, form: Mapping[str, str]) -> Prepared:
    """``prepare`` for the form. A build or discover of a pair the lab's files make no
    pipeline of (the guide's first command on a lab Add Lab just made) is asked of core:
    ``lab status`` is read now, and the command is prepared only when core reports exactly
    that pipeline (``core_refuses``). Studio derives no pairing of its own."""
    files, view = _lab_files(ctx, lab)
    action, accept = form.get("action", ""), form.get("accept") == "1"
    try:
        return prepare(action, form, lab, ctx.desc, files, view, accept=accept)
    except NotLocalPipeline as exc:
        status = core_lab_status(ctx, lab, prefix=request.app.state.lab_command)
        if isinstance(status, GuideFailure):
            raise ActionError(f"{exc}; {status.command} failed: {status.message}") from exc
        refused = core_refuses(status, exc.action, exc.fabric, exc.site)
        if refused is not None:
            raise ActionError(refused) from exc
    return prepare(action, form, lab, ctx.desc, files, view, accept=accept, reported=True)


def _prepare_smoke(
    request: Request, ctx: LabContext, lab: Lab, form: Mapping[str, str]
) -> Prepared:
    """A Smoke Test of the fit ``form`` names (``fabric``, ``site``, ``workload``): ``lab
    status`` is read now, and the fit's ``smoke_argv`` is run verbatim only when core says it
    is ready. ``SmokeRefused`` otherwise, also when ``lab status`` itself fails."""
    if lab.is_workspace:
        raise SmokeRefused("the Workspace lab has no pipelines to smoke test")
    if lab.problem is not None:
        raise SmokeRefused(lab.problem)
    fabric, site = form.get("fabric", ""), form.get("site", "")
    workload = form.get("workload", "")
    status = core_lab_status(ctx, lab, prefix=request.app.state.lab_command)
    if isinstance(status, GuideFailure):
        raise SmokeRefused(f"{status.command} failed: {status.message}")
    argv = smoke_argv(status, fabric, site, workload)
    label = pipeline_label(ctx.desc, fabric, site)
    return Prepared(
        action="smoke",
        command=smoke_command(argv),
        argv=argv,
        label=label,
        form={"action": "smoke", "fabric": fabric, "site": site, "workload": workload},
        smoke_preset=smoke_preset(status, fabric, site, workload),
    )


def _prepare_lab_command(
    request: Request, ctx: LabContext, lab: Lab, form: Mapping[str, str]
) -> Prepared:
    """``lab-init`` (form ``type``) or ``remove`` (form ``path``): ``lab status`` is read now
    and the action refused unless it fits what core reports (for ``lab-init``, core's own
    ``init_blockers`` lines). Core refuses the same cases again; this check only gives the
    dialog its message. The command's effect is the description's. ``ActionError``
    otherwise."""
    action = form.get("action", "")
    if lab.is_workspace:
        raise ActionError("the Workspace lab has no lab type to set")
    if lab.problem is not None:
        raise ActionError(lab.problem)
    status = core_lab_status(ctx, lab, prefix=request.app.state.lab_command)
    if isinstance(status, GuideFailure):
        raise ActionError(f"{status.command} failed: {status.message}")
    unpaired = [
        u["path"]
        for u in status.get("unpaired") or []
        if isinstance(u, dict) and u.get("kind") in UNUSED_KINDS and isinstance(u.get("path"), str)
    ]
    if action == "lab-init":
        if blockers := init_blockers(status):
            raise ActionError("; ".join(blockers))
        value = form.get("type", "")
        key, argv = "init", lab_command_argv(ctx.desc, "init", lab, {"type": value})
        label, vals = value, {"action": action, "type": value}
    else:
        path = form.get("path", "")
        if path not in unpaired:
            raise ActionError(f"{path or 'that path'} is not one of the lab's unused files")
        key, argv = "remove", lab_command_argv(ctx.desc, "remove", lab, {"path": path})
        label, vals = path, {"action": action, "path": path}
    return Prepared(
        action=action,
        command=Command(
            argv=tuple(argv),
            effect=ctx.desc.lab_commands[key].effect,
            placeholders={},
            needs_acceptance=None,
            plan=None,
        ),
        argv=argv,
        label=label,
        form=vals,
    )


def _prepare_for(request: Request, ctx: LabContext, lab: Lab, form: Mapping[str, str]) -> Prepared:
    action = form.get("action")
    if action == "smoke":
        return _prepare_smoke(request, ctx, lab, form)
    if action in ("lab-init", "remove"):
        return _prepare_lab_command(request, ctx, lab, form)
    return _prepare(request, ctx, lab, form)


def _dialog(request: Request, lab: Lab, status: int = 200, **context: Any) -> HTMLResponse:
    return render(
        request,
        "_command_dialog.html",
        {"lab": lab, "error": None, "prepared": None, "titles": ACTION_TITLES, **context},
        status=status,
    )


def _command_refused(ctx: LabContext, form: Mapping[str, str]) -> str | None:
    """Why this request may not confirm or run the form's action (its permission, by
    lab.actions.permission_for; a preview, which these routes refuse anyway, as Build), else
    None."""
    return ctx.access.why_not(permission_for(form.get("action", "")) or RUN_COMMANDS)


def _confirm(request: Request, lab_id: str, form: Mapping[str, str]) -> Response:
    ctx = lab_context(request)
    if (refused := _command_refused(ctx, form)) is not None:
        return error_response(request, 403, refused)
    lab = _find_lab(ctx, lab_id)
    if form.get("action") == "preview":
        return _dialog(request, lab, 400, error=PREVIEW_ONLY)
    running = next((r for r in lab_runner(request.app).active() if r.lab_id == lab.id), None)
    if running is not None:
        return _dialog(request, lab, 409, error=_busy(lab, running))
    try:
        prepared = _prepare_for(request, ctx, lab, form)
        plan_cmd = plan_argv(prepared, lab, ctx.desc)
    except SmokeRefused as exc:
        return _dialog(request, lab, 409, error=str(exc))
    except (ActionError, ArgvError) as exc:
        return _dialog(request, lab, 400, error=str(exc))
    plan, plan_error = None, None
    if plan_cmd is not None:
        try:
            plan = _plan_view(
                run_json(
                    plan_cmd,
                    cwd=ctx.workspace,
                    prefix=request.app.state.lab_command,
                    timeout_s=PLAN_TIMEOUT_S,
                )
            )
        except CommandError as exc:
            plan_error = str(exc.args[0] if exc.args else exc)
    p = prepared.pipeline
    deployed_kind = ctx.desc.kind(DEPLOYED)
    target = path_for(deployed_kind, {"fabric": p.fabric, "site": p.site}) if p else None
    discovered = path_for(ctx.desc.kind(DISCOVERED), {"site": p.site}) if p else None
    return _dialog(
        request,
        lab,
        prepared=prepared,
        run_vals={**prepared.form, "confirmed": confirm_token(prepared.argv)},
        argv=_shown(prepared.argv),
        user_fields=[prepared.command.placeholders[n] for n in user_placeholders(prepared.command)],
        plan=plan,
        plan_error=plan_error,
        deployed_target=target,
        discovered_target=discovered,
    )


def _output(
    request: Request,
    ctx: LabContext,
    lab: Lab,
    run: Run | None,
    *,
    started: bool = False,
    error: str | None = None,
    status: int = 200,
) -> HTMLResponse:
    """The content of ``#command-output``: the task panel of ``run`` (or, after a restart,
    of the lab's last logged run), drawn from ``command_task`` at position 0, and at its end
    the acceptance step when it stopped on a warning it may accept.

    task.js updates a running panel in place and, when the run ends, fetches this again into
    ``#command-output``; the panel's ``data-done-event`` then refreshes the page's pipelines
    (``lab-changed``), as the reply to a run that has just ``started`` does with
    ``HX-Trigger`` (its buttons disable). A page load never triggers one, so it cannot loop."""
    restored = None if run is not None else lab_runner(request.app).last_logged(lab.id)
    shown: Run | LoggedRun | None = run or restored
    stored = request.app.state.lab_forms.get(lab.id)
    form = stored[1] if stored is not None and stored[0] is run else {}
    acceptance = None
    # Ended, not "has an exit code": a run whose exit status was lost has ended too.
    if run is not None and run.ended and form:
        cmd = command_for(ctx.desc, run.action, form.get("kind"))
        if cmd is not None and form.get("accept") != "1":
            if needs_acceptance(run, cmd) and cmd.needs_acceptance is not None:
                accepted = [*run.argv, *cmd.needs_acceptance.add_argv]
                vals = {**form, "accept": "1", "confirmed": confirm_token(accepted)}
                # R-F2-3: "Deploy leaf@s1 Anyway", under the warning's own last line.
                acceptance = {
                    "vals": vals,
                    "effect": cmd.effect,
                    "label": f"{command_title(run.action, run.label)} Anyway",
                    "title": run.activity(),
                }
    response = render(
        request,
        "_command_output.html",
        {
            "lab": lab,
            "task": command_task(ctx, lab, shown, 0) if shown else None,
            "task_action": shown.action if shown is not None else None,
            "argv": _shown(shown.argv) if shown is not None and shown.argv else "",
            "acceptance": acceptance,
            "namespace_changed": shown is not None
            and stopped_by_namespace_change(shown, ctx.desc.plugin_namespace_changed_exit),
            "restored": restored is not None,
            "error": error,
            # A finished Create's file, which the panel's Edit opens.
            "made": _made(ctx, lab, run, form),
        },
        status=status,
    )
    if started:
        response.headers["HX-Trigger"] = "lab-changed"
    return response


def command_title(action: str | None, label: str | None) -> str:
    """A command as its confirmation names it: the action and what it acts on ("Deploy
    clos@s1"), or the action alone when that is not known (a log with no record of it)."""
    title = ACTION_TITLES.get(action or "", (action or "command").capitalize())
    return f"{title} {label}" if label else title


TRIMMED = TRIMMED_LINE + "\n"
"""The line a poll's output starts with when its position was dropped from the buffer."""
UNFINISHED = "did not finish while the studio ran"


def _ending(
    returncode: int | None, namespace_exit: int | None = None
) -> tuple[TaskState, str | None]:
    """An ended command's state and reason: exit 0 finished, else failed with its exit code,
    or the signal that killed it. ``namespace_exit`` is the code the description publishes
    for a plugin namespace change, which gets its own reason (R4)."""
    if returncode is None:  # its watcher failed before the process reported one
        return "failed", "the command's exit status was lost"
    if returncode == 0:
        return "finished", None
    if returncode < 0:
        with contextlib.suppress(ValueError):
            return "failed", f"killed by {signal.Signals(-returncode).name}"
    if returncode == namespace_exit:
        return "failed", NAMESPACE_CHANGED_REASON
    return "failed", f"exit {returncode}"


def _effect_icon(ctx: LabContext, action: str | None) -> str:
    """The icon of the effect of the command ``action`` runs (a scaffold writes a file)."""
    cmd = command_for(ctx.desc, action) if action else None
    if cmd is not None:
        return EFFECTS[cmd.effect][0]
    return EFFECTS["local" if action in ("scaffold", "lab-init", "remove") else "changes-lab"][0]


def command_task(ctx: LabContext, lab: Lab, run: Run | LoggedRun, after: int = 0) -> TaskView:
    """A lab's command (running, or the last one, maybe from its log after a restart) as its
    task panel draws it: ``command_view`` titled by ``command_title`` (the run's ``label``:
    what it acts on, kept in its record across a restart). Its progress URL names the run, so
    a poll left over from an earlier run is refused rather than read at this run's
    positions."""
    return command_view(
        run,
        after,
        id=f"command-{lab.id}",
        title=command_title(run.action, run.label),
        icon=_effect_icon(ctx, run.action),
        progress_url=f"/partials/labs/{lab.id}/run/progress?run={quote(run.id, safe='')}",
        final_url=f"/partials/labs/{lab.id}/run",
        namespace_exit=ctx.desc.plugin_namespace_changed_exit,
    )


def command_view(
    run: Run | LoggedRun,
    after: int,
    *,
    id: str,
    title: str,
    icon: str,
    progress_url: str,
    final_url: str | None,
    namespace_exit: int | None = None,
) -> TaskView:
    """A command (running, or from its log after a restart) as its task panel draws it
    (ui-refinement.md#command-progress): indeterminate, its step line the last output line,
    its output well what follows ``after`` (absolute byte positions in the run's output,
    ``Run.output_since``), kept live to the run buffer's size."""
    started_at: float | None = None
    duration: float | None = None
    if isinstance(run, Run):
        started_at = run.started_at
        # Done exactly when the run has ended and released its lab. Asked before the output
        # is read: a run that ends after it is still running here, so the poll that says
        # done has read the output to its end.
        if not run.ended:
            state: TaskState = "running"
            reason = None
        else:
            state, reason = _ending(run.returncode, namespace_exit)
            if run.ended_at is not None:
                duration = max(0.0, run.ended_at - run.started_at)
    elif run.returncode is None:
        state, reason = "unfinished", UNFINISHED
    else:
        state, reason = _ending(run.returncode, namespace_exit)
    text, position, trimmed = run.output_since(after)
    if trimmed:
        # The text the client has may end inside a line: the marker starts its own.
        text = ("\n" if after > 0 else "") + TRIMMED + text
    return TaskView(
        id=id,
        title=title,
        icon=icon,
        state=state,
        started_at=started_at,
        duration=duration,
        steps=None,
        activity=run.activity(),
        queue_ahead=None,
        reason=reason,
        progress_url=progress_url,
        final_url=final_url,
        detail=text,
        position=position,
        now=time.time(),
        trimmed=trimmed,
        output_cap=MAX_BUFFER,
        started=True,  # a lab command is never queued: it ran, if only for a moment
    )


def _position(raw: str) -> int:
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def _busy(lab: Lab, running: Run) -> str:
    return (
        f"{lab.name} is already running {running.action} "
        f"(fabricgym {_shown(running.argv)}); wait for it to finish"
    )


def _refused_name(
    request: Request, ctx: LabContext, lab: Lab, exc: NameRefused, typed: str
) -> HTMLResponse:
    """A scaffold name refused, answered to htmx (ui-refinement.md#lab-page): its Create row
    drawn again with the error under the name and the typed name kept, retargeted onto the
    row, so the output panel is untouched. A 400, which htmx swaps (base.html's
    responseHandling); app.js puts focus back in the field."""
    running = next((r for r in lab_runner(request.app).active() if r.lab_id == lab.id), None)
    refused = {"kind": exc.kind, "part": exc.part, "value": typed, "error": str(exc)}
    response = render(
        request,
        "_create.html",
        {"ctx": ctx, "lab": lab, "running": running, "refused": refused},
        status=400,
    )
    response.headers.update(
        {"HX-Retarget": f"#create-kind-{exc.kind.kind}", "HX-Reswap": "outerHTML"}
    )
    return response


def _run(request: Request, lab_id: str, form: Mapping[str, str]) -> Response:
    ctx = lab_context(request)
    if (refused := _command_refused(ctx, form)) is not None:
        return error_response(request, 403, refused)
    lab = _find_lab(ctx, lab_id)
    runner = lab_runner(request.app)
    if form.get("action") == "preview":
        return _output(request, ctx, lab, runner.get(lab.id), error=PREVIEW_ONLY, status=400)
    try:
        prepared = _prepare_for(request, ctx, lab, form)
    except SmokeRefused as exc:
        # Core no longer says the fit is ready: nothing runs, and the dialog says why.
        response = _dialog(request, lab, 409, error=str(exc))
        response.headers.update({"HX-Retarget": "#command-dialog", "HX-Reswap": "innerHTML"})
        return response
    except NameRefused as exc:
        if "hx-request" in request.headers:
            return _refused_name(request, ctx, lab, exc, form.get("name", ""))
        return _output(request, ctx, lab, runner.get(lab.id), error=str(exc), status=400)
    except (ActionError, ArgvError) as exc:
        return _output(request, ctx, lab, runner.get(lab.id), error=str(exc), status=400)
    if not runs_at_once(prepared.action, prepared.command):
        token = form.get("confirmed", "")
        if not token:
            return _output(
                request,
                ctx,
                lab,
                runner.get(lab.id),
                error=f"{prepared.action} runs only from its confirmation; confirm it first",
                status=400,
            )
        if not hmac.compare_digest(token, confirm_token(prepared.argv)):
            return _output(request, ctx, lab, runner.get(lab.id), error=CHANGED, status=409)
    # A scaffold acts on the file it names; the others on their pipeline or deployed file.
    label = prepared.form.get("name") if prepared.action == "scaffold" else prepared.label
    try:
        run = runner.start(lab.id, prepared.action, prepared.argv, cwd=ctx.workspace, label=label)
    except BusyError as exc:
        return _output(request, ctx, lab, exc.running, error=_busy(lab, exc.running), status=409)
    request.app.state.lab_forms[lab.id] = (run, prepared.form)
    return _output(request, ctx, lab, run, started=True)


def _preview_dialog(
    request: Request,
    ctx: LabContext,
    lab: Lab,
    status: int = 200,
    *,
    preview: Preview | None = None,
    error: str | None = None,
    note: str | None = None,
    retarget: bool = False,
) -> HTMLResponse:
    """The preview dialog (``_preview_dialog.html``): ``preview`` with ``note`` above it, or
    ``error`` in its place. Accept is offered on an editable studio when there is a preview,
    no error and a change to save. ``retarget``: an Accept's answer other than the run goes
    to the dialog, not to ``#command-output``, where Accept's form puts a started Build."""
    response = render(
        request,
        "_preview_dialog.html",
        {
            "lab": lab,
            "preview": preview,
            "error": error,
            "note": note,
            "adopted": preview is not None and preview.status == "adopted",
            "can_accept": ctx.access.can(RUN_COMMANDS)
            and error is None
            and preview is not None
            and preview.disk != preview.rebuilt,
            "status_text": STATUS_TEXT,
            "no_changes": NO_CHANGES,
            "going_stale": GOING_STALE,
            "adopted_warning": ADOPTED_WARNING,
            "adopted_button": ADOPTED_BUTTON,
            "adopted_refused": ADOPTED_REFUSED,
            "editor_base": EDITOR_BASE,
        },
        status=status,
    )
    if retarget:
        response.headers.update({"HX-Retarget": "#command-dialog", "HX-Reswap": "innerHTML"})
    return response


def _why(exc: Exception) -> str:
    return str(exc.args[0] if exc.args else exc)


def _take_preview(
    request: Request, ctx: LabContext, lab: Lab, form: Mapping[str, str]
) -> tuple[Preview, str | None, list[LabFile], LabView]:
    """The preview of the pipeline ``form`` names, with its status from the out-of-date check,
    and why the check cannot say whether its bound file is adopted: the check failed, or it
    ran and no row answers for the file. None when it answered, or when the description has
    no check at all, then the files and view it was taken from. Raises as ``take_preview`` does."""
    files, view = _lab_files(ctx, lab)
    named = {"fabric": form.get("fabric", ""), "site": form.get("site", "")}
    rows, failure = lab_check(request, ctx, lab)
    pipeline = next(
        (p for p in view.pipelines if (p.fabric, p.site) == tuple(named.values())), None
    )
    row = row_for(pipeline, rows) if pipeline is not None and rows is not None else None
    preview = take_preview(
        named,
        lab,
        ctx.desc,
        files,
        view,
        cwd=ctx.workspace,
        prefix=request.app.state.lab_command,
        row=row,
    )
    if failure is not None:
        return (
            preview,
            f"the out-of-date check failed, so Accept cannot run: {failure}",
            files,
            view,
        )
    if rows is not None and (row is None or not isinstance(row.get("status"), str)):
        return preview, NO_VERDICT, files, view
    return preview, None, files, view


def _preview(request: Request, lab_id: str, form: Mapping[str, str]) -> Response:
    """A bound file's rebuild preview. It only reads, so a read-only studio shows it too (with
    no Accept), and it runs while another command runs in the lab."""
    ctx = lab_context(request)
    lab = _find_lab(ctx, lab_id)
    if command_for(ctx.desc, "preview") is None:
        return _preview_dialog(request, ctx, lab, 404, error=NO_PREVIEW)
    try:
        preview, _unknown, _files, _view = _take_preview(request, ctx, lab, form)
    except (ActionError, ArgvError) as exc:
        return _preview_dialog(request, ctx, lab, 400, error=str(exc))
    except (CommandError, OSError) as exc:
        return _preview_dialog(request, ctx, lab, error=_why(exc))
    return _preview_dialog(request, ctx, lab, preview=preview)


def _accept(request: Request, lab_id: str, form: Mapping[str, str]) -> Response:
    """Accept a preview: take it again and run Build, exactly as ``_run`` does, only when the
    fingerprint posted is still that of both texts, and, for an adopted bound file, only with
    the acknowledgement ``drop_adopted=1``. Otherwise nothing runs: 409 with the dialog drawn
    again, the new preview and a note, or the error."""
    ctx = lab_context(request)
    if (refused := ctx.access.why_not(RUN_COMMANDS)) is not None:
        return error_response(request, 403, refused)
    lab = _find_lab(ctx, lab_id)

    def refuse(status: int, **context: Any) -> HTMLResponse:
        return _preview_dialog(request, ctx, lab, status, retarget=True, **context)

    if command_for(ctx.desc, "preview") is None:
        return refuse(404, error=NO_PREVIEW)
    runner = lab_runner(request.app)
    running = next((r for r in runner.active() if r.lab_id == lab.id), None)
    if running is not None:
        return refuse(409, error=_busy(lab, running))
    try:
        preview, unknown, files, view = _take_preview(request, ctx, lab, form)
    except (ActionError, ArgvError, CommandError, OSError) as exc:
        return refuse(409, error=_why(exc))
    given = form.get("fingerprint", "").encode()
    if not hmac.compare_digest(given, preview.fingerprint.encode()):
        return refuse(409, preview=preview, note=PREVIEW_CHANGED)
    if unknown is not None:
        # The check is what tells an adopted file (core's), so without its verdict on this
        # file Accept cannot know whether saving drops adopted L3 data, and refuses rather
        # than guess. Only a description with no check at all proceeds without one.
        return refuse(409, error=unknown)
    if preview.status == "adopted" and form.get("drop_adopted") != "1":
        return refuse(409, preview=preview, note=ADOPTED_REFUSED)
    named = {"fabric": preview.pipeline.fabric, "site": preview.pipeline.site}
    try:
        prepared = prepare("build", named, lab, ctx.desc, files, view)
    except (ActionError, ArgvError) as exc:
        return refuse(409, error=str(exc))
    try:
        run = runner.start(lab.id, "build", prepared.argv, cwd=ctx.workspace, label=prepared.label)
    except BusyError as exc:
        return refuse(409, error=_busy(lab, exc.running))
    request.app.state.lab_forms[lab.id] = (run, prepared.form)
    return _output(request, ctx, lab, run, started=True)


def _move_no_clobber(src: Path, dst: Path) -> None:
    """Move ``src`` to ``dst``, refusing (FileExistsError) if ``dst`` exists, even by a race."""
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError:  # another filesystem, or no hard links: copy into a file that must be new
        with src.open("rb") as fin, dst.open("xb") as fout:
            shutil.copyfileobj(fin, fout)
        shutil.copystat(src, dst)
    src.unlink()


def _move(request: Request, lab_id: str, path: str) -> Response:
    """Move one of the lab's authored files to the Workspace lab, at the same relative path.

    Posted by htmx (ui-refinement.md#other-waits), the answer is in place: a toast and
    "lab-changed", which redraws the lab's page, or the refusal as a danger banner where the
    form puts its answer. Posted plainly, it redirects to the lab's page, or the refusal is
    an error page, as before."""
    in_place = "hx-request" in request.headers

    def refuse(status: int, detail: str) -> Response:
        return error_response(request, status, detail, in_place=in_place)

    ctx = lab_context(request)
    if (refused := ctx.access.why_not(MANAGE_LABS)) is not None:
        return refuse(403, refused)
    try:
        lab = _find_lab(ctx, lab_id)
    except HTTPException as exc:  # a lab removed since the page was drawn
        return refuse(exc.status_code, str(exc.detail))
    if lab.is_workspace:
        return refuse(400, "the file is already in the Workspace lab")
    workspace_lab = next((w for w in ctx.labs if w.is_workspace), None)
    if workspace_lab is None:
        return refuse(400, "there is no Workspace lab to move to")
    refusal = f"{path} is not a file of this lab that can be moved"
    try:
        src = access.resolve_writable(lab.fabric_dir / path, ctx.labs, ctx.workspace, ctx.desc, [])
    except access.AccessError:
        return refuse(403, refusal)
    base = Path(os.path.realpath(lab.fabric_dir))
    if not src.is_relative_to(base) or not src.is_file():
        return refuse(403, refusal)
    rel = src.relative_to(base).as_posix()
    hit = ctx.desc.classify(rel)
    if hit is None or not hit[0].shared:
        return refuse(403, refusal)
    try:
        dst = access.resolve_writable(
            workspace_lab.fabric_dir / rel, ctx.labs, ctx.workspace, ctx.desc, []
        )
    except access.AccessError:
        return refuse(403, f"{rel} cannot be written in the Workspace lab")
    if os.path.lexists(dst):
        return refuse(409, f"the Workspace lab already has {rel}")
    if draft_path(src).exists():
        return refuse(409, f"{rel} has an unsaved draft; save or discard it first")
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        _move_no_clobber(src, dst)
    except FileExistsError:
        return refuse(409, f"the Workspace lab already has {rel}")
    if not in_place:
        return RedirectResponse(f"/labs/{lab.id}", status_code=303)
    toast = toast_header("success", f"Moved {rel} to the Workspace lab", also=("lab-changed",))
    return Response(status_code=200, headers=toast)


def _status(request: Request, lab_id: str) -> HTMLResponse:
    """The status partial (_lab_status.html): the header's summary, which is the Labs
    list's cell for the lab (``early_status``, else ``summary_cell``: one precedence), and
    each pipeline's marks."""
    ctx = lab_context(request)
    lab = _find_lab(ctx, lab_id)
    context: dict[str, Any] = {"lab": lab, "summary": None, "statuses": [], "no_check": None}
    if lab.problem is not None:
        return render(request, "_lab_status.html", context)
    rows, failure = lab_check(request, ctx, lab)
    statuses, stale = lab_statuses(ctx.desc, lab, rows, failure is not None)
    running = next((r for r in lab_runner(request.app).active() if r.lab_id == lab.id), None)
    context.update(
        summary=early_status(lab, running) or summary_cell(lab, statuses, stale, rows, failure),
        statuses=statuses,
        **_build_slots(request, ctx, lab, statuses),
        # The installation description has no out-of-date check: the pipelines' badges end
        # (a deployed file can still be stale), and the note under the heading says why.
        no_check=NO_CHECK if rows is None and failure is None else None,
    )
    return render(request, "_lab_status.html", context)


def _guide(request: Request, lab_id: str, pick: tuple[str, str] | None = None) -> HTMLResponse:
    """The guide partial (_lab_guide.html): core's ``lab status``
    drawn as each pipeline's step list and map, and the header's rollup, out of band. A
    pipeline the page charts gets its guide in its card's slot (``slot_id``); one the page
    does not chart yet (no bound file) is drawn in the partial's own place, #lab-guide. When
    ``lab status`` fails the chart stays as it is and a warning names the command (#guide-errors).
    ``pick`` is First Test's pick, ``(fabric@site, workload)``, from the query: held by the
    page, never stored (decision 8 of #guide-decisions)."""
    ctx = lab_context(request)
    lab = _find_lab(ctx, lab_id)
    context: dict[str, Any] = {
        "ctx": ctx,
        "lab": lab,
        "guide": None,
        "failure": None,
        "types": [],
        "types_failure": None,
    }
    if lab.problem is not None or lab.is_workspace:
        return render(request, "_lab_guide.html", context)
    status = core_lab_status(ctx, lab, prefix=request.app.state.lab_command)
    files, view = _lab_files(ctx, lab)
    pipeline_row, to_create = _create_offers(ctx.desc, lab, files, view)
    # A description without lab_commands.init (or .remove) draws no lab-type cards (or no
    # Remove): the page is as it was before those commands.
    context.update(
        pipeline_row=pipeline_row,
        to_create=to_create,
        may_init="init" in ctx.desc.lab_commands,
        remove_cmd=ctx.desc.lab_commands.get("remove"),
    )
    running = next((r for r in lab_runner(request.app).active() if r.lab_id == lab.id), None)
    keys: list[ButtonKey] = []
    if isinstance(status, GuideFailure):
        context["failure"] = status
    else:
        workspace = next((w for w in ctx.labs if w.is_workspace and w.problem is None), None)
        guide = guide_view(status, ctx.desc, lab, workspace=workspace, pick=pick)
        context["guide"] = guide
        if (
            guide.no_lab_type is not None
            and context["may_init"]
            and ctx.access.can(permission_for("lab-init") or RUN_COMMANDS)
        ):
            # The lab-type cards: core's choices, run only here (a typed lab never asks).
            choices = core_lab_choices(ctx, lab, prefix=request.app.state.lab_command)
            if isinstance(choices, GuideFailure):
                context["types_failure"] = choices
            else:
                context["types"] = type_cards(choices)
        for pg in guide.pipelines:
            # Every button drawn, once each (a step's Create is not drawn at its node too).
            keys += [s.button for s in pg.steps if s.button]
            keys += [n.create for n in pg.needs if n.create and n.create != pg.step_create]
    context.update(
        slots={slot_id(p.fabric, p.site) for p in view.pipelines},
        # The Pipelines heading counts the pipelines the guide draws as cards of their own
        # too, and the empty state (drawn when the page charts none) gives way to them.
        charted=len(view.pipelines),
        commands={a: command_for(ctx.desc, a) for a in ("build", "discover", "deploy")},
        smoke_cmd=smoke_command(()),
        scaffold_effects={
            k.kind: k.scaffold.effect for k, _ in scaffold_kinds(ctx.desc) if k.scaffold
        },
        runs_at_once=runs_at_once,
        running=running,
        busy_key=running_key(running, keys),
    )
    return render(request, "_lab_guide.html", context)


async def _form(request: Request) -> dict[str, str]:
    data = await request.form()
    return {k: v for k, v in data.items() if isinstance(v, str)}


def register(app: FastAPI) -> None:
    app.state.lab_hooks = None
    # lab id -> (the run a page started, the form it was built from), for the acceptance step.
    app.state.lab_forms = {}

    @app.get("/labs/{lab_id}", response_class=HTMLResponse)
    def lab_page(request: Request, lab_id: str) -> HTMLResponse:
        ctx = lab_context(request)
        lab = _find_lab(ctx, lab_id)
        return render(request, "lab.html", _lab_page(request, ctx, lab))

    @app.get("/partials/labs/{lab_id}/status", response_class=HTMLResponse)
    def lab_status(request: Request, lab_id: str) -> HTMLResponse:
        return _status(request, lab_id)

    @app.get("/partials/labs/{lab_id}/guide", response_class=HTMLResponse)
    def lab_guide(
        request: Request, lab_id: str, pipeline: str = "", pick: str = ""
    ) -> HTMLResponse:
        return _guide(request, lab_id, (pipeline, pick) if pipeline and pick else None)

    @app.post("/labs/{lab_id}/confirm", response_model=None)
    async def confirm(request: Request, lab_id: str) -> Response:
        form = await _form(request)
        response: Response = await run_in_threadpool(_confirm, request, lab_id, form)
        return response

    @app.post("/labs/{lab_id}/run", response_model=None)
    async def run(request: Request, lab_id: str) -> Response:
        form = await _form(request)
        response: Response = await run_in_threadpool(_run, request, lab_id, form)
        return response

    @app.get("/partials/labs/{lab_id}/preview", response_model=None)
    def preview(request: Request, lab_id: str, fabric: str = "", site: str = "") -> Response:
        return _preview(request, lab_id, {"fabric": fabric, "site": site})

    @app.post("/labs/{lab_id}/accept", response_model=None)
    async def accept(request: Request, lab_id: str) -> Response:
        form = await _form(request)
        response: Response = await run_in_threadpool(_accept, request, lab_id, form)
        return response

    @app.get("/partials/labs/{lab_id}/run", response_class=HTMLResponse)
    def run_output(request: Request, lab_id: str) -> HTMLResponse:
        ctx = lab_context(request)
        lab = _find_lab(ctx, lab_id)
        current = lab_runner(request.app).get(lab.id)
        return _output(request, ctx, lab, current)

    @app.get("/partials/labs/{lab_id}/run/progress", response_model=None)
    def run_progress(
        request: Request, lab_id: str, after: str = "", run: str = ""
    ) -> dict | Response:
        """The progress document of the lab's command panel (tasks.py ``task_json``): its
        running or last command, the output after position ``after``, and ``run``, its id.
        It only reads: a command starts from ``/run``, never from here. 404 when the lab
        has no command; 409 when ``run`` names another run than the lab's current one (a
        newer run started), and task.js then redraws the panel from its final URL."""
        ctx = lab_context(request)
        lab = _find_lab(ctx, lab_id)
        runner = lab_runner(request.app)
        current: Run | LoggedRun | None = runner.get(lab.id) or runner.last_logged(lab.id)
        if current is None:
            raise HTTPException(404, f"no command has run in {lab.name}")
        if run and run != current.id:
            return Response(status_code=409)
        doc = task_json(command_task(ctx, lab, current, _position(after)), request)
        return {**doc, "run": current.id}

    @app.post("/labs/{lab_id}/move", response_model=None)
    def move(request: Request, lab_id: str, path: str = Form("")) -> Response:
        return _move(request, lab_id, path)
