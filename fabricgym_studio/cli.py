"""The ``fabricgym-studio`` command: start, stop, status and clean for the results dashboard.

``start`` runs the server in the background and returns once it answers;
``start --foreground`` runs it in the terminal until Ctrl+C."""

from __future__ import annotations

import errno
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

import typer
from fabricgym import installation
from fabricgym.runs import open_query_service, runs_dir
from rich.console import Console

from . import compare_cache, daemon, plugins

console = Console()

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787

_RESULTS_HELP = (
    "Results root to serve, the directory holding runs/ and reports/ (default: the configured one)"
)
_HOST_HELP = (
    "Interface to bind; 0.0.0.0 exposes every run and answers to any host "
    "name. Otherwise requests must name this host or a loopback name"
)
_PORT_HELP = "TCP port to listen on"
_FOREGROUND_HELP = "Run in the terminal until Ctrl+C instead of in the background"
_RENDER_WORKERS_HELP = (
    "Compare report renders that may run at once. Each can take several GB; "
    "see the dashboard design."
)

_UNUSED_FOR_HELP = "Only renders not opened within AGE (12h, 30d, 2w)"
_MAX_SIZE_HELP = "Remove least recently opened renders until the rest fit in SIZE (500MB, 2GB)"
_FORCE_HELP = "Delete the listed renders; without it clean only lists them"

app = typer.Typer(
    help="fabricgym-studio: the FabricGym results dashboard and lab editor (runs, compare, SQL, labs).",
    no_args_is_help=True,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
)


plugins_app = typer.Typer(
    help="List, add or remove Studio plugins.",
    no_args_is_help=True,
    context_settings={"help_option_names": ["-h", "--help"]},
)
app.add_typer(plugins_app, name="plugins")


def _version_callback(value: bool) -> None:
    if value:
        import fabricgym

        from fabricgym_studio import __version__

        typer.echo(f"FabricGym Studio v{__version__} (FabricGym v{fabricgym.__version__})")
        raise typer.Exit(0)


@app.callback()
def _main(
    version: bool = typer.Option(
        False,
        "--version",
        is_eager=True,
        callback=_version_callback,
        help="Show Studio's version and the FabricGym it runs on, and exit.",
    ),
) -> None:
    """fabricgym-studio: the FabricGym results dashboard and lab editor."""


def _server_running() -> bool:
    try:
        state = daemon.read_state()
    except (daemon.DaemonError, installation.NoInstallationError):
        # Without an installation there is no state file, so no background server.
        return False
    return state is not None and daemon.is_running(state)


def _plugins_change(action, args: list[str], note: Optional[str] = None) -> None:
    try:
        names = action(args)
    except plugins.PluginsError as exc:
        console.print(f"[red]{exc}[/red]", soft_wrap=True)
        raise typer.Exit(1) from exc
    except subprocess.CalledProcessError as exc:
        # uv has already printed its own error; don't repeat the whole command.
        console.print(
            f"[red]uv failed (exit {exc.returncode}); the existing install is unchanged.[/red]",
            soft_wrap=True,
        )
        raise typer.Exit(1) from exc
    except OSError as exc:
        console.print(f"[red]Cannot run uv ({exc}); nothing was changed.[/red]", soft_wrap=True)
        raise typer.Exit(1) from exc
    shown = plugins.describe_plugins(names)
    console.print(
        "Plugins: " + (", ".join(shown) if shown else "none"), soft_wrap=True, markup=False
    )
    if note:
        console.print(note, soft_wrap=True, markup=False)
    if _server_running():
        console.print(plugins.RESTART_HINT, soft_wrap=True, markup=False)


@plugins_app.command("list")
def plugins_list():
    """
    List the plugins installed next to Studio, with their versions.

    A running server loaded its plugins when it started; fabricgym-studio
    status shows those.
    """
    installed = plugins.loaded_plugins()
    if not installed:
        console.print("No plugins installed.")
        return
    for entry in installed:
        console.print(entry, soft_wrap=True, markup=False)


@plugins_app.command("add")
def plugins_add(
    specs: list[str] = typer.Argument(
        ...,
        help="Package specs uv accepts (git URLs pinned to a tag, local paths, names);"
        " an installed one is replaced",
    ),
):
    """
    Add plugins to Studio, keeping the ones already installed.

    Example:
        fabricgym-studio plugins add git+ssh://git@<host>/<group>/<plugin>.git@<tag>
        fabricgym-studio plugins add ../<plugin-checkout>
    """
    note = plugins.CLONE_NOTE if plugins.install_kind() == "clone" else None
    _plugins_change(plugins.add_plugins, specs, note)


@plugins_app.command("remove")
def plugins_remove(names: list[str] = typer.Argument(..., help="Plugin package names")):
    """
    Remove plugins from Studio.

    Example:
        fabricgym-studio plugins remove <plugin>
    """
    _plugins_change(plugins.remove_plugins, names)


