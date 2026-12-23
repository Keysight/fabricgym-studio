"""One file's page: the schema-aware editor, drafts beside the file and Save
.

Access comes first. Every route turns the request's ``path`` into a real path once, through
``access.resolve_readable`` / ``resolve_writable``, and uses only the Path those return: never
the raw request value. The page reads with ``resolve_readable`` (404 when it refuses); the
write routes (draft, discard, validate, save) refuse with 403 when the request lacks
``edit_files`` (security.access), before anything else happens, and again when
``resolve_writable`` refuses
(generated files, plugin files outside the lab, anything the description does not list as
authored). The page's read-only editor is a courtesy; these refusals are the rule.

``path`` is relative to the lab's fabric directory for a lab's own files, and absolute only for
a plugin file the lab's hooks named (which may live elsewhere). Config files use the lab id
``installation`` and a path relative to the workspace. An experiment's record uses the id
``experiment`` and the experiment's name as ``path``: it is checked against core's record
schema, writable only until the experiment's first run, and Save then runs
``fabricgym experiment validate``.

The routes the editor script calls answer JSON, whatever the outcome, so it can show each.
"""

from __future__ import annotations

import dataclasses
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fabricgym.methodologies import record_schema
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from fabricgym_studio.errors import error_response
from fabricgym_studio.file_view import FileLinks, kind_of, view_file
from fabricgym_studio.lab import access, drafts, secrets
from fabricgym_studio.lab.actions import scaffold_kinds
from fabricgym_studio.lab.description import Kind
from fabricgym_studio.lab.guide import GuideFailure, lab_choices
from fabricgym_studio.lab.labs import Lab, lab_file_href
from fabricgym_studio.lab.pickers import picker_choices, schema_choices
from fabricgym_studio.lab.pipelines import BOUND, DEPLOYED, DISCOVERED, SITE, scan
from fabricgym_studio.lab.plugins import PluginFile, plugin_files, site_schema_with_blocks
from fabricgym_studio.lab_page_routes import (
    EDITOR_BASE,
    SHIPPED_NOTE,
    _form,
    _hooks,
)
from fabricgym_studio.lab_routes import LabContext, lab_context, render
from fabricgym_studio.security import EDIT_FILES, RUN_COMMANDS, SANDBOX_HEADERS, secure_channel

INSTALLATION_ID = "installation"
EXPERIMENT_ID = "experiment"
RECORD_LABEL = "experiment-record"
RECORD_FROZEN = (
    "This experiment has run, so its record is frozen: core refuses a record edited after "
    "the first run. Create a new experiment to change it"
)
HOOK_CACHE_S = 10.0
"""How long one site's plugin hook result is reused for the editor's requests."""
YAML_SUFFIXES = frozenset({".yaml", ".yml"})
JSON_SUFFIXES = frozenset({".json"})
MASK_NOTE = (
    "Hidden values are hidden on screen only: copying or searching the text can still "
    "reveal them. This is not access control."
)


class NotFound(Exception):
    """The request names no file this studio will show."""


@dataclass(frozen=True)
class Target:
    """A file the page can show, with everything its editor needs to know about it."""

    real: Path
    lab: Lab | None
    label: str
    schema: dict[str, Any] | None
    secrets: tuple[str, ...]
    generated: bool
    writable: bool
    """The access rules allow a write (whatever the bind address says)."""
    plain: bool
    """Text that is neither YAML nor JSON: no parse, no schema."""
    viewer: bool
    """The editor cannot show it (binary, a table, a log, too large): ``file_view`` does."""
    plugins: list[PluginFile]
    """The plugin files access needs to know of to admit this file."""
    shipped: bool
    notice: str | None
    """Why the file is read-only, when that is more than the access rules."""
    crumb: str
    """What the breadcrumb and heading call the file."""
    records: tuple[Path, ...] = ()
    """The experiment records access may write for this file: its own, while it may change."""
    crumbs: tuple[tuple[str, str | None], ...] | None = None
    """The breadcrumb, when it is not Labs and the file's lab (an experiment's record)."""
    kind: Kind | None = None
    """The description's kind of a lab's own file (its ``choices`` are the editor's pickers)."""


