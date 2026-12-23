"""Core's ``lab status`` and ``lab choices``, run for the Lab Setup Guide
.

Both commands come from the installation description's ``lab_commands`` (argv with a ``{lab}``
placeholder), so the studio names none of core's commands. They run like the out-of-date check:
a child process, no shell, a 30 s timeout, output captured (``commands.run_json``). Neither
result is cached; every page or partial load runs each once. A failure of any kind (the
command missing from the description, a crash, a timeout, output that is not JSON, a format
this studio does not know) is a ``GuideFailure`` the caller draws as a warning, never an
exception: a lab page must not fail because its guide could not be drawn.
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import quote

from fabricgym_studio.lab.actions import scaffold_kinds
from fabricgym_studio.lab.commands import (
    COUNT_TIMEOUT_S,
    DEFAULT_PREFIX,
    ArgvError,
    CommandError,
    run_json,
)
from fabricgym_studio.lab.description import Command, Description
from fabricgym_studio.lab.labs import Lab, lab_file_href
from fabricgym_studio.lab.pipelines import default_site

if TYPE_CHECKING:
    from fabricgym_studio.lab_routes import LabContext

FORMATS: Final = {"status": 2, "choices": 1}
"""The one ``format`` of each command's output this studio reads."""
TIMEOUT_S = COUNT_TIMEOUT_S
"""How long either command may take, the out-of-date check's limit."""
REASON_LIMIT = 500


@dataclass(frozen=True)
class GuideFailure:
    """Why a guide command gave no result: ``command`` names it (``lab status``), ``message``
    says what went wrong."""

    command: str
    message: str


def _name(argv: Sequence[str], key: str) -> str:
    """The command's words, as the description's argv begins (``lab status``), for a message."""
    words: list[str] = []
    for item in argv:
        if item.startswith("-"):
            break
        words.append(item)
    return " ".join(words) or key


_PLACEHOLDER = re.compile(r"\{(\w+)\}")
SETUP_HINT = "run `fabricgym setup` to refresh the installation description"


def _fill_argv(desc: Description, key: str, lab_dir: str, values: Mapping[str, str]) -> list[str]:
    """``lab_commands[key]``'s argv with ``{lab}`` as ``lab_dir`` and each ``{name}`` in
    ``values`` filled; ``ArgvError`` for a missing key or a placeholder left unfilled."""
    cmd = desc.lab_commands.get(key)
    if cmd is None:
        raise ArgvError(f"the installation description has no lab_commands.{key}; {SETUP_HINT}")
    if not os.path.isabs(lab_dir):
        raise ArgvError("the lab path must be absolute")
    fill = {**values, "lab": lab_dir}
    for name, value in values.items():
        if name != "lab" and value.startswith("-"):
            raise ArgvError(f"{name} {value!r} would be read as an option")

    def one(text: str) -> str | None:
        missing: list[str] = []

        def sub(m: re.Match[str]) -> str:
            if m.group(1) not in fill:
                missing.append(m.group(1))
                return ""
            return fill[m.group(1)]

        out = _PLACEHOLDER.sub(sub, text)
        return None if missing else out

    argv: list[str] = []
    for item in cmd.argv:
        if isinstance(item, tuple):  # an optional group: left out unless every part fills
            group = [one(t) for t in item]
            if all(g is not None for g in group):
                argv.extend(g for g in group if g is not None)
            continue
        filled = one(item)
        if filled is None:
            left = ", ".join(sorted(set(_PLACEHOLDER.findall(item)) - fill.keys()))
            raise ArgvError(
                f"lab_commands.{key} has an unfilled placeholder {{{left}}}; {SETUP_HINT}"
            )
        argv.append(filled)
    return argv


def lab_command_argv(desc: Description, key: str, lab: Lab, values: Mapping[str, str]) -> list[str]:
    """The argv (without the program prefix) of the description's ``lab_commands[key]`` for
    ``lab``: ``{lab}`` becomes the lab's root and each ``{name}`` in ``values`` its value.
    ``ArgvError`` for a missing key (the message names ``fabricgym setup``) or a placeholder
    left unfilled."""
    return _fill_argv(desc, key, str(lab.root), values)


