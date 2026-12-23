"""The background server for real: `fabricgym-studio start` launches a process that
serves, and `stop` ends it. Every other daemon test fakes the process or the state."""

import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytestmark = [pytest.mark.slow]

READY_DEADLINE_S = 30.0
BIN = Path(sys.executable).parent


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _get(url: str) -> int | None:
    try:
        # No proxies: a proxied runner without NO_PROXY for 127.0.0.1 would send the
        # loopback probe to the proxy and spin until the deadline.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=2) as response:
            return int(response.status)
    except (urllib.error.URLError, OSError):
        return None


def test_start_serves_then_stop_ends_it(tmp_path):
    """The installed script starts a detached server that answers /healthz and the runs
    page; stop ends exactly that pid. The environment is a fresh HOME and bootstrap
    directory with a workspace set up by core, so the developer's own server and
    installation are neither seen nor touched."""
    home = tmp_path / "home"
    boot = tmp_path / "boot"
    workspace = tmp_path / "workspace"
    results = tmp_path / "results"
    for directory in (home, boot, workspace, results / "runs"):
        directory.mkdir(parents=True)
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("FABRICGYM_")},
        "HOME": str(home),
        "FABRICGYM_BOOTSTRAP_DIR": str(boot),
    }
    studio = str(BIN / "fabricgym-studio")

    def run(*argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            argv, env=env, capture_output=True, text=True, timeout=120, check=False
        )

    setup = run(str(BIN / "fabricgym"), "setup", "--dir", str(workspace), "--non-interactive")
    assert setup.returncode == 0, setup.stdout + setup.stderr

    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    state_file = boot / ".fabricgym" / "fabricgym-studio.json"
    pid: int | None = None
    try:
        started = run(studio, "start", "--results", str(results), "--port", str(port))
        assert started.returncode == 0, started.stdout + started.stderr
        pid = json.loads(state_file.read_text())["pid"]
        assert isinstance(pid, int) and _alive(pid)

        deadline = time.monotonic() + READY_DEADLINE_S
        while _get(f"{base}/healthz") != 200:
            assert time.monotonic() < deadline, f"no /healthz within {READY_DEADLINE_S:.0f} s"
            time.sleep(0.25)
        assert _get(f"{base}/") == 200

        stopped = run(studio, "stop")
        assert stopped.returncode == 0, stopped.stdout + stopped.stderr
        assert not state_file.exists()
        deadline = time.monotonic() + 10
        while _alive(pid) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not _alive(pid), f"pid {pid} survived stop"
        assert _get(f"{base}/healthz") is None
    finally:
        # A failed assertion must not leave a server running: stop it, then kill its
        # process group (it leads its own session) as the last resort.
        with contextlib.suppress(Exception):
            run(studio, "stop")
        if pid is None and state_file.exists():
            with contextlib.suppress(Exception):
                pid = json.loads(state_file.read_text())["pid"]
        if pid is not None and _alive(pid):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, signal.SIGKILL)