def _real(path: Path) -> Path:
    return Path(os.path.realpath(path))


def _lab(ctx: LabContext, lab_id: str) -> Lab:
    lab = next((lab for lab in ctx.labs if lab.id == lab_id), None)
    if lab is None:
        raise NotFound(f"no lab {lab_id!r} is listed")
    return lab


def _plugins_for(
    request: Request, ctx: LabContext, lab: Lab, only_site: Path | None
) -> tuple[list[PluginFile], dict[str, dict[str, Any]]]:
    """The lab's plugin files and block schemas: from one site's hook (``only_site``) or all."""
    if lab.is_workspace or lab.problem is not None:
        return [], {}
    hooks, _warnings = _hooks(request.app)
    if not hooks:
        return [], {}
    sites = [
        f
        for f in scan(lab, ctx.desc)
        if f.kind is not None and f.kind.kind == SITE and (only_site is None or f.path == only_site)
    ]
    if not sites:
        return [], {}
    # One edit makes a burst of requests (the draft, then the check, then Save): the hooks run
    # once for it. An entry holds while the site files are unchanged and for HOOK_CACHE_S.
    cache: dict[Any, tuple[float, Any]] = request.app.state.lab_file_hooks
    key = (lab.id, tuple((str(f.path), _stamp(f.path)) for f in sites))
    now = time.monotonic()
    hit = cache.get(key)
    if hit is not None and now - hit[0] < HOOK_CACHE_S:
        cached: tuple[list[PluginFile], dict[str, dict[str, Any]]] = hit[1]
        return cached
    files, schemas, _call_warnings = plugin_files(lab, sites, hooks)
    for stale in [k for k, (t, _v) in cache.items() if now - t >= HOOK_CACHE_S]:
        del cache[stale]
    cache[key] = (now, (files, schemas))
    return files, schemas


def _stamp(path: Path) -> tuple[int, int]:
    try:
        info = path.stat()
    except OSError:
        return (0, 0)
    return (info.st_mtime_ns, info.st_size)


def _plain(real: Path, known: bool, schema: dict[str, Any] | None) -> bool | None:
    """True for text that is neither YAML nor JSON (a config template: ``known`` files only),
    False for YAML and JSON, None when the editor cannot show it (a table, a log, binary,
    text too large or not UTF-8). A schema describes YAML or JSON, so a file with one that is
    neither is not shown for editing."""
    suffix = real.suffix.lower()
    if suffix in YAML_SUFFIXES or suffix in JSON_SUFFIXES:
        plain = False
    elif known and schema is None and kind_of(real) not in ("table", "log", "html"):
        plain = True
    else:
        return None
    if real.exists():
        try:
            if real.stat().st_size > drafts.VALIDATE_MAX_BYTES:
                return None
            raw = real.read_bytes()
            raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        if plain and b"\0" in raw:
            return None
    return plain


def _installation_target(ctx: LabContext, path: str) -> Target:
    if Path(path).is_absolute():
        raise NotFound(f"{path} is not a file of the installation")
    real = _real(ctx.workspace / path)
    entry = next(
        (f for f in ctx.desc.installation_files if real == _real(ctx.workspace / f.path)), None
    )
    if entry is None:
        # only the files the description lists are served or written under this id: any other
        # file has its own lab id and its own schema
        raise NotFound(f"{path} is not a file of the installation")
    schema, notice = _schema_of(ctx, entry.schema)
    return _finish(
        ctx,
        real,
        lab=None,
        label=entry.id,
        schema=schema,
        secrets=(),
        generated=False,
        plugin_files_=[],
        known=True,
        notice=notice,
        crumb=path,
        may_be_new=True,
    )


def _schema_of(ctx: LabContext, name: str | None) -> tuple[dict[str, Any] | None, str | None]:
    """The schema the description names (None for none), or why it cannot be loaded: without it
    the file would be saved unchecked, so the page is read-only then."""
    if name is None:
        return None, None
    try:
        return ctx.desc.schema(name), None
    except (OSError, ValueError) as exc:
        return None, f"The file's schema {name} cannot be read ({exc}), so the file is read-only"


