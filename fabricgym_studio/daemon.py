"""Running the dashboard as a background server: `fabricgym-studio
start | stop | status`. `start --foreground` stays in the terminal.

One background server at a time. Its pid, address and log live in a JSON state
file in the installation's bootstrap directory, so the background commands need an
installation (`start --foreground` does not). Standard library only, so `status` and
`stop` import nothing from the web stack."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .plugins import loaded_plugins


def default_state_file() -> Path:
    """The background server's state file, in the installation's bootstrap directory."""
    from fabricgym.installation import current

    return current().bootstrap_dir / "fabricgym-studio.json"


def default_log_file() -> Path:
    """The background server's log, in the installation's bootstrap directory."""
    from fabricgym.installation import current

    return current().bootstrap_dir / "logs" / "fabricgym-studio.log"


START_TIMEOUT_S = 60.0
STOP_TIMEOUT_S = 10.0
LOG_TAIL_LINES = 20

# A wildcard bind is probed over loopback; its own address cannot be dialled.
_WILDCARD_PROBES = {"0.0.0.0": "127.0.0.1", "": "127.0.0.1", "::": "::1"}


class DaemonError(Exception):
    """A background-server operation that could not be carried out."""


@dataclass(frozen=True)
class ServerState:
    pid: int
    host: str
    port: int
    results: str
    log: str
    started: str
    plugins: tuple[str, ...] | None = None  # "name version"; None: started by an older Studio

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}"


def read_state(state_file: Path | None = None) -> ServerState | None:
    """The recorded server, or None when there is none. An unreadable state
    file is an error, not "no server": a live server may still own the port."""
    state_file = state_file or default_state_file()
    if not state_file.exists():
        return None
    try:
        data = json.loads(state_file.read_text())
        if isinstance(data.get("plugins"), list):
            data["plugins"] = tuple(data["plugins"])
        return ServerState(**data)
    except (ValueError, TypeError, AttributeError) as exc:
        raise DaemonError(
            f"unreadable server state {state_file}: {exc}; "
            "check for a stray server process, then delete the file"
        ) from exc


def is_running(state: ServerState) -> bool:
    """Whether the recorded pid is still a dashboard server: a reused pid
    running something else counts as gone."""
    try:
        # Reap it first if it is our own exited child (start() then stop() in one process).
        if os.waitpid(state.pid, os.WNOHANG)[0] == state.pid:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(state.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    command = _command_of(state.pid)
    return "fabricgym_studio" in command and "start" in command


_PROC = Path("/proc")


def _command_of(pid: int) -> str:
    """The pid's command line: from /proc where there is one (Linux, where a slim
    image has no ps), else from ps. Empty when neither can say, which
    `is_running` reads as not the server, so `stop` never signals a pid it
    could not identify."""
    try:
        return (
            (_PROC / str(pid) / "cmdline")
            .read_bytes()
            .replace(b"\0", b" ")
            .decode(errors="replace")
        )
    except OSError:
        pass
    try:
        return subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True
        ).stdout
    except OSError:
        return ""


def ensure_not_running(state_file: Path | None = None) -> None:
    """Raise DaemonError naming the recorded server when it is still running."""
    existing = read_state(state_file)
    if existing is not None and is_running(existing):
        raise DaemonError(
            f"a dashboard server is already running at {existing.url} "
            f"(PID {existing.pid}); stop it with: fabricgym-studio stop"
        )


def start(
    results: Path,
    host: str,
    port: int,
    *,
    render_workers: int = 1,
    state_file: Path | None = None,
    log_file: Path | None = None,
    timeout: float = START_TIMEOUT_S,
) -> ServerState:
    """Launch `fabricgym-studio start --foreground` detached and wait until it answers /healthz.

    A server that exits or stays silent past ``timeout`` is a failed start: it
    is killed, its state removed, and the log tail is in the error."""
    state_file = state_file or default_state_file()
    log_file = log_file or default_log_file()
    ensure_not_running(state_file)
    if state_file.exists():
        state_file.unlink()  # left by a server that has since exited

    log_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "fabricgym_studio", "start", "--foreground"]
    cmd += ["--results", str(results), "--host", host, "--port", str(port)]
    cmd += ["--render-workers", str(render_workers)]
    with log_file.open("a") as log:
        log.write(f"\n--- {datetime.now(UTC).isoformat()} {' '.join(cmd)}\n")
        log.flush()
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    state = ServerState(
        pid=proc.pid,
        host=host,
        port=port,
        results=str(results),
        log=str(log_file),
        started=datetime.now(UTC).isoformat(timespec="seconds"),
        plugins=loaded_plugins(),
    )
    state_file.write_text(json.dumps(asdict(state), indent=2) + "\n")

    deadline = time.monotonic() + timeout
    probe = f"http://{_probe_netloc(host, port)}/healthz"
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            state_file.unlink(missing_ok=True)
            raise DaemonError(
                f"the dashboard server exited with code {proc.returncode} during start; "
                f"last lines of {log_file}:\n{_tail(log_file)}"
            )
        if _healthy(probe):
            return state
        time.sleep(0.25)
    _terminate(proc.pid)
    proc.wait()
    state_file.unlink(missing_ok=True)
    raise DaemonError(
        f"the dashboard server did not answer {probe} within {timeout:.0f} s and was "
        f"stopped; last lines of {log_file}:\n{_tail(log_file)}"
    )


def stop(
    *, state_file: Path | None = None, timeout: float = STOP_TIMEOUT_S
) -> tuple[ServerState, bool] | None:
    """Stop the recorded server: (state, whether it was running), or None when
    no server is recorded. SIGTERM first; SIGKILL after ``timeout``."""
    state_file = state_file or default_state_file()
    state = read_state(state_file)
    if state is None:
        return None
    running = is_running(state)
    if running:
        _terminate(state.pid)
        deadline = time.monotonic() + timeout
        while is_running(state):
            if time.monotonic() >= deadline:
                # The server was started as its own session leader, so its
                # process group (pgid == pid) holds the render workers too.
                try:
                    os.killpg(state.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                break
            time.sleep(0.1)
    state_file.unlink(missing_ok=True)
    return state, running


COMMANDS_MARKER = "fabricgym-studio-commands.json"  # written by lab.commands.CommandRunner
EXPERIMENTS_STATE_DIR = "studio-experiments"  # the experiment runner's state, under bootstrap


def runner_state_dirs(bootstrap: Path) -> list[Path]:
    """The state directories of every command runner the studio keeps: the labs' (the
    bootstrap directory itself) and the experiments' (beneath it)."""
    return [bootstrap, bootstrap / EXPERIMENTS_STATE_DIR]