def _run(
    ctx: LabContext, key: str, lab_dir: str, prefix: Sequence[str]
) -> dict[str, Any] | GuideFailure:
    cmd = ctx.desc.lab_commands.get(key)
    if cmd is None:
        return GuideFailure(key, f"the installation description has no lab_commands.{key}")
    name = _name([a for a in cmd.argv if isinstance(a, str)], key)
    try:
        argv = _fill_argv(ctx.desc, key, lab_dir, {})
        name = _name(argv, key)
        out = run_json(argv, cwd=ctx.workspace, prefix=prefix, timeout_s=TIMEOUT_S)
    except (ArgvError, CommandError) as exc:
        return GuideFailure(name, str(exc.args[0] if exc.args else exc)[:REASON_LIMIT])
    if not isinstance(out, dict):
        return GuideFailure(name, "unexpected output: expected a JSON object")
    want = FORMATS[key]
    if out.get("format") != want:
        return GuideFailure(
            name, f"unsupported output format {out.get('format')!r} (this studio reads {want})"
        )
    return out


def lab_status(
    ctx: LabContext, lab: Lab, *, prefix: Sequence[str] = DEFAULT_PREFIX
) -> dict[str, Any] | GuideFailure:
    """Core's ``lab status`` for ``lab``, as parsed, or a ``GuideFailure``. ``prefix`` is the
    program that runs the argv (``app.state.lab_command``)."""
    return _run(ctx, "status", str(lab.root), prefix)


def lab_choices(
    ctx: LabContext, lab: Lab | None, *, prefix: Sequence[str] = DEFAULT_PREFIX
) -> dict[str, Any] | GuideFailure:
    """Core's ``lab choices`` for ``lab``, or for the workspace root when ``lab`` is None
    (Add Lab has no lab yet), as parsed, or a ``GuideFailure``."""
    root = ctx.workspace if lab is None else lab.root
    return _run(ctx, "choices", str(root), prefix)


# --- the guide as the lab page draws it ---

ButtonKey = tuple[str, str]
"""A command button as the running rule tells them apart: its action and its label (what
it acts on: a pipeline's, a deployed file's, or a scaffold's new name)."""

STEP_LABELS: dict[str, str] = {
    "shape": "Lab Type",
    "first-test": "First Test",
    "details": "Details",
    "discover": "Discover",
    "build": "Build",
    "deploy": "Deploy",
    "smoke": "Smoke Test",
}
"""Each of core's step ids in Studio's words. An id core adds later is drawn as given."""
COMMAND_STEPS = frozenset({"discover", "build", "deploy"})
"""Steps whose ``producer`` action is the lab page's command of the same name."""
NOT_NEEDED = "not-needed"
"""A step core says this platform skips (containerlab's Discover and Deploy): not drawn."""
SMOKE_PASSED = "smoke passed"


@dataclass(frozen=True)
class NeedView:
    """One thing a pipeline needs, as drawn: a file (``label`` its path) or a setting in one
    (``label`` its field, with dots). ``state`` and ``reason`` are core's, as given.
    ``create`` is the Create button (``("scaffold", name)``) for a missing file Studio can
    scaffold from the description; ``kind`` and ``name`` are what that Create posts."""

    label: str
    state: str
    reason: str | None
    href: str | None
    create: ButtonKey | None
    kind: str
    name: str | None = None
    path: str | None = None


@dataclass(frozen=True)
class EdgeView:
    """A reference from a field of ``from_path`` to ``to_path`` (or an entry in it), labelled
    by its field with dots. ``target`` is the referenced file's own need, drawn at the edge;
    ``setting`` the need core reports for the field itself (a login not set yet)."""

    from_path: str
    from_href: str | None
    field: str
    to_path: str | None
    to_href: str | None
    to_entry: str | None
    resolved: bool
    target: NeedView | None = None
    setting: NeedView | None = None
    to_state: str | None = None
    """The referenced file's state when it is a need (``target`` is drawn only at the first
    edge to it; later edges draw the node alone, dashed when it is missing)."""


@dataclass(frozen=True)
class FileView:
    """A file on the map with what hangs off it: its references and its settings that are
    not yet present (each with core's reason)."""

    need: NeedView
    edges: list[EdgeView]
    settings: list[NeedView]
    blocks: list[BlockView] = field(default_factory=list)
    """The picked first test's site block (``plugins.otg``) with the settings it still
    needs, dashed, each opening the site file at its field."""