def _finish(
    ctx: LabContext,
    real: Path,
    *,
    lab: Lab | None,
    label: str,
    schema: dict[str, Any] | None,
    secrets: tuple[str, ...],
    generated: bool,
    plugin_files_: list[PluginFile],
    known: bool,
    notice: str | None,
    crumb: str,
    may_be_new: bool = False,
    readable_records: tuple[Path, ...] = (),
    records: tuple[Path, ...] = (),
    crumbs: tuple[tuple[str, str | None], ...] | None = None,
    kind: Kind | None = None,
) -> Target:
    try:
        access.resolve_readable(
            real, ctx.labs, ctx.workspace, ctx.desc, plugin_files_, readable_records
        )
    except access.AccessError as exc:
        raise NotFound(str(exc)) from exc
    if not real.is_file() and not (may_be_new and not os.path.lexists(real)):
        raise NotFound(f"no file {crumb!r}")
    plain = _plain(real, known, schema)
    writable = notice is None and access.writable(
        real, ctx.labs, ctx.workspace, ctx.desc, plugin_files_, records
    )
    real_ws = _real(ctx.workspace)
    shipped = real.is_relative_to(real_ws) and real.relative_to(real_ws).as_posix() in (
        ctx.desc.shipped
    )
    return Target(
        real=real,
        lab=lab,
        label=label,
        schema=schema,
        secrets=secrets,
        generated=generated,
        writable=writable,
        plain=plain is True,
        viewer=plain is None,
        plugins=plugin_files_,
        shipped=shipped,
        notice=notice,
        crumb=crumb,
        records=records,
        crumbs=crumbs,
        kind=kind,
    )


def _experiment_target(request: Request, ctx: LabContext, name: str) -> Target:
    """The record of the experiment ``name``, found by name among the experiments the results
    tree holds (never built from the request's text), with its methodology's record schema.
    Writable only while no run carries the name: core freezes the record on the first."""
    from fabricgym_studio.experiment_routes import experiments, href, record_editable

    same = [e for e in experiments(request) if e.name == name]
    found = next(
        (e for e in same if e.setup is not None and e.setup.path is not None and e.methodology),
        None,
    )
    if found is None or found.setup is None or found.setup.path is None:
        raise NotFound(f"no experiment record {name!r} with an installed methodology")
    assert found.methodology is not None
    real = _real(found.setup.path)
    if real.parent.parent != _real(Path(request.app.state.results_root) / "experiments"):
        raise NotFound(f"no experiment record {name!r} in these results")
    editable = record_editable(found) and not any(e.members for e in same)
    return _finish(
        ctx,
        real,
        lab=None,
        label=RECORD_LABEL,
        schema=record_schema(found.methodology),
        secrets=(),
        generated=False,
        plugin_files_=[],
        known=True,
        notice=None if editable else RECORD_FROZEN,
        crumb=real.name,
        readable_records=(real,),
        records=(real,) if editable else (),
        crumbs=(("Experiments", "/experiments"), (name, href(found)), (real.name, None)),
    )


def resolve(request: Request, ctx: LabContext, lab_id: str, path: str) -> Target:
    """The file ``path`` of lab ``lab_id`` (``installation`` for config files), or NotFound."""
    if not path:
        raise NotFound("no file named")
    if lab_id == INSTALLATION_ID:
        return _installation_target(ctx, path)
    if lab_id == EXPERIMENT_ID:
        return _experiment_target(request, ctx, path)
    lab = _lab(ctx, lab_id)
    if lab.problem is not None:
        raise NotFound(lab.problem)
    base = _real(lab.fabric_dir)
    if Path(path).is_absolute():
        # only a plugin file the lab's hooks named may be addressed by an absolute path
        real = _real(Path(path))
        files, _schemas = _plugins_for(request, ctx, lab, None)
        return _plugin_target(ctx, lab, real, files, crumb=path)
    real = _real(lab.fabric_dir / path)
    if not real.is_relative_to(base):
        raise NotFound(f"{path} is not a file of this lab")
    rel = real.relative_to(base).as_posix()
    hit = ctx.desc.classify(rel)
    if hit is None:
        files, _schemas = _plugins_for(request, ctx, lab, None)
        return _plugin_target(ctx, lab, real, files, crumb=rel, allow_other=True)
    kind = hit[0]
    schema, notice = _schema_of(ctx, kind.schema)
    plugins: list[PluginFile] = []
    if kind.kind == SITE and schema is not None:
        plugins, blocks = _plugins_for(request, ctx, lab, real)
        if blocks:
            schema = site_schema_with_blocks(schema, blocks)
    return _finish(
        ctx,
        real,
        lab=lab,
        label=kind.kind,
        schema=schema,
        secrets=kind.secrets,
        generated=kind.origin == "generated",
        plugin_files_=plugins,
        known=True,
        notice=notice,
        crumb=rel,
        kind=kind,
    )