def _serve_base(results: Optional[Path]) -> Path:
    """The results root to serve: ``results``, else the installation's. Exits 1
    when there is no installation or the root has no runs directory."""
    if results is not None:
        base = results
    else:
        try:
            base = installation.results_root()
        except installation.NoInstallationError as exc:
            console.print(f"[red]{exc}[/red]", soft_wrap=True)
            raise typer.Exit(1) from exc
    if not runs_dir(base).is_dir():
        console.print(
            f"[red]No runs directory in the results root: {runs_dir(base)}[/red]", soft_wrap=True
        )
        raise typer.Exit(1)
    return base


def _require_free_port(host: str, port: int) -> None:
    """Exit 1 naming the port when something already listens on it (core's
    dashboard on the same default port, say), before anything is spawned."""
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # as uvicorn binds
        try:
            probe.bind((host, port))
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                return  # an unresolvable or unbindable host: the server reports its own error
            console.print(
                f"[red]Port {port} on {host} is in use; "
                "stop the other server or pass --port.[/red]",
                soft_wrap=True,
            )
            raise typer.Exit(1) from exc


@contextmanager
def _background_server() -> Iterator[None]:
    """Run daemon calls, turning their failures into a message and exit 1. The
    background server keeps its state in the installation, so a missing one is
    reported here, with the way to run without it."""
    try:
        yield
    except installation.NoInstallationError as exc:
        console.print(f"[red]{exc}[/red]", soft_wrap=True)
        console.print(
            "The background server keeps its state in the installation; "
            "[cyan]fabricgym-studio start -f[/cyan] runs without one.",
            soft_wrap=True,
        )
        raise typer.Exit(1) from exc
    except daemon.DaemonError as exc:
        console.print(f"[red]{exc}[/red]", soft_wrap=True)
        raise typer.Exit(1) from exc


def _verify_namespaces() -> None:
    """Exit 1 with core's message when a plugin package's namespace changed since it was
    first seen, or the pin record cannot be read (plugin-namespaces.md#d8). Accepting the
    change is `fabricgym plugins accept <package>`, a terminal command, never Studio's."""
    try:
        installation.verify_plugin_namespaces()
    except (installation.PluginNamespaceChanged, installation.PinRecordError) as exc:
        console.print(str(exc), soft_wrap=True, markup=False, highlight=False)
        raise typer.Exit(1) from exc


@app.command("start")
def start(
    foreground: bool = typer.Option(False, "--foreground", "-f", help=_FOREGROUND_HELP),
    results: Optional[Path] = typer.Option(None, "--results", help=_RESULTS_HELP),
    host: str = typer.Option(DEFAULT_HOST, "--host", help=_HOST_HELP),
    port: int = typer.Option(DEFAULT_PORT, "--port", help=_PORT_HELP),
    render_workers: int = typer.Option(1, "--render-workers", min=1, help=_RENDER_WORKERS_HELP),
):
    """
    Start the dashboard server.

    Runs in the background and returns once it answers; with --foreground it
    runs in the terminal until Ctrl+C.

    Example:
        fabricgym-studio start
        fabricgym-studio start --results /data/results --port 8790
        fabricgym-studio start --foreground --host 0.0.0.0
    """
    base = _serve_base(results)
    # The one start-up point of both modes: the background server's process runs
    # `start --foreground` too, so a mismatch is reported here, to the user's terminal, and
    # again, harmlessly, by that child. Nothing serves past a failed check.
    _verify_namespaces()
    if not foreground:
        with _background_server():
            daemon.ensure_not_running()  # name our own server before probing its port
    _require_free_port(host, port)
    if foreground:
        import uvicorn

        from .app import create_app

        console.print(f"Serving {base} at http://{host}:{port}", soft_wrap=True)
        uvicorn.run(
            create_app(base, host=host, render_workers=render_workers), host=host, port=port
        )
        return
    with _background_server():
        state = daemon.start(base, host, port, render_workers=render_workers)
    console.print(f"Serving {base} at [cyan]{state.url}[/cyan]", soft_wrap=True)
    console.print(f"  PID:  {state.pid}")
    console.print(f"  Logs: {state.log}", soft_wrap=True)
    console.print("[dim]Stop with:[/dim] [cyan]fabricgym-studio stop[/cyan]")


_STOP_FORCE_HELP = "Also kill the commands (lab deploys, experiment runs, ...) the studio started."