@dataclass(frozen=True)
class BlockView:
    """A plugin's block in a site file (``plugins.otg``), drawn under the site's node."""

    label: str
    href: str | None
    settings: list[NeedView]


@dataclass(frozen=True)
class FitView:
    """One workload that fits the pipeline (core's ``first_test`` entry): whether it is
    ready and, if not, what it still needs. A site setting links to the site file at its
    field; a run option the smoke preset lacks (kind ``workload``) is the flag the smoke run
    needs, with no file (Ruling P4)."""

    workload: str
    plugin: str | None
    ready: bool
    has_smoke: bool
    declared_drives: bool
    missing: list[NeedView]
    picked: bool = False

    @property
    def wants(self) -> list[str]:
        """What it still needs, in a line: each site setting by its field with dots, each
        run option by its flag."""
        return [
            m.label.removeprefix(SMOKE_NEEDS) if m.kind == "workload" else m.label
            for m in self.missing
        ]


@dataclass(frozen=True)
class SmokeView:
    """The pipeline's newest smoke run, as core's ``smoke`` reports it, and how it reads:
    ``passed`` (traffic flowed on the current deploy), ``earlier`` (it flowed on a deploy
    since replaced: Run Again), else failed (not completed) or ``no traffic``."""

    run_id: str
    href: str | None
    workload: str | None
    completed: bool
    traffic: bool
    reason: str | None
    current_deploy: bool
    when: str | None

    @property
    def passed(self) -> bool:
        return self.completed and self.traffic and self.current_deploy

    @property
    def earlier(self) -> bool:
        return self.completed and self.traffic and not self.current_deploy


@dataclass(frozen=True)
class StepView:
    id: str
    label: str
    state: str
    sentence: str | None
    """Core's ``does`` for the next step only (the details step adds how many are left)."""
    after: str | None
    """Core's ``does`` of the first later step still to do, for the next step only."""
    button: ButtonKey | None
    reason: str | None = None
    blocked_by: str | None = None
    current: bool = False


@dataclass(frozen=True)
class PipelineGuide:
    key: str
    """``fabric@site``, as core pairs them."""
    fabric: str
    site: str
    label: str
    """The pipeline's label as the lab page writes it (``fabric`` on the default site)."""
    slot: str
    """The DOM id of the guide's place in this pipeline's card (``slot_id``)."""
    steps: list[StepView]
    needs: list[NeedView]
    edges: list[EdgeView]
    files: list[FileView]
    """The map: the files to draw at the top level, each with its edges and settings."""
    collapsed: bool
    collapsed_line: str | None
    loose: list[NeedView] = field(default_factory=list)
    """Settings core names with no file (a run option): drawn under the map."""
    step_create: ButtonKey | None = None
    """The Create the next step offers as its button: drawn there only, so the need's node
    shows its state and reason without a second, identical button."""
    endpoint: str | None = None
    """The endpoint kind core read from the site, named when no workload fits."""
    fits: list[FitView] = field(default_factory=list)
    smoke: SmokeView | None = None
    pick: str | None = None
    """The workload picked in First Test, held by the open page only (decision 8)."""
    pick_options: list[NeedView] = field(default_factory=list)
    """The picked fit's run options its smoke preset lacks: drawn under the map, no file."""
    lab_type_title: str | None = None
    """Core's title for the pipeline's lab type, drawn as a chip; None draws no chip."""

    @property
    def ready_fits(self) -> list[FitView]:
        """The fits Smoke Test offers: core says they are ready (and gives their argv)."""
        return [f for f in self.fits if f.ready]

    @property
    def card_id(self) -> str:
        """The DOM id of the guide's own card, for a pipeline the page does not chart yet;
        static/lab.js finds a pipeline by it to put focus back after a redraw."""
        return f"{self.slot}-card"


@dataclass(frozen=True)
class UnusedView:
    """A spec or site file core finds in no pipeline: ``why`` is core's sentence about it,
    ``href`` its file page (None when that page cannot be built)."""

    path: str
    href: str | None
    why: str | None
    kind: str


UNUSED_KINDS: Final = frozenset({"fabric-spec", "site"})


def _unused(raw: Any, links: _Links) -> list[UnusedView]:
    out: list[UnusedView] = []
    for u in _dicts(raw):
        path, kind = _text(u.get("path")), _text(u.get("kind"))
        if path is None or kind not in UNUSED_KINDS:
            continue
        out.append(UnusedView(path, links.href(path), _text(u.get("why")), kind))
    return out