def _plugin_target(
    ctx: LabContext,
    lab: Lab,
    real: Path,
    files: list[PluginFile],
    *,
    crumb: str,
    allow_other: bool = False,
) -> Target:
    pf = next((f for f in files if _real(f.path) == real), None)
    if pf is None:
        if not allow_other:
            raise NotFound(f"{crumb} is not a file of this lab")
        # a file of the lab's fabric directory that no kind and no plugin claims: shown, never
        # written (the access rules refuse it too)
        return _finish(
            ctx,
            real,
            lab=lab,
            label="other",
            schema=None,
            secrets=(),
            generated=False,
            plugin_files_=[],
            known=False,
            notice=None,
            crumb=crumb,
        )
    where = None if pf.inside_lab else "This plugin file is outside the lab, so it is read-only"
    return _finish(
        ctx,
        real,
        lab=lab,
        label=pf.kind,
        schema=pf.schema,
        secrets=(),
        generated=pf.origin == "generated",
        plugin_files_=files,
        known=True,
        notice=where,
        crumb=crumb,
    )


# --- the page ----------------------------------------------------------------------------


def _href(lab_id: str, route: str) -> str:
    return f"/labs/{quote(lab_id, safe='')}/{route}"


def _links(lab_id: str, target: Target, path: str) -> FileLinks:
    query = f"?path={quote(path, safe='/')}"
    return FileLinks(
        view=lambda _rel: _href(lab_id, "file") + query,
        raw=lambda _rel: _href(lab_id, "raw") + query,
        download=lambda _rel: _href(lab_id, "raw") + query + "&download=1",
        root_label=target.lab.name if target.lab else "Installation",
        root_href=f"/labs/{quote(lab_id, safe='')}" if target.lab else "/labs/installation",
    )


SECRETS_OFF_LOOPBACK = (
    "This file holds credentials, and the studio is bound to a non-loopback address. "
    "Values are masked in the browser only, so the page and the raw file would send them in "
    "clear text over the network. Open it on the machine the studio runs on, bound to a "
    "loopback address."
)


def _secrets_refusal(request: Request, ctx: LabContext, target: Target) -> Response | None:
    """The 403 for a file with secret fields off a secure channel (security.secure_channel:
    a question of the channel, not of who asks), else None."""
    if target.secrets and not secure_channel(request):
        return error_response(request, 403, SECRETS_OFF_LOOPBACK)
    return None


def _generated(writer: str) -> str:
    return (
        f"This file is generated, so it is read-only: {writer} writes it, and would overwrite "
        "an edit"
    )


