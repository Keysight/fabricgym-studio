"""``GET /design``: every component macro (templates/_ui.html) drawn with fixed sample
data, to check them in both themes by eye (docs/designs/design-language.md#components).

Not linked from the top bar; the theme switch on the page shows the other theme."""

from __future__ import annotations

import asyncio
import dataclasses
import math
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from fabricgym_studio.feedback import toast_header
from fabricgym_studio.lab.actions import runs_at_once
from fabricgym_studio.lab.description import Command, Kind
from fabricgym_studio.lab.effects import EFFECTS
from fabricgym_studio.lab.labs import Lab
from fabricgym_studio.lab.pipelines import DeployedLink, LabFile, Pipeline
from fabricgym_studio.lab_page_routes import NO_SPEC
from fabricgym_studio.lab_routes import (
    ACTION_TITLES,
    NO_CHECK,
    STALE_BOUND,
    STALE_DEPLOYED,
    early_status,
    stage_note_id,
    status_id,
)
from fabricgym_studio.routes import _sql_task
from fabricgym_studio.security import NOT_LOOPBACK, PERMISSIONS, Access
from fabricgym_studio.tasks import (
    TRIMMED_LINE,
    Steps,
    TaskState,
    TaskView,
    format_duration,
    task_json,
)
from fabricgym_studio.ui import BADGES

VARIANTS = ("primary", "secondary", "quiet", "danger")
TONES = ("info", "success", "warning", "danger")

BADGE_SAMPLES: list[tuple[str, str]] = [key for key, badge in BADGES.items() if badge]
"""Every (kind, state) the mapping draws, in its order."""

BADGE_GROUPS: dict[str, list[str]] = {}
"""The same, grouped by kind (as design-language.md#status tables them): kind -> states."""
for _kind, _state in BADGE_SAMPLES:
    BADGE_GROUPS.setdefault(_kind, []).append(_state)

UNKNOWN_STATE = ("run", "paused")
"""A state the mapping does not know: drawn neutral with its own text."""

REASON_SAMPLE = ("task", "failed", "exit 2")

SKELETON_SHAPES = ("text", "badge", "chart", "rows")

WELL_SAMPLE = """$ fabricgym deploy --lab demo
Deploying site-a to 4 switches
  leaf-1  ok
  leaf-2  ok"""

LONG_SAMPLE = "20261110-0930-throughput-sweep-leaf-spine-400g-step-300"
"""A run id longer than a chip: drawn truncated, its full text in a tip."""

TAB_ITEMS = [
    ("overview", "Overview", "/design"),
    ("files", "Files", "/design"),
    ("reports", "Reports", "/design"),
]

TABLE_ROWS: list[tuple[str, str, str, int]] = [
    ("20261110-0930-demo", "live", "3 min 05 s", 1024),
    ("20261109-1712-sweep", "finished", "1 h 12 min", 96),
    ("20261109-1640-sweep", "incomplete", "8 min 15 s", 7),
    ("20261108-1100-smoke", "finished", "42 s", 0),
]
"""(run id, run state, duration, flows): a numeric column and a state column. Durations
read as people say them (design-language.md#words)."""

FORCED_STATES: list[tuple[str, dict[str, str]]] = [
    ("Rest", {}),
    ("Hover", {"class": "is-hover"}),
    ("Pressed", {"class": "is-hover is-pressed"}),
    ("Focus", {"class": "is-focus"}),
]
"""A state the pointer or keyboard reaches, and the classes that draw it at rest (the
component's own state rules match them, static/app.css). Pressed is hover too, as a real
press is: a pressed overlay is layered on the hover look."""


REPORT_TITLES = (
    "Overview", "Throughput", "Latency", "Link Utilisation",
    "Queue Depth", "Drops", "PFC Pauses", "Summary",
)  # fmt: skip
"""The fake task's eight steps."""

SLOW_CAP_MS = 3000
"""The longest the gallery's slow request waits: enough to show the page progress line, too
short for a loop of requests to tie the studio up."""

TOAST_SAMPLES = {
    "success": "Lab added",
    "info": "Moved to Workspace",
    "warning": "Copied 2 of 3 files",
}
"""Each toast tone's demonstration text."""

FAKE_SECONDS = 20.0
FAKE_LINE_EVERY = 0.2