@app.command("stop")
def stop(
    force: bool = typer.Option(False, "--force", help=_STOP_FORCE_HELP),
):
    """Stop the background dashboard server. Refuses while it runs commands,
    unless --force."""
    with _background_server():
        commands = daemon.all_active_commands(daemon.default_state_file().parent)
        if commands and not force:
            console.print("[red]The studio is still running commands:[/red]")
            for entry in commands:
                console.print(
                    f"  {entry.get('lab')}: {entry.get('action')} (PID {entry['pid']})",
                    soft_wrap=True,
                )
            console.print(
                "Stopping now would orphan or kill them. Wait for them, or "
                "[cyan]fabricgym-studio stop --force[/cyan] to kill them."
            )
            raise typer.Exit(1)
        stopped = daemon.stop()
        killed, refused = daemon.kill_commands(commands) if commands else ([], [])
    for entry in killed:
        console.print(
            f"[yellow]Killed[/yellow] {entry.get('lab')}: {entry.get('action')} "
            f"(PID {entry['pid']})",
            soft_wrap=True,
        )
    for entry in refused:
        console.print(
            f"[red]Warning:[/red] could not signal PID {entry['pid']} "
            f"({entry.get('lab')}: {entry.get('action')}); it may still be running",
            soft_wrap=True,
        )
    _report_stopped(stopped)
    if refused:
        raise typer.Exit(1)


def _report_stopped(stopped) -> None:
    if stopped is None:
        console.print("[yellow]No background dashboard server is running.[/yellow]")
        return
    state, was_running = stopped
    if was_running:
        console.print(
            f"[green]Stopped the dashboard server[/green] at {state.url} (PID {state.pid})"
        )
    else:
        console.print(f"[dim]PID {state.pid} had already exited; cleared its state.[/dim]")


@app.command("status")
def status():
    """
    Show the background dashboard server. Exits 0 when one is running, 1 when not.
    """
    with _background_server():
        state = daemon.read_state()
    if state is None:
        console.print("No background dashboard server is running.")
        raise typer.Exit(1)
    if not daemon.is_running(state):
        console.print(
            f"[yellow]The dashboard server (PID {state.pid}) is not running; "
            f"its log is {state.log}[/yellow]",
            soft_wrap=True,
        )
        raise typer.Exit(1)
    console.print(f"Serving {state.results} at [cyan]{state.url}[/cyan]", soft_wrap=True)
    console.print(f"  PID:     {state.pid}")
    console.print(f"  Started: {state.started}")
    console.print(f"  Logs:    {state.log}", soft_wrap=True)
    if state.plugins is None:
        console.print("  Plugins: unknown (started by an older Studio)")
        return
    console.print(
        "  Plugins: " + (", ".join(state.plugins) or "none"), soft_wrap=True, markup=False
    )
    if tuple(state.plugins) != plugins.loaded_plugins():
        console.print("Plugins changed since start; restart to load them.")


@app.command("clean")
def clean(
    results: Optional[Path] = typer.Option(None, "--results", help=_RESULTS_HELP),
    unused_for: Optional[str] = typer.Option(None, "--unused-for", help=_UNUSED_FOR_HELP),
    max_size: Optional[str] = typer.Option(None, "--max-size", help=_MAX_SIZE_HELP),
    force: bool = typer.Option(False, "--force", "-f", help=_FORCE_HELP),
):
    """
    Prune the comparison renders in the studio cache; never deletes a run.

    With no filter it selects every render (orphans and unreadable ones
    first); --unused-for and --max-size restrict it to those plus stale or
    oversized ones. Without --force it only lists what it would delete.

    Example:
        fabricgym-studio clean                       # List what would go
        fabricgym-studio clean --force               # Delete it
        fabricgym-studio clean --unused-for 30d --force
    """
    try:
        age = compare_cache.parse_age(unused_for) if unused_for is not None else None
        size = compare_cache.parse_size(max_size) if max_size is not None else None
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]", soft_wrap=True)
        raise typer.Exit(2) from exc
    base = _serve_base(results)
    cache = compare_cache.cache_root(base)
    if not cache.is_dir():
        console.print("Nothing to clean: the studio has not rendered any comparison yet.")
        return
    service = open_query_service(base, sources=(), roles=())
    try:
        existing = {entry.run_id for entry in service.entries()}
    finally:
        service.close()
    plan = compare_cache.plan_prune(
        compare_cache.list_renders(cache),
        run_exists=existing.__contains__,
        unused_for=age,
        max_size=size,
        now=time.time(),
    )
    if not plan:
        console.print("No comparison renders to delete.")
        return
    total_mb = sum(r.size for r in plan) / 1e6
    if not force:
        console.print(f"Would delete {len(plan)} comparison renders ({total_mb:.1f} MB):")
        for r in plan:
            console.print(f"  {r.path.name}")
        console.print("[dim]Run again with --force to delete them.[/dim]")
        return
    for r in plan:
        shutil.rmtree(r.path)
    console.print(f"[green]Deleted {len(plan)} comparison render(s), {total_mb:.1f} MB.[/green]")