def all_active_commands(bootstrap: Path) -> list[dict[str, Any]]:
    """`active_commands` over every runner's state directory."""
    found: dict[int, dict[str, Any]] = {}
    for state_dir in runner_state_dirs(bootstrap):
        for entry in active_commands(state_dir):
            found.setdefault(entry["pid"], entry)
    return list(found.values())


KILL_GRACE_S = 5.0


def process_start(pid: int) -> str | None:
    """An opaque token for when the process started, or None when there is no such
    process. Recorded with each command so a recycled pid is told apart; tokens are
    only ever compared with each other.

    Linux reads ``/proc`` (slim container images have no ``ps``); elsewhere ``ps``.
    Raises RuntimeError when neither can be read, rather than returning None and
    quietly disabling the recycled-pid check."""
    if sys.platform == "linux":
        return _proc_start(pid)
    return _ps_start(pid)


def _proc_start(pid: int, proc: Path = Path("/proc")) -> str | None:
    """Field 22 of ``/proc/<pid>/stat``: clock ticks after boot when the process started."""
    try:
        stat = (proc / str(pid) / "stat").read_text()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RuntimeError(f"cannot read the start time of pid {pid}: {exc}") from exc
    # The command name (field 2) is parenthesised and may hold spaces or ')';
    # the fields after its last ')' start at field 3.
    fields = stat[stat.rindex(")") + 2 :].split()
    return f"proc:{fields[22 - 3]}"


