"""The Methodologies and Experiments pages:
installed methodologies, the experiments derived from runs and records, and each
experiment's slots filled by their policies, with the chosen runs handed to
compare's Reports tab."""

from __future__ import annotations

import functools
import hashlib
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import yaml
from fabricgym import installation
from fabricgym.methodologies import (
    Experiment,
    ExperimentSetup,
    FilledSlot,
    Methodology,
    SelectionError,
    group_experiments,
    methodology_source,
    records_fingerprint,
)
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from fabricgym_studio.daemon import EXPERIMENTS_STATE_DIR
from fabricgym_studio.lab.commands import (
    BusyError,
    CommandRunner,
    LoggedRun,
    Run,
    stopped_by_namespace_change,
)
from fabricgym_studio.lab.pipelines import DEPLOYED, DESTROYED, file_label, scan
from fabricgym_studio.lab_page_routes import _position, command_view
from fabricgym_studio.lab_routes import LabContext, LabSetupError, lab_context
from fabricgym_studio.security import CHANGE_LAB, EDIT_FILES, RUN_COMMANDS, access
from fabricgym_studio.tasks import NAMESPACE_CHANGED_NOTE, TaskView, task_json

CORE_DISTRIBUTION = "fabricgym"
CORE_HEADING = "FabricGym core"
UNKNOWN_HEADING = "Other"
CREATE_TIMEOUT_S = 120


def experiments(request: Request) -> list[Experiment]:
    """Every experiment in the results tree, in `group_experiments` order;
    recomputed only when a run's fingerprint, the installed methodologies or a
    record or event log change."""
    app = request.app
    registry = app.state.methodologies
    entries = app.state.service.entries()
    root = Path(app.state.results_root)
    key = (
        tuple(sorted(e.fingerprint for e in entries)),
        tuple(registry.names()),
        records_fingerprint(root),
    )
    cache: dict = app.state.experiment_cache
    if key not in cache:
        cache.clear()
        cache[key] = group_experiments(registry, entries, root)
    found: list[Experiment] = cache[key]
    return found


def href(experiment: Experiment) -> str:
    return f"/experiment/{quote(experiment.methodology_id, safe='')}/{experiment.key}"


def _title(experiment: Experiment) -> str:
    m = experiment.methodology
    return m.title if m else experiment.methodology_id