@dataclass(frozen=True)
class GuideView:
    rollup: str
    pipelines: list[PipelineGuide]
    warnings: list[str]
    other_edges: list[EdgeView]
    """References from files no pipeline needs, so every reference is drawn."""
    no_lab_type: str | None = None
    """Core's reason the lab has no lab type (``no_lab_type.reason``), or None when it has one."""
    unused: list[UnusedView] = field(default_factory=list)
    """The spec and site files no pipeline uses, as core lists them (``unpaired``)."""
    init_blockers: list[str] = field(default_factory=list)
    """Core's lines saying why ``lab init`` may not run now (``init_blockers``)."""


def slot_id(fabric: str, site: str) -> str:
    """The DOM id of a pipeline's guide in its card, shared by the page and the partial."""
    key = f"{fabric}\0{site}".encode()
    return "guide-" + hashlib.sha256(key).hexdigest()[:12]


def dotted(path: str) -> str:
    """A field's slash path as the map labels it: ``roles/leaf/profile`` is ``roles.leaf.profile``."""
    return path.replace("/", ".")


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _dicts(value: Any) -> list[Mapping[str, Any]]:
    return [v for v in _list(value) if isinstance(v, Mapping)]


def _scaffold_name(desc: Description, lab: Lab, kind: str, path: str) -> str | None:
    """The name Create would give the file at ``path``: the one part of ``kind``'s pattern
    that the lab page's Create row asks for, read from the path core names."""
    if lab.is_workspace:
        return None
    found = next(((k, part) for k, part in scaffold_kinds(desc) if k.kind == kind), None)
    if found is None:
        return None
    k, part = found
    for pattern in k.patterns:
        parts = pattern.match(path)
        if parts is not None and parts.get(part):
            return parts[part]
    return None


@dataclass(frozen=True)
class _Links:
    """Where a file of the lab's links: core reads a referenced file from the lab, then from
    the Workspace (shipped platforms and profiles), so a file only the Workspace lab holds
    links to the Workspace lab's file page. Paths are relative to a fabric directory."""

    lab: Lab
    workspace: Lab | None

    def href(self, path: str) -> str:
        ws = self.workspace
        if ws is not None and not (self.lab.fabric_dir / path).exists():
            if (ws.fabric_dir / path).exists():
                return lab_file_href(ws.id, path)
        return lab_file_href(self.lab.id, path)


def _need(
    raw: Mapping[str, Any], desc: Description, lab: Lab, links: _Links, *, setting: bool
) -> NeedView:
    kind = _text(raw.get("kind")) or ""
    path = _text(raw.get("path"))
    state = _text(raw.get("state")) or "unknown"
    fld = _text(raw.get("field"))
    name = None
    if not setting and path and state == "missing" and raw.get("scaffold"):
        name = _scaffold_name(desc, lab, kind, path)
    return NeedView(
        label=dotted(fld) if setting and fld else (path or kind),
        state=state,
        reason=_text(raw.get("reason")),
        href=links.href(path) if path and (setting or state != "missing") else None,
        create=("scaffold", name) if name else None,
        kind=kind,
        name=name,
        path=path,
    )


def _edge(
    raw: Mapping[str, Any],
    links: _Links,
    files: Mapping[str, NeedView],
    settings: Mapping[Any, Any],
) -> EdgeView:
    from_path = _text(raw.get("from_path")) or ""
    fld = _text(raw.get("field")) or ""
    to_path = _text(raw.get("to_path"))
    resolved = raw.get("resolved") is True
    target = files.get(to_path) if to_path else None
    present = target is None or target.state != "missing"
    return EdgeView(
        from_path=from_path,
        from_href=links.href(from_path) if from_path else None,
        field=dotted(fld),
        to_path=to_path,
        to_href=links.href(to_path) if to_path and present else None,
        to_entry=_text(raw.get("to_entry")),
        resolved=resolved,
        target=target,
        setting=settings.get((from_path, fld)),
        to_state=target.state if target else None,
    )


SMOKE_NEEDS = "the smoke run needs "
"""How a fit's missing run option is drawn: "the smoke run needs --config" (Ruling P4)."""