#: Each generated kind's note: the command that writes it, and what to do instead of an edit.
GENERATED_BY: dict[str, tuple[str, str]] = {
    BOUND: (_generated("Build"), "Edit the files it is built from, then build it again."),
    DEPLOYED: (
        _generated("Deploy"),
        "It records a deploy: clean up and deploy again to change it. For a deploy Cleanup "
        "cannot remove, use Mark Destroyed on the lab page.",
    ),
    DISCOVERED: (
        _generated("Discover"),
        "It records what Discover found: run Discover again to change it.",
    ),
}
GENERATED = _generated("a FabricGym command")
"""A generated kind with no entry in GENERATED_BY (one a newer core describes)."""
#: What an edit to a generated file can break, by kind: the Edit Anyway page's warning.
OVERRIDE_RISK: dict[str, str] = {
    BOUND: (
        "An edit makes this bound file differ from what its spec builds: the out-of-date "
        "check calls it stale, and the next Build overwrites it."
    ),
    DEPLOYED: (
        "This file is the record of a deploy. Cleanup reads it to undo the deploy (the "
        "containers to remove, the switch configuration to restore) and run checks its bound "
        "hash, so an edit can leave things on the lab that nothing cleans up. Setting its "
        "state to destroyed skips Cleanup altogether: Mark Destroyed on the lab page does "
        "that and lists what it leaves."
    ),
    DISCOVERED: (
        "Builds read this as what Discover found on the equipment: an edit makes the next "
        "build describe a lab that is not there, and the next Discover overwrites it."
    ),
}
OVERRIDE_RISK_OTHER = (
    "A FabricGym command writes this file and reads it back: an edit can make it disagree "
    "with what it records, and that command overwrites it."
)
NOT_WRITTEN = "This file is not one the studio writes"
# A routine read-only file is quiet (design-language.md#principles, 7): its note is info and
# says what to do instead. Any other reason (a permission the request lacks, a plugin's file outside the
# lab) keeps the warning tone.
ROUTINE_NEXT_STEP = {
    **dict(GENERATED_BY.values()),
    GENERATED: "Change what it is made from, then run the command that makes it again.",
    NOT_WRITTEN: "Edit it in an editor of your own.",
}


def _read_only_reason(ctx: LabContext, target: Target) -> str | None:
    if target.notice:
        return target.notice
    if (refused := ctx.access.why_not(EDIT_FILES)) is not None:
        return refused
    if target.generated:
        return GENERATED_BY.get(target.label, (GENERATED, ""))[0]
    if not target.writable:
        return NOT_WRITTEN
    return None


def _overridable(ctx: LabContext, target: Target) -> bool:
    """Whether Edit Anyway is offered (and the override honoured): a generated file of a lab,
    on a studio that writes, with no other reason to be read-only."""
    return (
        ctx.access.can(EDIT_FILES)
        and target.generated
        and target.lab is not None
        and not target.notice
        and not target.viewer
    )


def _save_shortcut(request: Request) -> str:
    """Save's shortcut in the words of the platform the page is opened on."""
    return "Cmd+S" if "Macintosh" in request.headers.get("user-agent", "") else "Ctrl+S"


def _record_pickers(target: Target, *, read_only: bool) -> dict[str, Any] | None:
    """An experiment record's pickers, from its record schema's enums; None for any other file
    or a schema with none."""
    if target.label != RECORD_LABEL or target.viewer:
        return None
    return schema_choices(target.schema, read_only=read_only)


def _has_pickers(target: Target) -> bool:
    """Whether the editor asks for ``lab choices``: a lab's own file whose kind lists choices."""
    return target.lab is not None and target.kind is not None and bool(target.kind.choices)


