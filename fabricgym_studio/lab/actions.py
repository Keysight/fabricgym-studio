"""Which description command a lab page action runs, and its argument list from the form.

The page's buttons name an action (``build``, ``discover``, ``deploy``, ``cleanup``,
``scaffold``) and the names of the files it acts on. The command comes from the description by
kind (build is the bound kind's producer, deploy the deployed kind's, cleanup its teardown, and
so on); the names must be those of files the lab holds (or, for a scaffold, a new name checked
against the part pattern); the argument list is rebuilt from them on every request, and a
client never sends one. A confirmation carries ``confirm_token`` of the list it showed, and the
run refuses an action that needs one unless the list it rebuilds has that same token.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from fabricgym_studio.lab.commands import build_argv
from fabricgym_studio.lab.description import Command, Description, Kind, kind_words
from fabricgym_studio.lab.labs import Lab
from fabricgym_studio.lab.pipelines import (
    BOUND,
    DEPLOYED,
    DISCOVERED,
    SITE,
    SPEC,
    LabFile,
    LabView,
    Pipeline,
    default_site,
    file_label,
    new_pipeline_choices,
)
from fabricgym_studio.security import CHANGE_LAB, RUN_COMMANDS

ACTION_PERMISSION = {
    "build": RUN_COMMANDS,
    "discover": RUN_COMMANDS,
    "scaffold": RUN_COMMANDS,
    "deploy": CHANGE_LAB,
    "cleanup": CHANGE_LAB,
    "forget": CHANGE_LAB,
    # A smoke run drives the lab's equipment. Its argv is core's
    # (lab status's smoke_argv), read again by the routes, never built here.
    "smoke": CHANGE_LAB,
    # core's `lab init --type` and `lab remove`: both write inside
    # the lab's own files, and core confines them again.
    "lab-init": RUN_COMMANDS,
    "remove": RUN_COMMANDS,
}
"""The permission each lab page action needs (security.access). A preview writes nothing and
needs none; its Accept runs Build."""


#: What the Workspace lab runs: the teardowns of a deployment made there by the CLI.
WORKSPACE_ACTIONS: Final = frozenset({"cleanup", "forget"})


def permission_for(action: str) -> str | None:
    """The permission ``action`` needs, or None (a preview). An unknown action needs the
    strongest, so a new one is never let through by omission."""
    if action == "preview":
        return None
    return ACTION_PERMISSION.get(action, CHANGE_LAB)


RUN_AT_ONCE = frozenset({"build", "scaffold", "lab-init"})
"""Actions that touch no equipment and run without a confirmation."""


def runs_at_once(action: str, command: Command) -> bool:
    """Whether ``action`` runs without a confirmation: a run-at-once action whose description
    gives it the ``local`` effect. A description that says otherwise gets the confirmation."""
    return action in RUN_AT_ONCE and command.effect == "local"


ACTIONS = (
    "build",
    "preview",
    "discover",
    "deploy",
    "cleanup",
    "forget",
    "scaffold",
    "smoke",
    "lab-init",
    "remove",
)
"""Every lab page action. ``smoke``, ``lab-init`` and ``remove`` are prepared by the routes
from ``lab status``, never by ``prepare``: the first's argument list is core's, the others'
come from the description's lab_commands."""

_TOKEN = re.compile(r"\{(\w+)\}")


def confirm_token(argv: list[str]) -> str:
    """What a confirmation posts to name the exact argument list it showed."""
    return hashlib.sha256("\0".join(argv).encode()).hexdigest()


class ActionError(Exception):
    """The form does not name something this lab can do; the message says why."""