def run_option(field: str) -> str | None:
    """The flag a ``workload`` need names (``options/config`` is ``--config``), else None."""
    head, _, name = field.partition("/")
    if head != "options" or not name:
        return None
    return "--" + name.replace("_", "-")


def at_href(links: _Links, path: str, fld: str) -> str:
    """The file page of ``path`` opened at the field ``fld`` (a slash path)."""
    return f"{links.href(path)}&at={quote(fld, safe='/')}"


def _missing(raw: Mapping[str, Any], links: _Links) -> NeedView:
    """One setting a fit still needs: a site field (linked at it) or a run option."""
    fld = _text(raw.get("field")) or ""
    path = _text(raw.get("path"))
    flag = run_option(fld) if _text(raw.get("kind")) == "workload" else None
    if flag is not None:
        return NeedView(
            label=SMOKE_NEEDS + flag,
            state=_text(raw.get("state")) or "missing",
            reason=None,
            href=None,
            create=None,
            kind="workload",
        )
    return NeedView(
        label=dotted(fld) if fld else (path or ""),
        state=_text(raw.get("state")) or "missing",
        reason=_text(raw.get("reason")),
        href=at_href(links, path, fld) if path and fld else None,
        create=None,
        kind=_text(raw.get("kind")) or "",
        path=path,
    )


def _fits(raw: Any, links: _Links, pick: str | None) -> list[FitView]:
    out = []
    for f in _dicts(raw):
        workload = _text(f.get("workload"))
        if workload is None:
            continue
        argv = f.get("smoke_argv")
        out.append(
            FitView(
                workload=workload,
                plugin=_text(f.get("plugin")),
                # Ready as Smoke Test offers it: core says so and gives the run's argv.
                ready=f.get("ready") is True and _argv(argv) is not None,
                has_smoke=f.get("has_smoke") is True,
                declared_drives=f.get("declared_drives") is True,
                missing=[_missing(m, links) for m in _dicts(f.get("missing"))],
                picked=workload == pick,
            )
        )
    return out


def _argv(value: Any) -> list[str] | None:
    if isinstance(value, list) and value and all(isinstance(a, str) for a in value):
        return list(value)
    return None


def _smoke(raw: Any) -> SmokeView | None:
    if not isinstance(raw, Mapping):
        return None
    run_id = _text(raw.get("run_id")) or ""
    return SmokeView(
        run_id=run_id,
        href=f"/run/{quote(run_id, safe='')}" if run_id else None,
        workload=_text(raw.get("workload")),
        completed=raw.get("completed") is True,
        traffic=raw.get("traffic") is True,
        reason=_text(raw.get("reason")),
        current_deploy=raw.get("current_deploy") is not False,
        when=_text(raw.get("when")),
    )


def _blocks(settings: list[NeedView], links: _Links) -> dict[str, list[BlockView]]:
    """The picked fit's site settings grouped by file and block (``plugins/otg``)."""
    by_file: dict[str, dict[str, list[NeedView]]] = {}
    for s in settings:
        if s.path is None:
            continue
        parts = s.label.split(".")
        block = ".".join(parts[:2]) if len(parts) > 2 else s.label
        by_file.setdefault(s.path, {}).setdefault(block, []).append(s)
    return {
        path: [
            BlockView(label, at_href(links, path, label.replace(".", "/")), items)
            for label, items in blocks.items()
        ]
        for path, blocks in by_file.items()
    }


def pipeline_label(desc: Description, fabric: str, site: str) -> str:
    """A pipeline's label as the lab page writes it: ``fabric`` on the default site."""
    return fabric if not site or site == default_site(desc) else f"{fabric}@{site}"


def _rank(state: str) -> int:
    return {"present": 0}.get(state, 1)