def _file_page(
    request: Request, lab_id: str, path: str, override: bool = False, at: str = ""
) -> Response:
    ctx = lab_context(request)
    try:
        target = resolve(request, ctx, lab_id, path)
    except NotFound as exc:
        return error_response(request, 404, str(exc))
    if (refused := _secrets_refusal(request, ctx, target)) is not None:
        return refused
    real = target.real
    heading = {"path": path, "lab_id": lab_id}
    if target.viewer:
        fv = view_file(real.parent, real.name, _links(lab_id, target, path))
        return render(
            request,
            "lab_file.html",
            {"t": target, "fv": dataclasses.replace(fv, can_switch=False), "page": None, **heading},
        )
    reason = _read_only_reason(ctx, target)
    # Edit Anyway: a generated file opens editable, with its kind's warning in the note's
    # place; asked for where it is not offered, the page is the read-only one.
    can_override = _overridable(ctx, target)
    overriding = override and can_override
    if overriding:
        reason = None
    try:
        text = real.read_text(encoding="utf-8") if real.exists() else ""
    except (OSError, UnicodeDecodeError):
        return error_response(request, 404, f"{path} cannot be read as text")
    # A draft beside the file is shown either way: on a read-only page it can only be
    # discarded (lab_file.html), which never changes the file itself (_discard).
    draft = drafts.read_draft(real)
    page: dict[str, Any] = {
        "text": text,
        "draft": draft,
        "baseSha": drafts.file_sha(real),
        "readOnly": reason is not None,
        "override": overriding,
        "schema": target.schema,
        "schemaUri": f"inmemory://lab/{target.label}.json",
        "secrets": list(target.secrets),
        "path": path,
        "workerBase": EDITOR_BASE,
        "urls": {
            "draft": _href(lab_id, "draft"),
            "discard": _href(lab_id, "draft/discard"),
            "validate": _href(lab_id, "validate"),
            "save": _href(lab_id, "save"),
        },
    }
    if at:
        page["at"] = at  # the field the page opens at (a slash path): the editor scrolls to it
    if _record_pickers(target, read_only=False) is not None:
        # An experiment's record: its pickers come from its schema, no lab choices to run.
        page["choicesUrl"] = _href(lab_id, "choices") + f"?path={quote(path, safe='/')}"
    elif _has_pickers(target):
        # Loaded after the page (lab choices is a child process of up to 30 s), and again
        # after a Create new.
        query = f"?path={quote(path, safe='/')}" + ("&override=1" if overriding else "")
        page["choicesUrl"] = _href(lab_id, "choices") + query
        # Create new… runs the kind's scaffold as the lab page's Create does (/run, with its
        # own run_commands gate and lock), and waits for it on the run's progress document.
        page["urls"].update(
            run=_href(lab_id, "run"),
            runProgress=f"/partials/labs/{quote(lab_id, safe='')}/run/progress",
        )
    return render(
        request,
        "lab_file.html",
        {
            "t": target,
            "fv": None,
            "page": page,
            "reason": reason,
            "reason_tone": "info" if reason in ROUTINE_NEXT_STEP else "warning",
            "reason_next": ROUTINE_NEXT_STEP.get(reason or ""),
            "edit_anyway": f"{lab_file_href(lab_id, path)}&override=1"
            if can_override and not overriding
            else None,
            "override_risk": OVERRIDE_RISK.get(target.label, OVERRIDE_RISK_OTHER)
            if overriding
            else None,
            "stop_editing": lab_file_href(lab_id, path) if overriding else None,
            "save_shortcut": _save_shortcut(request),
            "has_draft": draft is not None,
            "can_discard": ctx.access.can(EDIT_FILES) and (target.writable or can_override),
            "read_only_tip": ctx.access.why_not(EDIT_FILES),
            "shipped_note": SHIPPED_NOTE if target.shipped else None,
            "mask_note": MASK_NOTE if target.secrets else None,
            **heading,
        },
    )


def _raw(request: Request, lab_id: str, path: str, download: bool) -> Response:
    ctx = lab_context(request)
    try:
        target = resolve(request, ctx, lab_id, path)
    except NotFound as exc:
        return error_response(request, 404, str(exc))
    if (refused := _secrets_refusal(request, ctx, target)) is not None:
        return refused
    if not target.real.is_file():
        return error_response(request, 404, f"no file {path!r}")
    if download:
        return FileResponse(
            target.real,
            headers=SANDBOX_HEADERS,
            filename=target.real.name,
            content_disposition_type="attachment",
        )
    return FileResponse(target.real, headers=SANDBOX_HEADERS)


# --- the routes the editor script calls (JSON) --------------------------------------------


