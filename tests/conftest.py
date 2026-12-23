# First: before Typer or Rich is imported, CLI output becomes plain text.
import tests._plain_cli_output  # noqa: F401, I001

# isort: split
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fabricgym import installation
from fabricgym.reporting import (
    PanelRegistry,
    Report,
    ReportRegistry,
    Section,
    discover_panels,
    discover_reports,
    load_report,
    report_ids,
    sweep_varies,
)
from fabricgym.runs import open_query_service, runs_dir

from tests._skip_gate import pytest_sessionfinish  # noqa: F401
from tests.lab.conftest import install_description


def live_run(base: Path, run_id: str, *, pid: int | None = None) -> Path:
    """A run in progress: an ``.in_progress`` marker naming a live PID, no manifest."""
    run_dir = base / run_id
    run_dir.mkdir(parents=True)
    (base / f".in_progress.{run_id}").write_text(str(pid if pid is not None else os.getpid()))
    return run_dir


def manifest_path(results_root: Path, run_id: str) -> Path:
    """A run's manifest file, found through the public run listing rather than by name."""
    service = open_query_service(results_root, sources=(), roles=())
    try:
        (entry,) = service.entries([run_id])
    finally:
        service.close()
    assert entry.manifest_path is not None, f"run {run_id!r} has no manifest"
    return entry.manifest_path


def patch_manifest(results_root: Path, run_id: str, **keys: Any) -> None:
    """Set ``keys`` in a run's manifest."""
    path = manifest_path(results_root, run_id)
    manifest = json.loads(path.read_text())
    manifest.update(keys)
    path.write_text(json.dumps(manifest))


def saved_report(directory: Path, stem: str, html: str, **sidecar: Any) -> None:
    """A rendered report as ``generate`` leaves it: ``<stem>.html`` and its sidecar.

    No public helper writes a sidecar with a chosen verdict, so this is the one
    place the dashboard's tests name the sidecar file (allowed by name in
    ``test_public_imports``)."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{stem}.html").write_text(html)
    (directory / f"{stem}.sidecar.json").write_text(json.dumps(sidecar))


def installed_reports(*extra: Report) -> ReportRegistry:
    """A fresh registry with every installed report plus ``extra``, for
    ``make_client(report_registry=...)``."""
    registry = discover_reports(ReportRegistry())
    for report in extra:
        registry.register(report)
    return registry


_ISOLATED_ENV = ("HOME", "FABRICGYM_BOOTSTRAP_DIR")


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory):
    """No test reads or writes the developer's own profile files or installation.

    ``HOME`` and ``FABRICGYM_BOOTSTRAP_DIR`` (core's installation lookup, which the
    route code runs through ``installation.current()``) point at fresh tmp paths, so
    ``~/.fabricgym`` cannot be found, and a ``fabricgym setup`` that a test runs cannot
    rewrite it. A test that fakes ``installation.current`` is unaffected. No test needs
    the real environment, so there is no opt-out.

    Deliberately not built on ``monkeypatch``: requesting it from an autouse
    fixture would change its teardown order against other fixtures' (see
    ``test_package.py``)."""
    saved = {name: os.environ.get(name) for name in _ISOLATED_ENV}
    os.environ["HOME"] = str(tmp_path_factory.mktemp("home"))
    os.environ["FABRICGYM_BOOTSTRAP_DIR"] = str(tmp_path_factory.mktemp("bootstrap"))
    yield
    for name, value in saved.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def build_app(root: Path, panels=None, row_cap=100_000, sources=(), **app_kwargs):
    """The app ``make_client`` wraps, over the results root ``root``: ``runs_dir(root)``
    made, the installed panels (or ``panels``), a query service over ``sources`` capped
    at ``row_cap`` rows. ``app_kwargs`` go to ``create_app``."""
    import chdb  # noqa: F401  (a hard import: without it the app cannot build its query service)

    from fabricgym_studio.app import create_app

    runs_dir(root).mkdir(parents=True, exist_ok=True)
    if panels is None:
        registry = discover_panels(PanelRegistry())
    else:
        registry = PanelRegistry()
        for panel in panels:
            registry.register(panel)
    service = open_query_service(root, sources=sources, roles=(), row_cap=row_cap)
    return create_app(
        root,
        service=service,
        panel_registry=registry,
        extra_hosts=("testserver",),
        **app_kwargs,
    )


@pytest.fixture
def make_client(tmp_path):
    """``make_client(panels=None, row_cap=100_000, root=None, sources=(), **app_kwargs)`` ->
    TestClient over the results root ``root`` (default ``tmp_path``); tests build
    their runs in ``runs_dir(root)``, and reports and compare renders land in
    ``root / "reports"``. ``sources`` are the query service's source specs
    (none by default). ``app_kwargs`` go to ``create_app``."""
    from fastapi.testclient import TestClient

    made = []

    def make(panels=None, row_cap=100_000, root=None, sources=(), **app_kwargs):
        root = tmp_path if root is None else root
        client = TestClient(build_app(root, panels, row_cap, sources, **app_kwargs))
        client.__enter__()
        made.append(client)
        return client

    yield make
    for client in made:
        client.__exit__(None, None, None)


def editor_text(page: str) -> str:
    """The SQL page's editor text (its textarea), HTML-unescaped: the query it opened
    with, not the sidebar's table names."""
    import html
    import re

    match = re.search(r'<textarea id="sql-editor"[^>]*>(.*?)</textarea>', page, re.S)
    assert match, "no SQL editor"
    return html.unescape(match.group(1))