def _fake_output(elapsed: float) -> str:
    """Every line the fake task has printed ``elapsed`` seconds in: one each 200 ms,
    each naming the step it belongs to, so the output grows as the task runs."""
    lines = int(min(elapsed, FAKE_SECONDS) / FAKE_LINE_EVERY + 1e-9)
    per_step = FAKE_SECONDS / len(REPORT_TITLES)
    out = []
    for n in range(1, lines + 1):
        at = n * FAKE_LINE_EVERY
        title = REPORT_TITLES[min(int(at / per_step - 1e-9), len(REPORT_TITLES) - 1)]
        out.append(f"{at:5.1f} s  {title.lower()}: line {n} of {title}\n")
    return "".join(out)


def fake_task(
    start: float,
    now: float,
    after: int = 0,
    steps: bool = True,
    fail: float | None = None,
    cap: int | None = None,
) -> TaskView:
    """The gallery's live task (GET /design/fake-task): 20 s of eight steps, a line of
    output every 200 ms, then finished. Stateless: it is worked out from ``start`` (in the
    URL), the time ``now`` and the output position ``after`` the poll already has, so the
    tests pass their own times. Without ``steps`` it is indeterminate, its step line the
    last line printed, as a lab command's is. With ``fail`` it fails that many seconds in,
    with "exit 2", its output stopping there. With ``cap`` its well is kept to that many
    characters, as a lab command's is to its run buffer: drawn from position 0 past the cap
    it starts with the trimmed line, and the live well is trimmed by task.js."""
    elapsed = max(0.0, now - start)
    failed = False
    if fail is not None and elapsed >= fail:
        failed, elapsed = True, fail
    finished = not failed and elapsed >= FAKE_SECONDS
    whole = _fake_output(elapsed)
    lines = whole.splitlines()
    per_step = FAKE_SECONDS / len(REPORT_TITLES)
    done = min(len(REPORT_TITLES), math.floor(elapsed / per_step))
    label = REPORT_TITLES[min(done, len(REPORT_TITLES) - 1)]
    query = f"start={start}&steps={int(steps)}" + (f"&fail={fail}" if fail is not None else "")
    query += f"&cap={cap}" if cap is not None else ""
    detail = whole[after:]
    trimmed = False
    if cap is not None and after == 0 and len(whole) > cap:
        trimmed = True
        marker = TRIMMED_LINE + "\n"
        detail = marker + whole[len(whole) - max(0, cap - len(marker)) :]
    state: TaskState = "failed" if failed else "finished" if finished else "running"
    return TaskView(
        id=f"fake-{int(steps)}-{start}",
        title="Rendering Reports · 4 runs" if steps else "Deploy leaf-spine @ lab1",
        icon="chart-column" if steps else EFFECTS["changes-lab"][0],
        state=state,
        started_at=start,
        duration=elapsed if failed else FAKE_SECONDS if finished else None,
        steps=Steps(done, len(REPORT_TITLES), label, unit="Report") if steps else None,
        activity=None if steps else (lines[-1].strip() if lines else None),
        queue_ahead=None,
        reason="exit 2" if failed else None,
        progress_url=f"/design/fake-task?{query}",
        final_url=f"/design/fake-task/panel?{query}",
        detail=detail,
        position=len(whole),
        now=now,
        trimmed=trimmed,
        queue_noun="render",
        output_cap=cap,
    )


def _specimens(now: float) -> list[tuple[str, TaskView, dict]]:
    """The task panel in each state (design-language.md#task-panel), with fixed data:
    (caption, view, the macro's other arguments)."""

    def view(**kw) -> TaskView:
        base: dict = {
            "id": "spec", "title": "Rendering Reports · 4 runs", "icon": "chart-column",
            "state": "running", "started_at": now - 12, "duration": None, "steps": None, "activity": None,
            "queue_ahead": None, "reason": None, "progress_url": None, "final_url": None, "detail": None,
            "position": None, "now": now,
        }  # fmt: skip
        base.update(kw)
        return TaskView(**base)

    deploy = {"title": "Deploy leaf-spine @ lab1", "icon": EFFECTS["changes-lab"][0]}
    return [
        ("Queued", view(state="queued", started_at=None, queue_ahead=2, queue_noun="render"), {}),
        ("Indeterminate", view(**deploy, started_at=now - 42, activity="Configuring BGP on leaf2", detail=WELL_SAMPLE + "\n", position=len(WELL_SAMPLE) + 1), {}),
        ("Determinate", view(steps=Steps(2, 8, "Link Utilisation", unit="Report")), {}),
        ("Finished", view(state="finished", started_at=now - 300, duration=185.0, steps=Steps(8, 8, None, unit="Report")), {}),
        ("Failed", view(**deploy, state="failed", reason="exit 2", started_at=now - 90, duration=64.0, activity="leaf-3  error: BGP session refused", detail=WELL_SAMPLE + "\n  leaf-3  error: BGP session refused\n", position=len(WELL_SAMPLE) + 38), {"retry": True}),
        ("Unfinished", view(**deploy, state="unfinished", reason="did not finish while the studio ran", started_at=now - 4000, duration=4320.0, detail=WELL_SAMPLE + "\n", position=len(WELL_SAMPLE) + 1), {}),
    ]  # fmt: skip