def _steps(
    raw: Any, label: str, needs: list[NeedView], *, can_smoke: bool = False
) -> list[StepView]:
    steps = [s for s in _dicts(raw) if _text(s.get("id"))]
    current = next((s["id"] for s in steps if s.get("state") == "next"), None)
    left = sum(1 for n in needs if n.state != "present")
    create = next((n.create for n in needs if n.create), None)
    out = []
    for s in steps:
        sid, state = s["id"], _text(s.get("state")) or "unknown"
        if state == NOT_NEEDED:
            continue
        is_next = sid == current
        button: ButtonKey | None = None
        if is_next and sid in COMMAND_STEPS and s.get("action") == "producer":
            button = (sid, label)
        elif is_next and sid == "details":
            button = create
        elif is_next and sid == "smoke" and can_smoke:
            button = ("smoke", label)
        sentence = _text(s.get("does")) if is_next else None
        if sentence and sid == "details" and any(n.state != "present" for n in needs):
            sentence += f" {left} left."
        after = None
        if is_next:
            later = steps[steps.index(s) + 1 :]
            after = next(
                (
                    _text(t.get("does"))
                    for t in later
                    if t.get("state") not in ("done", NOT_NEEDED) and _text(t.get("does"))
                ),
                None,
            )
        blocked = _text(s.get("blocked_by"))
        out.append(
            StepView(
                id=sid,
                label=STEP_LABELS.get(sid, sid),
                state=state,
                sentence=sentence,
                after=after,
                button=button,
                reason=_text(s.get("reason")),
                blocked_by=STEP_LABELS.get(blocked, blocked) if blocked else None,
                current=is_next,
            )
        )
    return out


def _smoke_passed(raw: Mapping[str, Any]) -> bool:
    return any(
        s.get("id") == "smoke" and s.get("state") == "done" for s in _dicts(raw.get("steps"))
    )


def _where(raw: Mapping[str, Any]) -> str:
    """Where a pipeline stands, for the rollup: smoke passed, or at its next step."""
    if _smoke_passed(raw):
        return SMOKE_PASSED
    steps = _dicts(raw.get("steps"))
    step = next((s for s in steps if s.get("state") == "next"), None) or next(
        (s for s in steps if s.get("state") not in ("done", NOT_NEEDED)), None
    )
    if step is None:
        return "set up"
    sid = str(step.get("id"))
    return f"at {STEP_LABELS.get(sid, sid)}"


def _rollup(pipelines: list[Mapping[str, Any]]) -> str:
    if not pipelines:
        return ""
    counts: dict[str, int] = {}
    for p in pipelines:
        where = _where(p)
        counts[where] = counts.get(where, 0) + 1
    order = [SMOKE_PASSED] + [f"at {label}" for label in STEP_LABELS.values()]
    groups = sorted(counts, key=lambda w: order.index(w) if w in order else len(order))
    n = len(pipelines)
    noun = "pipeline" if n == 1 else "pipelines"
    return f"{n} {noun}: " + ", ".join(f"{counts[w]} {w}" for w in groups)