@pytest.fixture
def utc():
    """Times render in the host's zone (run ids are stamped in it): pin it to UTC, then
    restore it. It sets and restores ``TZ`` itself, so a test may still move the zone with
    its own ``monkeypatch``: that teardown runs first, then this one re-reads the zone."""
    before = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    yield
    if before is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = before
    time.tzset()


@pytest.fixture
def workspace(tmp_path, monkeypatch) -> Path:
    """A workspace holding the fixture description, which ``installation.current`` returns,
    with no plugin hooks and none of the fake ``fabricgym``'s FAKE_* settings."""
    ws = tmp_path / "ws"
    boot = tmp_path / "boot"
    (ws / "config").mkdir(parents=True)
    (ws / "fabric").mkdir()
    boot.mkdir()
    install_description(ws)
    monkeypatch.setattr(
        installation, "current", lambda: SimpleNamespace(workspace=ws, bootstrap_dir=boot)
    )
    monkeypatch.setattr("fabricgym_studio.lab_routes.version_warning", lambda d: None)
    monkeypatch.setattr("fabricgym_studio.lab_page_routes.discover_hooks", lambda: ({}, []))
    for name in ("FAKE_MODE", "FAKE_EXIT", "FAKE_STDOUT", "FAKE_STDOUT_BY", "FAKE_GATE"):
        monkeypatch.delenv(name, raising=False)
    return ws


# A stand-in for "a report that renders": it applies to a run whose manifest carries a
# varying message-size sweep and is refused (by core's own ``check``) on a run without one.
# Built from public ``fabricgym.reporting`` names only, so no test depends on a plugin.
STAND_IN_ID = "studio.stand_in"
STAND_IN_REPORT = Report(
    id=STAND_IN_ID,
    title="Stand-In Report",
    prose="Renders for a run that carries a message-size sweep.",
    sections=[Section(key="summary", title="Summary", per_fabric=False, charts=[])],
    requires=[sweep_varies("message_size_mb", scope="report", unknown="unmet")],
)


@pytest.fixture
def stand_in_report(monkeypatch):
    """Make ``STAND_IN_REPORT`` one of the reports ``render_worker`` lists and loads.

    Registered through the registry argument ``report_ids``/``load_report`` take, so the
    worker still runs core's real ``check`` and ``generate`` on it. Returns the report."""
    from fabricgym_studio import render_worker

    registry = installed_reports(STAND_IN_REPORT)
    monkeypatch.setattr(render_worker, "report_ids", lambda: report_ids(report_registry=registry))
    monkeypatch.setattr(
        render_worker, "load_report", lambda rid: load_report(rid, report_registry=registry)
    )
    return STAND_IN_REPORT