# The Labs pages' components (ui-refinement.md#labs), drawn by their own macros
# (_pipeline.html's stages, _create.html's create_card, _labs_table.html) from these. The
# gallery's specimens are inert: design.html turns htmx off around them, so a command
# button posts nothing. The sample files have flat names: the studio never spells core's lab
# layout (tests/test_public_imports.py), and each stage names what its files are.


def _command(effect: Literal["local", "reads-lab", "changes-lab", "tears-down"]) -> Command:
    return Command(argv=(), effect=effect, placeholders={}, needs_acceptance=None, plan=None)


SAMPLE_COMMANDS: dict[str, Command] = {
    "build": _command("local"),
    "discover": _command("reads-lab"),
    "deploy": _command("changes-lab"),
    "cleanup": _command("tears-down"),
}
"""Each lab command with the effect the shipped description gives it."""


def _sample_kind(name: str, origin: str, scaffold: Command | None = None) -> Kind:
    return Kind(
        kind=name, origin=origin, shared=name == "credentials", schema=None, patterns=(), inputs=(), references=(), choices=(),
        producer=None, preview=None, scaffold=scaffold, teardown=None, forget=None, staleness=None,
        secrets=(),
    )  # fmt: skip


KINDS = {
    name: _sample_kind(name, origin, _command("local") if origin == "authored" else None)
    for name, origin in (
        ("fabric-spec", "authored"),
        ("site", "authored"),
        ("credentials", "authored"),
        ("site-discovered", "generated"),
        ("bound-topology", "generated"),
        ("deployed-topology", "generated"),
    )
}

SAMPLE_SCAFFOLDS = [(KINDS["site"], "site"), (KINDS["fabric-spec"], "fabric")]
"""The Create card's scaffold rows, in the shipped description's order."""

LONG_DEPLOYED = (
    "clos-two-tier-400g-oversubscribed-spine-uplinks-breakout-ports-lossless-roce"
    "-pfc-ecn-tuned-for-collective-traffic@rack-b-deployed.yaml"
)
"""A deployed file whose name is longer than its line: cut, its whole name in a tip."""


def _file(rel: str, kind: str, draft: bool = False, **parts: str) -> LabFile:
    return LabFile(
        rel=rel,
        path=Path("/design/fabric") / rel,
        kind=KINDS[kind],
        parts=parts,
        shipped=False,
        has_draft=draft,
    )


def _pipeline(
    fabric: str,
    site: str,
    *,
    spec: bool = True,
    site_file: bool = True,
    discovered: bool = True,
    bound: bool = True,
    deployed: list[DeployedLink] | None = None,
    shared: bool = True,
    draft: bool = False,
) -> Pipeline:
    label = f"{fabric}@{site}"
    return Pipeline(
        fabric=fabric,
        site=site,
        label=label,
        spec=_file(f"{fabric}.yaml", "fabric-spec", fabric=fabric) if spec else None,
        site_file=_file(f"{site}.yaml", "site", draft, site=site) if site_file else None,
        discovered=(
            _file(f"{site}-discovered.yaml", "site-discovered", site=site) if discovered else None
        ),
        bound=(
            _file(f"{label}.yaml", "bound-topology", fabric=fabric, site=site) if bound else None
        ),
        deployed=deployed if deployed is not None else [],
        shared=[_file("lab-credentials.yaml", "credentials", name="lab")] if shared else [],
    )


def _deployed(
    rel: str, fabric: str, site: str, by: Literal["parts", "hash"] = "parts", stale: bool = False
) -> DeployedLink:
    f = _file(rel, "deployed-topology", fabric=fabric, site=site)
    return DeployedLink(file=f, linked_by=by, stale=stale, destroyed=False)


def _entry(p: Pipeline, status: str = "current", bound_reason: str | None = None) -> dict:
    """A pipeline as lab_page_routes hands it to the stages macro, with the check's answer
    (``status``, and the Bound stage's reason when it is stale) drawn at once. A pipeline
    with no spec file has Build off with its reason (``no_spec``), as on the lab page."""
    vals = {"fabric": p.fabric, "site": p.site, "label": p.label}
    return {
        "p": p,
        "sid": status_id(p),
        "vals": vals,
        "deployed": [
            {"link": d, "label": p.label, "vals": {**vals, "action": "cleanup"}} for d in p.deployed
        ],
        "stale_deployed": any(d.stale for d in p.deployed),
        "no_spec": NO_SPEC if p.spec is None else None,
        "bound_note": stage_note_id(p, "bound"),
        "deployed_note": stage_note_id(p, "deployed"),
        "plugins": [],
        "status": {"state": status},
        "notes": {"bound": bound_reason} if bound_reason else {},
    }