def _choices(request: Request, lab_id: str, path: str, override: bool) -> Response:
    """The editor's pickers for one file (lab_file.html's ``choicesUrl``): ``{"choices":
    {paths, values, entries, create, readOnly}}`` (pickers.picker_choices), or, when core's
    ``lab choices`` gives no result, ``{"failure": {command, message}}`` and no choices: the
    editor then draws no pickers and typing works as before.
    A file with no choice paths answers ``{}``. Nothing here writes: a pick is an edit in the
    editor, saved by Save; Create new runs the scaffold through the lab's ``/run``."""
    ctx = lab_context(request)
    try:
        target = resolve(request, ctx, lab_id, path)
    except NotFound as exc:
        return _json(404, detail=str(exc))
    if (refused := _secrets_refusal(request, ctx, target)) is not None:
        return refused
    record = _record_pickers(target, read_only=target.notice is not None or not target.writable)
    if record is not None:
        return _json(200, choices=record)
    if not _has_pickers(target) or target.viewer:
        return _json(200)
    assert target.lab is not None and target.kind is not None
    raw = lab_choices(ctx, target.lab, prefix=request.app.state.lab_command)
    if isinstance(raw, GuideFailure):
        return _json(200, failure={"command": raw.command, "message": raw.message})
    try:
        text = target.real.read_text(encoding="utf-8") if target.real.exists() else ""
    except (OSError, UnicodeDecodeError):
        text = ""
    read_only = _read_only_reason(ctx, target) is not None
    if override and _overridable(ctx, target):
        read_only = False
    may_create = ctx.access.can(RUN_COMMANDS) and not target.lab.is_workspace
    choices = picker_choices(
        target.kind,
        raw,
        text,
        create_kinds=[k.kind for k, _ in scaffold_kinds(ctx.desc)] if may_create else [],
        read_only=read_only,
    )
    return _json(200, choices=choices)


def _json(status: int, **body: Any) -> JSONResponse:
    return JSONResponse(body, status_code=status)


def _issues(found: list[drafts.Issue]) -> list[dict[str, Any]]:
    return [{"line": i.line, "column": i.column, "message": i.message} for i in found]


def _writable(
    request: Request, lab_id: str, form: Mapping[str, str]
) -> tuple[Target, Path] | JSONResponse:
    """The file a write route may touch: its target and the real path ``resolve_writable``
    returns, or the refusal (403 without ``edit_files``, before anything is read; 404; 403)."""
    ctx = lab_context(request)
    if (refused := ctx.access.why_not(EDIT_FILES)) is not None:
        return _json(403, detail=refused)
    try:
        target = resolve(request, ctx, lab_id, form.get("path", ""))
    except NotFound as exc:
        return _json(404, detail=str(exc))
    override = form.get("override") == "1" and _overridable(ctx, target)
    try:
        real = (
            access.resolve_overridable(target.real, ctx.labs, ctx.workspace, ctx.desc)
            if override
            else access.resolve_writable(
                target.real, ctx.labs, ctx.workspace, ctx.desc, target.plugins, target.records
            )
        )
    except access.AccessError:
        return _json(403, detail=f"{form.get('path', '')} is not a file the studio may write")
    if not _belongs_to_route(ctx, lab_id, target, real):
        return _json(403, detail=f"{form.get('path', '')} is not a file of {lab_id}")
    if target.viewer or access._owner_of_draft(real) is not None:
        return _json(403, detail="the editor does not write this file")
    reason = None if override else _read_only_reason(ctx, target)
    if reason is not None:
        return _json(403, detail=reason)
    return target, real


def _belongs_to_route(ctx: LabContext, lab_id: str, target: Target, real: Path) -> bool:
    """A file is written only through its own id: a lab's file through that lab (so its kind's
    schema applies), a config file through ``installation``. Defence in depth: ``resolve``
    already builds the target from the id."""
    if lab_id == INSTALLATION_ID:
        return target.lab is None and any(
            real == _real(ctx.workspace / f.path) for f in ctx.desc.installation_files
        )
    if lab_id == EXPERIMENT_ID:
        return target.lab is None and any(real == _real(r) for r in target.records)
    if target.lab is None or target.lab.id != lab_id:
        return False
    return real.is_relative_to(_real(target.lab.fabric_dir)) or any(
        real == _real(pf.path) for pf in target.plugins
    )


def _draft(request: Request, lab_id: str, form: Mapping[str, str]) -> Response:
    got = _writable(request, lab_id, form)
    if isinstance(got, JSONResponse):
        return got
    _target, real = got
    text = form.get("text", "")
    try:
        disk = real.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):  # no file yet, or one the editor never shows
        disk = None
    if disk is not None and text == disk:
        drafts.discard_draft(real)  # the draft would only repeat the file
        return _json(200, draft=False)
    drafts.write_draft(real, text)
    return _json(200, draft=True)