class NameRefused(ActionError):
    """A scaffold's new name is refused: missing, option-like, not a valid part, or taken.
    ``kind`` and ``part`` are the kind it would create and the part the name fills, so the
    page can tell the refusal under the name's field (ui-refinement.md#lab-page)."""

    def __init__(self, message: str, kind: Kind, part: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.part = part


class NotLocalPipeline(ActionError):
    """A build or discover names a fabric and site the lab's own files do not make a pipeline
    of (a spec core pairs with its default site, or a spec and site nothing was built from).
    The routes ask core's ``lab status``, the one authority on what a pipeline is, and prepare
    again with ``reported=True`` only when core reports exactly that pipeline."""

    def __init__(self, message: str, action: str, fabric: str, site: str) -> None:
        super().__init__(message)
        self.action = action
        self.fabric = fabric
        self.site = site


@dataclass(frozen=True)
class Prepared:
    action: str
    command: Command
    argv: list[str]
    label: str | None
    form: dict[str, str]
    """The form values the argument list was built from: posting them again rebuilds it."""
    pipeline: Pipeline | None = None
    deployed: LabFile | None = None
    scaffold_kind: Kind | None = None
    user: dict[str, str] = field(default_factory=dict)
    smoke_preset: bool = True
    """A smoke test's: whether its workload has a smoke preset (else it runs with the
    workload's defaults), as its confirmation says."""


def command_for(desc: Description, action: str, kind: str | None = None) -> Command | None:
    """The description's command for ``action``, or None when the description has none.

    ``kind`` names the authored kind for ``scaffold``.
    """
    try:
        if action == "build":
            return desc.kind(BOUND).producer
        if action == "preview":
            return desc.kind(BOUND).preview
        if action == "discover":
            return desc.kind(DISCOVERED).producer
        if action == "deploy":
            return desc.kind(DEPLOYED).producer
        if action == "cleanup":
            return desc.kind(DEPLOYED).teardown
        if action == "forget":
            return desc.kind(DEPLOYED).forget
        if action == "scaffold" and kind is not None:
            k = desc.kind(kind)
            return k.scaffold if k.origin == "authored" else None
    except KeyError:
        return None
    return None


def scaffold_kinds(desc: Description) -> list[tuple[Kind, str]]:
    """Authored kinds with a scaffold whose first pattern has exactly one part, with that part."""
    out: list[tuple[Kind, str]] = []
    for k in desc.kinds:
        if k.origin != "authored" or k.scaffold is None or not k.patterns:
            continue
        parts = _TOKEN.findall(k.patterns[0].path)
        if len(parts) == 1:
            out.append((k, parts[0]))
    return out


def user_placeholders(cmd: Command) -> list[str]:
    return [p.name for p in cmd.placeholders.values() if p.source == "user"]


def path_for(kind: Kind, parts: Mapping[str, str]) -> str | None:
    """The path ``kind`` gives a file with ``parts``: a pattern whose defaults the parts match
    first (so the default site uses its own pattern), then any pattern the parts fill."""
    ordered = sorted(kind.patterns, key=lambda p: not p.defaults)
    for pattern in ordered:
        if any(parts.get(k) != v for k, v in pattern.defaults.items()):
            continue
        names = set(_TOKEN.findall(pattern.path))
        if names <= parts.keys():
            return pattern.format(**{n: parts[n] for n in names})
    return None


def _members(p: Pipeline) -> dict[str, LabFile]:
    files = {SPEC: p.spec, SITE: p.site_file, DISCOVERED: p.discovered, BOUND: p.bound}
    return {k: f for k, f in files.items() if f is not None}


def _pipeline(view: LabView, fabric: str, site: str) -> Pipeline | None:
    return next((p for p in view.pipelines if (p.fabric, p.site) == (fabric, site)), None)


def _reported(files: list[LabFile], desc: Description, fabric: str, site: str) -> Pipeline:
    """The pipeline core reports for ``fabric``/``site``, made of the lab's own spec and site
    files of those names (either may be absent: core may pair a spec with its default site, or
    read the file elsewhere). Nothing is built yet, so it has no bound file."""

    def one(kind: str, part: str, value: str) -> LabFile | None:
        return next(
            (
                f
                for f in files
                if f.kind is not None and f.kind.kind == kind and f.parts.get(part) == value
            ),
            None,
        )

    return Pipeline(
        fabric=fabric,
        site=site,
        label=fabric if site == default_site(desc) else f"{fabric}@{site}",
        spec=one(SPEC, "fabric", fabric),
        site_file=one(SITE, "site", site),
        discovered=one(DISCOVERED, "site", site),
        bound=None,
    )


def _deployed(files: list[LabFile], fabric: str, site: str) -> LabFile | None:
    return next(
        (
            f
            for f in files
            if f.kind is not None
            and f.kind.kind == DEPLOYED
            and f.parts.get("fabric") == fabric
            and f.parts.get("site") == site
        ),
        None,
    )


def _destroyed(view: LabView, f: LabFile) -> bool:
    """Whether the view knows ``f`` (a deployed file) to be destroyed already."""
    linked = (d.destroyed for p in view.pipelines for d in p.deployed if d.file.rel == f.rel)
    unlinked = (u.destroyed for u in view.unlinked_deployed if u.file.rel == f.rel)
    return any(linked) or any(unlinked)


def prepare(
    action: str,
    form: Mapping[str, str],
    lab: Lab,
    desc: Description,
    files: list[LabFile],
    view: LabView,
    *,
    accept: bool = False,
    reported: bool = False,
) -> Prepared:
    """The command ``action`` runs for ``form``, with its argument list.

    Raises ``ActionError`` when the form names nothing this lab has (``NotLocalPipeline`` for
    a build or discover of a pair the lab's files make no pipeline of), and ``ArgvError``
    (from ``build_argv``) when a value fails its declared pattern. ``reported`` says core's
    ``lab status`` reports the form's pipeline (the caller checked): a build or discover of it
    is then prepared from the lab's spec and site files of its names.
    """
    if action not in ACTIONS:
        raise ActionError(f"unknown action {action!r}")
    if action == "smoke":
        raise ActionError(
            "a smoke test runs the argument list lab status gives, not one built here"
        )
    if lab.is_workspace and action not in WORKSPACE_ACTIONS:
        # Pipelines belong in a lab; a deployment made from the workspace (by the CLI) can
        # still be torn down or forgotten here.
        raise ActionError(
            "the Workspace lab runs no pipelines: create, build and deploy them in a lab"
        )
    kind_id = form.get("kind") or None
    cmd = command_for(desc, action, kind_id)
    if cmd is None:
        raise ActionError(f"the installation description has no command to {action}")
    fabric, site = form.get("fabric", ""), form.get("site", "")
    ctx: dict[str, str] = {"lab": str(lab.root)}
    kept: dict[str, str] = {"action": action}
    inputs: dict[str, LabFile] = {}
    pipeline: Pipeline | None = None
    deployed: LabFile | None = None
    scaffold_kind: Kind | None = None
    label: str | None = None

    if action == "scaffold":
        found = next(((k, part) for k, part in scaffold_kinds(desc) if k.kind == kind_id), None)
        if found is None:
            raise ActionError(f"{kind_id!r} is not a kind this lab can create")
        scaffold_kind, part = found
        name = form.get("name", "")
        if not name:
            raise NameRefused("a name is required", scaffold_kind, part)
        if name.startswith("-"):
            raise NameRefused(f"{name!r} would be read as an option", scaffold_kind, part)
        # build_argv refuses it too; checked here, the refusal is known to be the name's.
        if not re.fullmatch(desc.part_pattern, name):
            raise NameRefused(f"{name!r} is not a valid name", scaffold_kind, part)
        if any(
            f.kind is not None and f.kind.kind == scaffold_kind.kind and f.parts.get(part) == name
            for f in files
        ):
            raise NameRefused(
                f"this lab already has a {' '.join(kind_words(scaffold_kind.kind))} named {name!r}",
                scaffold_kind,
                part,
            )
        ctx[part] = name
        kept.update(kind=scaffold_kind.kind, name=name)
    else:
        kept.update(fabric=fabric, site=site)
        ctx.update(fabric=fabric, site=site)
        if action in ("cleanup", "forget"):  # both act on one deployed file, by its label
            deployed = _deployed(files, fabric, site)
            if deployed is None:
                raise ActionError(f"this lab has no deployed file for {fabric!r} at {site!r}")
            label = file_label(deployed, desc)
            if _destroyed(view, deployed):
                raise ActionError(f"{label} is already destroyed")
        else:
            pipeline = _pipeline(view, fabric, site)
            if pipeline is None and reported and action in ("build", "discover"):
                pipeline = _reported(files, desc, fabric, site)
            if pipeline is None and not (
                action == "build" and (fabric, site) in new_pipeline_choices(view)
            ):
                message = f"this lab has no pipeline for {fabric!r} at {site!r}"
                if action in ("build", "discover"):
                    raise NotLocalPipeline(message, action, fabric, site)
                raise ActionError(message)
            if pipeline is not None:
                inputs = _members(pipeline)
                label = pipeline.label
            if action == "discover" and (pipeline is None or pipeline.site_file is None):
                raise ActionError(f"this lab has no site file for {site!r} to discover")
            if action in ("deploy", "preview") and (pipeline is None or pipeline.bound is None):
                raise ActionError(f"this lab has no bound file for {fabric!r} at {site!r}")
        given = form.get("label", "")
        if given:
            ctx["label"] = given  # build_argv refuses one that differs from the derived label
            kept["label"] = given

    user = {n: form[n] for n in user_placeholders(cmd) if form.get(n)}
    kept.update(user)
    argv = build_argv(
        cmd,
        ctx,
        files=inputs,
        user=user,
        part_pattern=desc.part_pattern,
        default_site=default_site(desc),
    )
    if accept:
        if cmd.needs_acceptance is None:
            raise ActionError(f"{action} has no warning to accept")
        argv += list(cmd.needs_acceptance.add_argv)
        kept["accept"] = "1"
    return Prepared(
        action=action,
        command=cmd,
        argv=argv,
        label=label,
        form=kept,
        pipeline=pipeline,
        deployed=deployed,
        scaffold_kind=scaffold_kind,
        user=user,
    )


def plan_argv(prepared: Prepared, lab: Lab, desc: Description) -> list[str] | None:
    """The argument list of the command's plan (cleanup's, forget's), or None when it declares
    none."""
    cmd = prepared.command
    if cmd.plan is None:
        return None
    plan = Command(
        argv=cmd.plan,
        effect=cmd.effect,
        placeholders=cmd.placeholders,
        needs_acceptance=None,
        plan=None,
    )
    ctx = {"lab": str(lab.root)}
    ctx.update({k: prepared.form[k] for k in ("fabric", "site", "label") if prepared.form.get(k)})
    return build_argv(
        plan,
        ctx,
        files={},
        user=prepared.user,
        part_pattern=desc.part_pattern,
        default_site=default_site(desc),
    )