def _pipeline(
    raw: Mapping[str, Any],
    edges: list[Mapping[str, Any]],
    desc: Description,
    lab: Lab,
    links: _Links,
    pick: str | None = None,
) -> tuple[PipelineGuide, set[int]]:
    """One pipeline's guide, and the indexes of the edges it draws. ``pick`` is the workload
    the page picked in First Test for this pipeline: its missing settings join the map."""
    fabric = _text(raw.get("fabric")) or ""
    site = _text(raw.get("site")) or ""
    label = pipeline_label(desc, fabric, site)
    fits = _fits(raw.get("first_test"), links, pick)
    picked = next((f for f in fits if f.picked), None)
    picked_missing = picked.missing if picked is not None else []
    blocks = _blocks([m for m in picked_missing if m.path], links)
    needs_raw = _dicts(raw.get("needs"))
    # A need is the file itself (no field, or the field that references it) or a setting
    # of the file it is in (a field no edge leads from it to that file).
    referencing = {(_text(e.get("field")), _text(e.get("to_path"))) for e in edges}

    def is_file(n: Mapping[str, Any]) -> bool:
        fld = _text(n.get("field"))
        return fld is None or (fld, _text(n.get("path"))) in referencing

    files: dict[str, NeedView] = {}
    settings: dict[tuple[str, str], NeedView] = {}
    loose: list[NeedView] = []
    needs: list[NeedView] = []
    for n in needs_raw:
        if is_file(n):
            view = _need(n, desc, lab, links, setting=False)
            key = view.path or view.label
            # One node per file: the worst state core gives it wins.
            if key not in files or _rank(view.state) > _rank(files[key].state):
                files[key] = view
            needs.append(view)
            continue
        view = _need(n, desc, lab, links, setting=True)
        needs.append(view)
        if view.path:
            settings[(view.path, _text(n.get("field")) or "")] = view
        elif view.state != "present":
            loose.append(view)
    paths = set(files) | {p for p in (_text(raw.get("bound")), _text(raw.get("deployed"))) if p}
    mine = {i for i, e in enumerate(edges) if _text(e.get("from_path")) in paths}
    edge_views = []
    drawn: set[str] = set()
    for i in sorted(mine):
        e = _edge(edges[i], links, files, settings)
        to = e.to_path
        if e.target is not None and to is not None:
            if to in drawn:
                e = replace(e, target=None)
            drawn.add(to)
        edge_views.append(e)
    shown = {(e.from_path, e.field) for e in edge_views if e.setting}
    tree: list[FileView] = []
    targets = {e.to_path for e in edge_views if e.target and e.to_path != e.from_path}
    for key, need in files.items():
        outgoing = [e for e in edge_views if e.from_path == key]
        own = [
            s
            for (path, fld), s in settings.items()
            if path == key and s.state != "present" and (path, dotted(fld)) not in shown
        ]
        mine_blocks = blocks.pop(key, [])
        # A file another drawn file references is drawn at that edge, unless it has its own.
        if key in targets and not outgoing and not own and not mine_blocks:
            continue
        tree.append(FileView(need, outgoing, own, mine_blocks))
    # A picked fit's settings in a file the map does not draw (core names it, no need does).
    for path, rest in blocks.items():
        node = NeedView(path, "present", None, links.href(path), None, "site", path=path)
        tree.append(FileView(node, [], [], rest))
    smoke = _smoke(raw.get("smoke"))
    steps = _steps(raw.get("steps"), label, needs, can_smoke=any(f.ready for f in fits))
    # A pass on a deploy since replaced keeps the list folded: Run Again is its attention.
    passed = _smoke_passed(raw) or (smoke is not None and smoke.earlier)
    when = smoke.when[:10] if smoke and smoke.when else None
    line = f"Set up: smoke passed on {when}" if when else "Set up: smoke passed"
    if smoke is not None and smoke.earlier:
        line += ", on an earlier deploy"
    return (
        PipelineGuide(
            key=f"{fabric}@{site}",
            fabric=fabric,
            site=site,
            label=label,
            slot=slot_id(fabric, site),
            steps=steps,
            needs=needs,
            edges=edge_views,
            files=tree,
            collapsed=passed,
            collapsed_line=line if passed else None,
            loose=loose,
            step_create=next(
                (s.button for s in steps if s.current and s.button and s.button[0] == "scaffold"),
                None,
            ),
            endpoint=_text(raw.get("endpoint")),
            fits=fits,
            smoke=smoke,
            pick=picked.workload if picked is not None else None,
            pick_options=[m for m in picked_missing if m.path is None],
            lab_type_title=_text(raw.get("lab_type_title")),
        ),
        mine,
    )


def _reason(raw: Any) -> str | None:
    """Core's ``no_lab_type`` object: its reason (a lab with no lab type always has one)."""
    if not isinstance(raw, Mapping):
        return None
    return _text(raw.get("reason")) or "the lab has no lab type"


def init_blockers(status: Mapping[str, Any]) -> list[str]:
    """Core's ``init_blockers``: why ``lab init`` may not run on the lab now, one line each,
    drawn and refused with as given; empty when it may run."""
    return [b for b in _list(status.get("init_blockers")) if isinstance(b, str) and b]


def guide_view(
    status: Mapping[str, Any],
    desc: Description,
    lab: Lab,
    *,
    workspace: Lab | None = None,
    pick: tuple[str, str] | None = None,
) -> GuideView:
    """Core's ``lab status`` as the lab page draws it: the header's rollup and, per pipeline,
    its step list and its map. States and reasons are core's, shown as given; step labels
    and sentences are Studio's. Output of an unexpected shape is drawn as far as it goes.
    ``workspace`` is the Workspace lab, where a file the lab does not hold is linked.
    ``pick`` is the page's First Test pick, ``(fabric@site, workload)``: never stored."""
    links = _Links(lab, workspace)
    edges = _dicts(status.get("edges"))
    pipelines = _dicts(status.get("pipelines"))
    guides: list[PipelineGuide] = []
    used: set[int] = set()
    for p in pipelines:
        key = f"{_text(p.get('fabric')) or ''}@{_text(p.get('site')) or ''}"
        chosen = pick[1] if pick is not None and pick[0] == key else None
        g, mine = _pipeline(p, edges, desc, lab, links, chosen)
        guides.append(g)
        used |= mine
    other = [_edge(e, links, {}, {}) for i, e in enumerate(edges) if i not in used]
    return GuideView(
        rollup=_rollup(pipelines),
        pipelines=guides,
        warnings=[w for w in _list(status.get("warnings")) if isinstance(w, str) and w],
        other_edges=other,
        no_lab_type=_reason(status.get("no_lab_type")),
        unused=_unused(status.get("unpaired"), links),
        init_blockers=init_blockers(status),
    )