def _discard(request: Request, lab_id: str, form: Mapping[str, str]) -> Response:
    """Remove the draft beside a file. It never changes the file itself, so a file that is
    read-only for another reason (generated, its schema unreadable) still has its draft
    discarded, with no override; only a studio that does not write, and a file neither write
    rule admits, refuse."""
    ctx = lab_context(request)
    if (refused := ctx.access.why_not(EDIT_FILES)) is not None:
        return _json(403, detail=refused)
    try:
        target = resolve(request, ctx, lab_id, form.get("path", ""))
    except NotFound as exc:
        return _json(404, detail=str(exc))
    try:
        real = access.resolve_writable(
            target.real, ctx.labs, ctx.workspace, ctx.desc, target.plugins
        )
    except access.AccessError:
        try:
            real = access.resolve_overridable(target.real, ctx.labs, ctx.workspace, ctx.desc)
        except access.AccessError:
            return _json(403, detail=f"{form.get('path', '')} has no draft the studio may remove")
    if not _belongs_to_route(ctx, lab_id, target, real) or target.viewer:
        return _json(403, detail=f"{form.get('path', '')} is not a file of {lab_id}")
    drafts.discard_draft(real)
    return _json(200, draft=False)


def _validate(request: Request, lab_id: str, form: Mapping[str, str]) -> Response:
    got = _writable(request, lab_id, form)
    if isinstance(got, JSONResponse):
        return got
    target, real = got
    found = drafts.validate(
        form.get("text", ""),
        target.schema,
        json_file=real.suffix.lower() == ".json",
        plain=target.plain,
        secrets=target.secrets,
    )
    return _json(200, issues=_issues(found))


def _save(request: Request, lab_id: str, form: Mapping[str, str]) -> Response:
    got = _writable(request, lab_id, form)
    if isinstance(got, JSONResponse):
        return got
    target, real = got
    try:
        result = drafts.save(
            real,
            form.get("text", ""),
            base_sha=form.get("base_sha", ""),
            schema=target.schema,
            plain=target.plain,
            secrets=target.secrets,
        )
    except drafts.InvalidError as exc:
        return _json(422, issues=_issues(exc.issues))
    except drafts.ConflictError as exc:
        # the card shows the disk text on the page, so its secret values are cut first
        shown = secrets.mask_text(exc.disk_text, target.secrets)
        return _json(409, disk_text=shown, sha=drafts.file_sha(real))
    if lab_id == EXPERIMENT_ID:
        from fabricgym_studio.experiment_routes import validate_record

        # saved either way, as `create` keeps a refused record: the editor shows the problems
        return _json(200, sha=result.sha, check=validate_record(request, form.get("path", "")))
    return _json(200, sha=result.sha)


def register(app: FastAPI) -> None:
    app.state.lab_file_hooks = {}

    @app.get("/labs/{lab_id}/file", response_class=HTMLResponse, response_model=None)
    def file_page(
        request: Request, lab_id: str, path: str = "", override: str = "", at: str = ""
    ) -> Response:
        return _file_page(request, lab_id, path, override=override == "1", at=at)

    @app.get("/labs/{lab_id}/choices", response_model=None)
    def file_choices(request: Request, lab_id: str, path: str = "", override: str = "") -> Response:
        return _choices(request, lab_id, path, override == "1")

    @app.get("/labs/{lab_id}/raw", response_model=None)
    def raw_file(request: Request, lab_id: str, path: str = "", download: bool = False) -> Response:
        return _raw(request, lab_id, path, download)

    for route, handler in (
        ("draft", _draft),
        ("draft/discard", _discard),
        ("validate", _validate),
        ("save", _save),
    ):
        _post(app, route, handler)


def _post(app: FastAPI, route: str, handler: Any) -> None:
    @app.post(f"/labs/{{lab_id}}/{route}", response_model=None, name=f"lab_file_{route}")
    async def post(request: Request, lab_id: str) -> Response:
        form = await _form(request)
        response: Response = await run_in_threadpool(handler, request, lab_id, form)
        return response