def chips_for(request: Request, run_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    """Per run id, the experiments it belongs to, as link chips."""
    wanted = set(run_ids)
    out: dict[str, list[dict[str, Any]]] = {}
    for experiment in experiments(request):
        for member in experiment.members:
            if member.run_id in wanted:
                out.setdefault(member.run_id, []).append(
                    {
                        "href": href(experiment),
                        "title": _title(experiment),
                        "label": experiment.name,
                        "runs": len(experiment.members),
                    }
                )
    return out


def _when(iso: str) -> str:
    return iso[:19].replace("T", " ") if iso else ""


def _find(request: Request, methodology_id: str, key: str) -> Experiment:
    for experiment in experiments(request):
        if experiment.methodology_id == methodology_id and experiment.key == key:
            return experiment
    raise HTTPException(404, f"no experiment {methodology_id}/{key} in these results")


def _report_link(experiment: Experiment, chosen: list[str]) -> str | None:
    """Only a complete experiment, of a methodology that names a report, links to it."""
    report = experiment.methodology.report if experiment.methodology else None
    if report is None or experiment.status != "complete":
        return None
    if len(chosen) >= 2:
        return "/compare/reports?" + urlencode({"runs": ",".join(chosen), "report": report})
    if len(chosen) == 1:
        return f"/run/{quote(chosen[0], safe='')}/reports"
    return None


def _value_text(value: Any) -> str:
    """A record value in words: a list's items by commas, a mapping's pairs by spaces."""
    if isinstance(value, Mapping):
        return " ".join(f"{k} {_value_text(v)}" for k, v in value.items())
    if isinstance(value, list | tuple):
        return ", ".join(_value_text(v) for v in value)
    return str(value)


def _trigger_text(trigger: Any) -> str:
    """When an impairment applies: from the run's start, or the anchor it waits for."""
    anchor = (trigger or {}).get("anchor") if isinstance(trigger, Mapping) else None
    kind = anchor.get("kind") if isinstance(anchor, Mapping) else None
    if kind is None:
        return ""
    return "from the run's start" if kind == "run_start" else f"at {str(kind).replace('_', ' ')}"


def impairment_lines(impairments: Iterable[Mapping[str, Any]]) -> list[str]:
    """The impairments in words, one line per kind and settings, listing where each applies:
    ``clab-rate rate 1gbit, from the run's start, on 2 places: leaf1 eth1, spine2 eth2``."""
    groups: dict[tuple[str, str], list[str]] = {}
    for i in impairments:
        head = " ".join(
            t for t in (str(i.get("kind", "")), _value_text(i.get("params") or {})) if t
        )
        when = _trigger_text(i.get("trigger"))
        target = i.get("target") or {}
        # A target reads as its values ("leaf1 eth1"): the keys are the kind's own fields.
        where = (
            " ".join(_value_text(v) for v in target.values())
            if isinstance(target, Mapping)
            else _value_text(target)
        ) or str(i.get("name", ""))
        groups.setdefault((head, when), []).append(where)
    lines = []
    for (head, when), places in groups.items():
        on = (
            f"on {len(places)} places: {', '.join(places)}"
            if len(places) > 1
            else f"on {places[0]}"
        )
        lines.append(", ".join(t for t in (head, when, on) if t))
    return lines


def _setup_view(experiment: Experiment) -> dict[str, Any] | None:
    """What the Setup card draws from the record: the preset's title and description (when
    the record came from one the methodology still ships), the target, the parameters, the
    impairments in words and the extra run arguments."""
    setup: ExperimentSetup | None = experiment.setup
    if setup is None:
        return None
    presets = experiment.methodology.presets if experiment.methodology else ()
    preset = next((p for p in presets if p.name == setup.preset), None)
    return {
        "target": setup.target,
        "preset": preset,
        "preset_name": setup.preset,
        "params": [(k, _value_text(v)) for k, v in setup.params.items()],
        "impairments": impairment_lines(setup.impairments),
        "run_args": " ".join(setup.run_args),
        "path": str(setup.path) if setup.path else None,
        # core freezes the record on the first run; before it, the editor may change it
        "editable": record_editable(experiment),
    }


def record_editable(experiment: Experiment) -> bool:
    """Whether the experiment's record may still be edited: it has a record, its methodology
    is installed (the editor checks against its schema), and it has never run."""
    setup = experiment.setup
    return (
        setup is not None
        and setup.path is not None
        and experiment.methodology is not None
        and experiment.status == "created"
    )


def record_href(name: str) -> str:
    """The editor page of the experiment ``name``'s record (lab_file_routes, id ``experiment``)."""
    return f"/labs/experiment/file?path={quote(name, safe='')}"


def has_choice(slots: Iterable[FilledSlot]) -> bool:
    """Whether any slot offers a choice: two or more finished runs to pick from or to keep.
    Without one, the page lists the slots and has no Apply Choices."""
    return any(len(f.candidates) >= 2 for f in slots)


def _heading(distribution: str | None) -> str:
    if distribution is None:
        return UNKNOWN_HEADING
    return CORE_HEADING if distribution == CORE_DISTRIBUTION else distribution


def run_id_for(name: str) -> str:
    """The command runner's key for the experiment ``name``: 16 hex characters of its hash
    (a runner key is hex, and an experiment name is not)."""
    return hashlib.sha256(name.encode()).hexdigest()[:16]


def validate_id_for(name: str) -> str:
    """The runner's key for validating the experiment ``name``'s record after an edit."""
    return run_id_for("validate\0" + name)


def _problems(output: str) -> list[str]:
    """Core's refusals from a command's output: its ``error:`` lines, else the whole text."""
    lines = [ln.removeprefix("error: ") for ln in output.splitlines() if ln.startswith("error: ")]
    return lines or ([output.strip()] if output.strip() else [])


def validate_record(request: Request, name: str) -> dict[str, Any]:
    """Run ``fabricgym experiment validate <name>`` after the record was saved, and say what
    it found: ``ok`` True (it passes), False (``problems`` are core's refusals) or None (it
    did not run, and ``problems`` says why)."""

    def not_run(why: str) -> dict[str, Any]:
        return {"ok": None, "problems": [why]}

    if (refused := access(request).why_not(RUN_COMMANDS)) is not None:
        return not_run(refused)
    if name.startswith("-"):
        return not_run("An experiment named with a leading dash cannot be validated here.")
    try:
        ctx = lab_context(request)
        runner = experiment_runner(request.app)
    except LabSetupError as exc:
        return not_run(str(exc))
    argv = ["experiment", "validate", name]
    try:
        run = runner.start(validate_id_for(name), "validate", argv, cwd=ctx.workspace, label=name)
    except BusyError:
        return not_run(f"{name} is already being validated.")
    if run.wait(CREATE_TIMEOUT_S) is None:
        return not_run(f"Validating {name} is still running after {CREATE_TIMEOUT_S} s.")
    if run.returncode == 0:
        return {"ok": True, "problems": []}
    problems = _problems(run.output())
    if stopped_by_namespace_change(run, ctx.desc.plugin_namespace_changed_exit):
        problems.append(NAMESPACE_CHANGED_NOTE)
    return {"ok": False, "problems": problems}


def create_id_for(name: str) -> str:
    """The runner's key for creating the experiment ``name``: its own, so a refused or
    repeated Create never touches the experiment's run record or log (still 16 hex)."""
    return run_id_for("create\0" + name)


def can_create(request: Request) -> str | None:
    """None when this request may create an experiment (it writes a record and validates the
    target), else why not (security.access, RUN_COMMANDS)."""
    return access(request).why_not(RUN_COMMANDS)


def can_run(request: Request) -> str | None:
    """None when this request may run an experiment (its impairments change the lab), else
    why not (security.access, CHANGE_LAB)."""
    return access(request).why_not(CHANGE_LAB)


def experiment_runner(app: FastAPI) -> CommandRunner:
    """The runner of experiment commands, kept in ``app.state.experiment_runner`` for the
    current installation's bootstrap directory and replaced if that directory changes. Its
    state is ``<bootstrap>/studio-experiments``, so its logs never mix with the labs'."""
    try:
        state_dir = installation.current().bootstrap_dir / EXPERIMENTS_STATE_DIR
    except installation.InstallationError as exc:
        raise LabSetupError(str(exc)) from exc
    runner: CommandRunner | None = app.state.experiment_runner
    if runner is None or runner.state_dir != state_dir:
        runner = CommandRunner(state_dir, prefix=app.state.lab_command)
        app.state.experiment_runner = runner
    return runner


def _current_run(app: FastAPI, name: str) -> Run | LoggedRun | None:
    """The experiment's running or last `experiment run`, from this process or, after a
    restart, from its log; None when it has none or the installation is unusable. The runner's
    key is not Create's (``create_id_for``), and a logged record of another action is no run."""
    try:
        runner = experiment_runner(app)
    except LabSetupError:
        return None
    key = run_id_for(name)
    current = runner.get(key) or runner.last_logged(key)
    return current if current is not None and current.action == "run" else None


def by_name_href(name: str, query: str = "") -> str:
    """The page of the experiment called ``name``, whatever its key is now: a created
    experiment's key hashes its name alone, and its first run changes it."""
    return f"/experiments/by-name/{quote(name, safe='')}" + (f"?{query}" if query else "")


def _namespace_exit(request: Request, run: Run | LoggedRun) -> int | None:
    """The exit code the installation description publishes for a plugin namespace change,
    asked only of a run that ended in failure (so a poll of a running one reads nothing),
    from the same context Create and Validate read it from; None when there is no usable
    description or it publishes none."""
    if run.returncode is None or run.returncode == 0:
        return None
    try:
        return lab_context(request).desc.plugin_namespace_changed_exit
    except LabSetupError:
        return None


def run_task(
    name: str, run: Run | LoggedRun, after: int = 0, namespace_exit: int | None = None
) -> TaskView:
    """The experiment ``name``'s run as its task panel draws it (the lab's ``command_view``),
    polling the by-name progress partial, which stays valid when the first run changes the
    experiment's key. It has no final URL: the panel ends in place, and its done event
    redraws the page's header and body through ``by_name_href``."""
    return command_view(
        run,
        after,
        id=f"experiment-{run_id_for(name)}",
        title=f"Run {name}",
        icon="play",
        progress_url=f"/partials/experiments/by-name/{quote(name, safe='')}/run/progress"
        f"?run={quote(run.id, safe='')}",
        final_url=None,
        namespace_exit=namespace_exit,
    )


# The C loader when PyYAML has it: deployed files run to megabytes.
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


@functools.lru_cache(maxsize=256)
def _deployed_state(path: str, mtime_ns: int, size: int) -> tuple[bool, object]:
    """Whether a deployed file parses, and its ``state``. Cached on the file's mtime and
    size (the key's only job), so a page load parses only files that changed since."""
    try:
        data = yaml.load(Path(path).read_text(), Loader=_YAML_LOADER)
    except (OSError, ValueError, yaml.YAMLError):
        return False, None
    if data is None:
        return True, None
    if not isinstance(data, dict):
        return False, None
    return True, data.get("state")


def _targets(ctx: LabContext) -> list[dict[str, str]]:
    """The deployed topologies (a destroyed one is no target) of every lab, as options
    ``{value, label, text}``: ``value`` is what `fabricgym experiment create --target` takes,
    the file's label, which core resolves across every lab, or, when two labs hold the same
    label (core would refuse it as ambiguous), the file's absolute path; ``text`` names the
    lab each comes from."""
    found: list[tuple[str, Path, str]] = []
    for lab in ctx.labs:
        if lab.problem is not None:
            continue
        for f in scan(lab, ctx.desc):
            if f.kind is None or f.kind.kind != DEPLOYED:
                continue
            try:
                stat = f.path.stat()
            except OSError:
                continue
            readable, state = _deployed_state(str(f.path), stat.st_mtime_ns, stat.st_size)
            if readable and state != DESTROYED:
                found.append((file_label(f, ctx.desc), f.path, lab.name))
    counts = Counter(label for label, _, _ in found)
    return [
        {
            "label": label,
            "value": label if counts[label] == 1 else str(path),
            "text": f"{label} ({lab_name})",
        }
        for label, path, lab_name in found
    ]


def _preset_rows(
    methodology: Methodology, targets: list[dict[str, str]], form: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Each preset's Create form, with what it sets (the Setup card's rendering), so the
    values are seen before the record that holds them is written."""
    rows = []
    for preset in methodology.presets:
        stem = Path(preset.fabric).stem if preset.fabric else None
        default = next((t["value"] for t in targets if t["label"] == stem), None)
        mine = form if form and form["preset"] == preset.name else None
        rows.append(
            {
                "preset": preset,
                "params": [(k, _value_text(v)) for k, v in preset.params.items()],
                "impairments": impairment_lines(preset.impairments),
                "action": f"/methodologies/{quote(methodology.id, safe='')}/presets/"
                f"{quote(preset.name, safe='')}/create",
                "targets": targets,
                "selected": mine["target"] if mine else default,
                "name": mine["name"] if mine else "",
                "error": mine["error"] if mine else None,
            }
        )
    return rows


def _source(registry: Any, methodology: Methodology) -> Path | None:
    """The file a methodology with presets is written in, to say where to change them; None
    for one without presets, or one no entry point published."""
    if not methodology.presets:
        return None
    try:
        return methodology_source(methodology.id, registry)
    except (ValueError, OSError, ImportError):
        return None


def _render(request: Request, name: str, context: dict) -> HTMLResponse:
    response: HTMLResponse = request.app.state.templates.TemplateResponse(
        request, name, {"active": "methodologies", **context}
    )
    return response


def register(app: FastAPI) -> None:
    app.state.experiment_runner = None

    def methodologies_page(
        request: Request, form: dict[str, Any] | None = None, status: int = 200
    ) -> HTMLResponse:
        registry = request.app.state.methodologies
        targets: list[dict[str, str]] = []
        if any(m.presets for m in registry.all()):
            try:
                targets = _targets(lab_context(request))
            except LabSetupError:
                pass  # no usable installation: the presets show their empty state
        counts: dict[str, int] = {}
        for experiment in experiments(request):
            counts[experiment.methodology_id] = counts.get(experiment.methodology_id, 0) + 1
        by_plugin: dict[str, list[dict[str, Any]]] = {}
        for m in registry.all():
            origin = registry.origins.get(m.id) or None
            by_plugin.setdefault(_heading(origin), []).append(
                {
                    "title": m.title,
                    "id": m.id,
                    "experiments": counts.get(m.id, 0),
                    "href": "/experiments?" + urlencode({"methodology": m.id}),
                    "presets": _preset_rows(m, targets, form),
                    "source": str(source) if (source := _source(registry, m)) else None,
                }
            )
        order = sorted(by_plugin, key=lambda h: (h != CORE_HEADING, h == UNKNOWN_HEADING, h))
        response = _render(
            request,
            "methodologies.html",
            {
                "plugins": [(h, by_plugin[h]) for h in order],
                "create_refused": can_create(request),
            },
        )
        response.status_code = status
        return response

    app.get("/methodologies", response_class=HTMLResponse)(methodologies_page)

    @app.post("/methodologies/{methodology_id}/presets/{preset}/create")
    def create_from_preset(
        request: Request,
        methodology_id: str,
        preset: str,
        name: str = Form(""),
        target: str = Form(""),
    ) -> Response:
        registry = request.app.state.methodologies
        # the registry raises for an unknown id; a missing methodology is the client's 404
        methodology = registry.get(methodology_id) if methodology_id in registry.names() else None
        found = [p for p in (methodology.presets if methodology else ()) if p.name == preset]
        if methodology is None or not found:
            raise HTTPException(404, f"no preset {preset} of {methodology_id}")
        name = name.strip()
        form = {"preset": preset, "name": name, "target": target, "error": None}

        def refuse(message: str, status: int = 422) -> HTMLResponse:
            form["error"] = message
            return methodologies_page(request, form, status)

        if (refused := can_create(request)) is not None:
            return refuse(refused, 403)
        if not name or name.startswith("-"):
            return refuse("Give the experiment a name that does not start with a dash.")
        try:
            ctx = lab_context(request)
            runner = experiment_runner(request.app)
        except LabSetupError as exc:
            return refuse(str(exc))
        if target not in {t["value"] for t in _targets(ctx)}:
            return refuse("Choose one of the deployed topologies.")
        # A web form shows the refusal and writes nothing (core's experiments design):
        # without the flag core keeps a refused record, for a CLI operator to edit.
        argv = [
            "experiment", "create", methodology_id, "--preset", preset,
            "--name", name, "--target", target, "--discard-on-failure",
        ]  # fmt: skip
        try:
            run = runner.start(create_id_for(name), "create", argv, cwd=ctx.workspace, label=name)
        except BusyError:
            return refuse(f"{name} is already being created.")
        if run.wait(CREATE_TIMEOUT_S) is None:
            return refuse(
                f"Creating {name} is still running after {CREATE_TIMEOUT_S} s. "
                "Check Experiments before trying again."
            )
        if run.returncode != 0:
            message = run.output().strip() or f"The command failed ({run.returncode})."
            if stopped_by_namespace_change(run, ctx.desc.plugin_namespace_changed_exit):
                message = f"{message}\n{NAMESPACE_CHANGED_NOTE}"
            return refuse(message)
        for experiment in experiments(request):
            if experiment.name == name and experiment.methodology_id == methodology_id:
                return RedirectResponse(href(experiment), status_code=303)
        return RedirectResponse("/experiments?" + urlencode({"methodology": methodology_id}), 303)

    @app.get("/experiments", response_class=HTMLResponse)
    def experiments_page(request: Request, methodology: str = "") -> HTMLResponse:
        rows = [
            {
                "href": href(e),
                "name": e.name,
                "label": e.label,
                "methodology": _title(e),
                "installed": e.methodology is not None,
                "runs": len(e.members),
                "filled": sum(1 for f in e.slots if f.candidates),
                "slots": len(e.slots),
                "status": e.status,
                "start": _when(e.start),
            }
            for e in experiments(request)
            if not methodology or e.methodology_id == methodology
        ]
        return _render(
            request,
            "experiments.html",
            {"rows": rows, "methodology": methodology},
        )

    def output(
        request: Request,
        experiment: Experiment,
        error: str | None = None,
        status: int = 200,
        started: bool = False,
    ) -> HTMLResponse:
        current = _current_run(request.app, experiment.name)
        response = request.app.state.templates.TemplateResponse(
            request,
            "_experiment_output.html",
            {
                "task": run_task(experiment.name, current, 0, _namespace_exit(request, current))
                if current
                else None,
                "error": error,
                "argv": " ".join(current.argv) if current and current.argv else "",
            },
            status_code=status,
        )
        if started:
            response.headers["HX-Trigger"] = "experiment-changed"
        return response  # type: ignore[no-any-return]

    @app.post("/experiment/{methodology_id}/{key}/run")
    def run_experiment(
        request: Request, methodology_id: str, key: str, name: str = Form("")
    ) -> Response:
        experiment = _find(request, methodology_id, key)
        if (refused := can_run(request)) is not None:
            return output(request, experiment, refused, 403)
        if name != experiment.name or not experiment.has_record or experiment.methodology is None:
            raise HTTPException(404, f"no runnable experiment {name}")
        if experiment.name.startswith("-"):
            return output(
                request, experiment, "An experiment named with a leading dash cannot be run.", 422
            )
        try:
            ctx = lab_context(request)
            runner = experiment_runner(request.app)
        except LabSetupError as exc:
            return output(request, experiment, str(exc), 409)
        argv = ["experiment", "run", experiment.name]
        try:
            runner.start(run_id_for(experiment.name), "run", argv, cwd=ctx.workspace, label=name)
        except BusyError:
            return output(
                request,
                experiment,
                f"{experiment.name} is already running; wait for it to finish.",
                409,
            )
        if "hx-request" in request.headers:
            return output(request, experiment, started=True)
        return RedirectResponse(href(experiment), status_code=303)

    @app.get("/experiments/by-name/{name}")
    def experiment_by_name(request: Request, name: str) -> Response:
        """303 to the page of the experiment called ``name`` (the one with a record, then the newest
        start, when several groups share the name), keeping the query. An htmx request (the run panel's redraw) gets
        the page itself, with HX-Replace-Url."""
        found = [e for e in experiments(request) if e.name == name]
        if not found:
            raise HTTPException(404, f"no experiment {name} in these results")
        newest = max(found, key=lambda e: (e.has_record, e.start))
        query = request.url.query
        target = href(newest) + (f"?{query}" if query else "")
        if "hx-request" not in request.headers:
            return RedirectResponse(target, status_code=303)
        # A redraw: the page itself, and the address bar becomes its current URL (a redirect
        # could not carry HX-Replace-Url), so a reload does not land on the old key.
        page = experiment_page(request, newest.methodology_id, newest.key)
        page.headers["HX-Replace-Url"] = target
        return page

    @app.get("/partials/experiments/by-name/{name}/run/progress", response_model=None)
    def run_progress(
        request: Request, name: str, after: str = "", run: str = ""
    ) -> dict | Response:
        """The progress document of the experiment's run panel (tasks.py ``task_json``), as
        the lab's: 404 when it has no run, 409 when ``run`` names another run than the
        current one. It only reads."""
        current = _current_run(request.app, name)
        if current is None:
            raise HTTPException(404, f"no run of {name}")
        if run and run != current.id:
            return Response(status_code=409)
        doc = task_json(
            run_task(name, current, _position(after), _namespace_exit(request, current)), request
        )
        return {**doc, "run": current.id}

    @app.get("/experiment/{methodology_id}/{key}", response_class=HTMLResponse)
    def experiment_page(request: Request, methodology_id: str, key: str) -> Response:
        experiment = _find(request, methodology_id, key)
        query = request.query_params
        if "apply" in query:
            # The form's own fields: one radio per pick slot, a box per kept combined
            # run. Turn them into the canonical overrides and send the browser there.
            pick_params: list[str] = []
            drop_params: list[str] = []
            keep = set(query.getlist("keep"))
            for filled in experiment.slots:
                if filled.slot.policy == "pick":
                    radio = query.get(f"pick-{filled.slot.id}")
                    if radio and radio not in filled.default():
                        pick_params.append(f"{filled.slot.id}:{radio}")
                else:
                    drop_params += [m.run_id for m in filled.candidates if m.run_id not in keep]
            params = [("pick", p) for p in pick_params] + [("drop", d) for d in drop_params]
            target = href(experiment) + ("?" + urlencode(params) if params else "")
            return RedirectResponse(target, status_code=303)
        picks: dict[str, str] = {}
        for value in query.getlist("pick"):
            slot_id, sep, run_id = value.partition(":")
            if not sep or not slot_id or not run_id:
                raise HTTPException(400, f"pick must be <slot>:<run>, got {value!r}")
            picks[slot_id] = run_id
        drops = set(query.getlist("drop"))
        try:
            chosen = experiment.choose(picks=picks, drops=drops)
        except SelectionError as exc:
            raise HTTPException(400, str(exc)) from None
        chosen_set = set(chosen)
        slots = [
            {
                "slot": f.slot,
                "candidates": [
                    {"m": m, "when": _when(m.started), "chosen": m.run_id in chosen_set}
                    for m in f.candidates
                ],
                "others": [{"m": m, "when": _when(m.started)} for m in f.others],
            }
            for f in experiment.slots
        ]
        installed = experiment.methodology is not None
        current = _current_run(request.app, experiment.name)
        setup = _setup_view(experiment)
        return _render(
            request,
            "experiment.html",
            {
                "experiment": experiment,
                "methodology_title": _title(experiment),
                "installed": installed,
                "subtitle": experiment.label if experiment.label != experiment.name else "",
                "slots": slots,
                "has_choice": has_choice(experiment.slots),
                "setup": setup,
                "edit_record": record_href(experiment.name)
                if setup and setup["editable"] and access(request).can(EDIT_FILES)
                else None,
                "setup_folded": bool(experiment.members) or current is not None,
                "run_label": f"Run on {setup['target']}" if setup and setup["target"] else "Run",
                "members": [{"m": m, "when": _when(m.started)} for m in experiment.members],
                "unslotted": [{"m": m, "when": _when(m.started)} for m in experiment.unslotted],
                "chosen": chosen,
                "report_link": _report_link(experiment, chosen),
                "self_href": href(experiment),
                "redraw_url": by_name_href(experiment.name, request.url.query),
                "task": run_task(experiment.name, current, 0, _namespace_exit(request, current))
                if current
                else None,
                "argv": " ".join(current.argv) if current and current.argv else "",
                "error": None,
                "can_run": can_run(request) is None
                and installed
                and experiment.has_record
                and experiment.status != "complete",
                "run_active": isinstance(current, Run) and not current.ended,
                "start": _when(experiment.start),
            },
        )