FULL_ACCESS = Access(PERMISSIONS)
READ_ONLY_ACCESS = Access(frozenset(), NOT_LOOPBACK)


def pipeline_specimens() -> list[tuple[str, dict, Access]]:
    """The Pipeline card: (caption, entry, what the request may change)."""
    current = _pipeline(
        "leaf-spine", "lab1",
        deployed=[_deployed("leaf-spine@lab1-deployed.yaml", "leaf-spine", "lab1")],
    )  # fmt: skip
    stale = _pipeline(
        "clos", "rack-b", draft=True,
        deployed=[
            _deployed("clos@rack-b-deployed.yaml", "clos", "rack-b", stale=True),
            _deployed("clos-before-rewire.yaml", "clos", "rack-b", by="hash"),
            _deployed(LONG_DEPLOYED, "clos", "rack-b", by="parts"),
        ],
    )  # fmt: skip
    missing = _pipeline(
        "two-tier", "lab2", site_file=False, discovered=False, bound=False, shared=False
    )
    # A site with no spec file (S18), and a pipeline whose lab's check failed (P10).
    no_spec = _pipeline("ghost", "lab4", spec=False, bound=False, shared=False)
    unchecked = _pipeline(
        "two-tier", "lab5",
        deployed=[_deployed("two-tier@lab5-deployed.yaml", "two-tier", "lab5")],
    )  # fmt: skip
    read_only = _pipeline(
        "leaf-spine", "lab3",
        deployed=[_deployed("leaf-spine@lab3-deployed.yaml", "leaf-spine", "lab3")],
    )  # fmt: skip
    return [
        ("Current", _entry(current), FULL_ACCESS),
        ("Out of date", _entry(stale, "stale", STALE_BOUND), FULL_ACCESS),
        ("Missing files", _entry(missing), FULL_ACCESS),
        ("Spec missing", _entry(no_spec, "spec-missing"), FULL_ACCESS),
        ("Not checked", _entry(unchecked, "unchecked"), FULL_ACCESS),
        ("Read-only", _entry(read_only), READ_ONLY_ACCESS),
    ]


def _lab(name: str, problem: str | None = None, workspace: bool = False) -> Lab:
    root = Path("~/fabricgym/fabric" if workspace else f"~/labs/{name}")
    return Lab(
        id=f"design-{name.lower()}",
        name=name,
        root=root,
        fabric_dir=root / "fabric",
        is_workspace=workspace,
        problem=problem,
        problem_kind="missing" if problem else None,
    )


def labs_specimen(now: float) -> dict[str, Any]:
    """The Labs list with a lab in each status, in the cell's order of precedence (the
    Workspace lab, a lab like the others, first): the labs, their pipeline counts and their status cells."""
    workspace = _lab("Workspace", workspace=True)
    gone = _lab("old-lab", problem="~/labs/old-lab does not exist")
    running, stale, ok, failed, unchecked = (
        _lab(n) for n in ("rack-b", "lab1", "lab2", "lab3", "lab4")
    )
    started = now - 42
    cells = [
        {"id": workspace.id, "kind": "ok", "text": "0", "title": None},
        early_status(gone, None),
        {
            "id": running.id, "kind": "running", "text": f"{ACTION_TITLES['deploy']} running",
            "elapsed": format_duration(now - started), "started_at": started, "now": now,
        },
        {"id": stale.id, "kind": "stale", "text": "3", "title": None},
        {"id": ok.id, "kind": "ok", "text": "0", "title": None},
        {"id": failed.id, "kind": "unknown", "text": "?", "title": "core exited 2: no such site"},
        {"id": unchecked.id, "kind": "none", "text": "\N{EN DASH}", "title": NO_CHECK},
    ]  # fmt: skip
    labs = [workspace, gone, running, stale, ok, failed, unchecked]
    counts = {workspace.id: 1, gone.id: None, running.id: 2, stale.id: 3, ok.id: 1, failed.id: 1}
    counts[unchecked.id] = 1
    return {"labs": labs, "pipelines": counts, "cells": cells}


PENDING_TABLE = "source.demo_rates"
"""A table built on first use, as a slow query's panel names it (static/app.js)."""