# --- Smoke Test, as the server runs it ---

SMOKE_EFFECT: Final = "changes-lab"
"""A smoke run drives the lab's equipment: the *changes lab* effect, whatever it runs."""


class SmokeRefused(Exception):
    """The fit a Smoke Test names is not one ``lab status`` says is ready; the message says
    why, naming what it still needs."""


def smoke_command(argv: Sequence[str]) -> Command:
    """The command a Smoke Test runs: core's ``smoke_argv``, verbatim, at ``SMOKE_EFFECT``."""
    return Command(
        argv=tuple(argv), effect=SMOKE_EFFECT, placeholders={}, needs_acceptance=None, plan=None
    )


def core_refuses(status: Mapping[str, Any], action: str, fabric: str, site: str) -> str | None:
    """Why core's ``status`` does not let the guide's ``action`` (build or discover) run on
    ``fabric``/``site``, or None when it does: it reports a pipeline of exactly those names
    (and, for discover, one whose discover step is needed). Studio derives no pairing of its
    own: core says what a pipeline is."""
    pipeline = next(
        (
            p
            for p in _dicts(status.get("pipelines"))
            if _text(p.get("fabric")) == fabric and _text(p.get("site")) == site
        ),
        None,
    )
    if pipeline is None:
        return f"this lab has no pipeline for {fabric!r} at {site!r}"
    if action == "discover":
        step = next((s for s in _dicts(pipeline.get("steps")) if s.get("id") == "discover"), None)
        if step is None or step.get("state") == "not-needed":
            return f"lab status says {fabric!r} at {site!r} needs no discover"
    return None


def _fit_of(status: Mapping[str, Any], fabric: str, site: str, workload: str) -> Mapping[str, Any]:
    """The fit ``workload`` of the pipeline ``fabric``/``site`` in ``status``, or
    ``SmokeRefused`` when there is no such pipeline or fit."""
    pipeline = next(
        (
            p
            for p in _dicts(status.get("pipelines"))
            if _text(p.get("fabric")) == fabric and (_text(p.get("site")) or "") == site
        ),
        None,
    )
    if pipeline is None:
        raise SmokeRefused(f"lab status has no pipeline {fabric!r} on {site!r}")
    fit = next(
        (f for f in _dicts(pipeline.get("first_test")) if f.get("workload") == workload), None
    )
    if fit is None:
        raise SmokeRefused(f"{workload or 'no workload'} does not fit this pipeline")
    return fit


def smoke_preset(status: Mapping[str, Any], fabric: str, site: str, workload: str) -> bool:
    """Whether the fit's workload has a smoke preset (core's ``has_smoke``): without one, its
    smoke run uses the workload's defaults. ``SmokeRefused`` as ``smoke_argv``."""
    return _fit_of(status, fabric, site, workload).get("has_smoke") is not False


def smoke_argv(status: Mapping[str, Any], fabric: str, site: str, workload: str) -> list[str]:
    """The ``smoke_argv`` core gives the fit ``workload`` of the pipeline ``fabric``/``site``
    in ``status``, as given (its ``-t`` is an absolute path, Ruling P4). ``SmokeRefused``
    when there is no such pipeline or fit, or the fit is not ready."""
    fit = _fit_of(status, fabric, site, workload)
    argv = _argv(fit.get("smoke_argv"))
    if fit.get("ready") is not True or argv is None:
        wants = [
            run_option(_text(m.get("field")) or "")
            if m.get("kind") == "workload"
            else dotted(_text(m.get("field")) or _text(m.get("path")) or "")
            for m in _dicts(fit.get("missing"))
        ]
        needs = ", ".join(w for w in wants if w)
        raise SmokeRefused(f"{workload} is not ready" + (f": it needs {needs}" if needs else ""))
    return argv