def _ps_start(pid: int) -> str | None:
    """The start time as ``ps -o lstart`` prints it (whole seconds)."""
    try:
        result = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"cannot read the start time of pid {pid}: {exc}") from exc
    # `ps -p` exits 1 with no output when there is no such process.
    return result.stdout.strip() or None


def _is_ours(entry: dict[str, Any]) -> bool:
    """Whether the entry's pid is still the command that was started: alive, leader
    of its own process group (as every spawned command is), and, when the start time
    was recorded, started at that time. Anything else is a stale entry, possibly a
    recycled pid, and must never be signalled."""
    pid = entry["pid"]
    try:
        if os.getpgid(pid) != pid:
            return False
    except OSError:  # gone (or a zombie macOS will not describe)
        return False
    started = entry.get("started")
    return started is None or process_start(pid) == started


def active_commands(state_dir: Path) -> list[dict[str, Any]]:
    """The commands one runner of the studio started that are still running, as the
    ``{"pid", "lab", "action", "started"}`` entries of its marker file.

    An entry whose process has gone, or whose pid now belongs to something else, is
    stale and left out, so a dead studio never blocks ``stop``. The marker is only
    read: its owner (the running studio) rewrites and removes it, and a second
    writer could drop or interleave an entry."""
    marker = state_dir / COMMANDS_MARKER
    try:
        entries = json.loads(marker.read_text())
    except (OSError, ValueError):  # missing, or torn or corrupt: fails open, as no commands
        return []
    if not isinstance(entries, list):
        return []
    return [
        e for e in entries if isinstance(e, dict) and isinstance(e.get("pid"), int) and _is_ours(e)
    ]


def _group_alive(pgid: int) -> bool:
    """Whether the group can still be signalled. macOS answers EPERM for a group
    holding only unreaped zombies, so EPERM counts as gone here; callers that
    signal report a refusal themselves."""
    try:
        os.killpg(pgid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def kill_commands(
    entries: list[dict[str, Any]], *, grace: float = KILL_GRACE_S
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """SIGTERM each command's process group (each child leads its own, so
    pgid == pid), wait up to ``grace`` seconds, then SIGKILL any still alive.

    Returns ``(signalled, refused)``: the entries killed, and those the OS would not
    let us signal. An entry that is gone or no longer the command it was (see
    ``_is_ours``) is skipped without a signal."""
    signalled: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    for entry in entries:
        if not _is_ours(entry):
            continue
        try:
            os.killpg(entry["pid"], signal.SIGTERM)
        except ProcessLookupError:
            continue
        except PermissionError:
            refused.append(entry)
            continue
        signalled.append(entry)
    deadline = time.monotonic() + grace
    pending = list(signalled)
    while pending and time.monotonic() < deadline:
        pending = [e for e in pending if _group_alive(e["pid"])]
        if pending:
            time.sleep(0.1)
    for entry in pending:
        try:
            os.killpg(entry["pid"], signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            signalled.remove(entry)
            refused.append(entry)
    return signalled, refused


def _terminate(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass


def _probe_netloc(host: str, port: int) -> str:
    target = _WILDCARD_PROBES.get(host.strip(), host)
    return f"[{target}]:{port}" if ":" in target else f"{target}:{port}"


def _healthy(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=1) as response:
            return bool(response.status == 200)
    except (urllib.error.URLError, OSError):
        return False


def _tail(path: Path) -> str:
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return "(log unreadable)"
    return "\n".join(lines[-LOG_TAIL_LINES:])