def _query_wait(now: float) -> TaskView:
    """The SQL page's panel for a query past 2 s (routes._sql_task, which sql.html keeps
    hidden), as static/app.js shows it: 4 s in, building a table on first use."""
    return dataclasses.replace(
        _sql_task(), started_at=now - 4, now=now, activity=f"Building {PENDING_TABLE}"
    )


def register(app: FastAPI) -> None:
    @app.get("/design", response_class=HTMLResponse)
    def design_page(request: Request, cap: int | None = None) -> HTMLResponse:
        """The gallery. ``cap`` keeps the live tasks' wells to that many characters, to see
        a well trimmed in seconds."""
        now = time.time()
        response: HTMLResponse = request.app.state.templates.TemplateResponse(
            request,
            "design.html",
            {
                "active": None,
                "variants": VARIANTS,
                "tones": TONES,
                "effect_names": list(EFFECTS),
                "badge_groups": BADGE_GROUPS,
                "forced_states": FORCED_STATES,
                "unknown_state": UNKNOWN_STATE,
                "reason_sample": REASON_SAMPLE,
                "skeleton_shapes": SKELETON_SHAPES,
                "toast_samples": TOAST_SAMPLES,
                "well_sample": WELL_SAMPLE,
                "long_sample": LONG_SAMPLE,
                "tab_items": TAB_ITEMS,
                "table_rows": TABLE_ROWS,
                "task_specimens": _specimens(now),
                "query_wait": _query_wait(now),
                "pipeline_specimens": pipeline_specimens(),
                "labs_specimen": labs_specimen(now),
                # What the Labs pages' macros read from their page (imported with context).
                "ctx": {"access": FULL_ACCESS},
                "lab": _lab("lab1"),
                "href": lambda _rel: "/design",
                "commands": SAMPLE_COMMANDS,
                "runs_at_once": runs_at_once,
                "running": None,
                "busy_key": None,
                "stale_deployed_text": STALE_DEPLOYED,
                "new_specs": ["clos", "leaf-spine", "two-tier"],
                "new_sites": ["lab1", "lab2", "rack-b"],
                "pipeline_row": True,  # SAMPLE_COMMANDS builds, and there are pairs above
                "scaffolds": SAMPLE_SCAFFOLDS,
                "live_tasks": [
                    fake_task(now, now, cap=cap),
                    fake_task(now, now, steps=False, cap=cap),
                ],
            },
        )
        return response

    @app.get("/design/fake-task")
    def design_fake_task(
        request: Request,
        start: float,
        now: float | None = None,
        after: int = 0,
        steps: int = 1,
        fail: float | None = None,
        gone: int = 0,
        cap: int | None = None,
    ) -> dict:
        """The fake task's progress document, for the gallery's live panels. ``gone``
        answers 404, as for a task the studio no longer has; ``fail`` fails it."""
        if gone:
            raise HTTPException(404, "No such task")
        at = time.time() if now is None else now
        return task_json(fake_task(start, at, after, bool(steps), fail, cap), request)

    @app.get("/design/fake-task/panel", response_class=HTMLResponse)
    def design_fake_task_panel(
        request: Request,
        start: float,
        now: float | None = None,
        steps: int = 1,
        fail: float | None = None,
        cap: int | None = None,
    ) -> HTMLResponse:
        """The fake task's panel as it stands, which the controller swaps in once it ends."""
        at = time.time() if now is None else now
        env = request.app.state.templates.env
        html = env.from_string('{% import "_ui.html" as ui %}{{ ui.task_panel(v) }}').render(
            v=fake_task(start, at, 0, bool(steps), fail, cap)
        )
        return HTMLResponse(html)

    @app.get("/design/toast")
    def design_toast(tone: Literal["success", "info", "warning"]) -> Response:
        """No content, with the header that shows a toast (the gallery's live toasts)."""
        return Response(status_code=204, headers=toast_header(tone, TOAST_SAMPLES[tone]))

    @app.get("/design/slow")
    async def design_slow(ms: int = 1500) -> Response:
        """No content after ``ms`` milliseconds, at most SLOW_CAP_MS: the gallery's page
        progress line demonstrations (a slow and a fast click, and a slow poll)."""
        await asyncio.sleep(max(0, min(ms, SLOW_CAP_MS)) / 1000)
        return Response(status_code=204)

    @app.get("/design/unavailable")
    def design_unavailable() -> Response:
        """A server error on a request that swaps nothing: raises the failure banner."""
        return Response("Service unavailable", status_code=503, media_type="text/plain")
