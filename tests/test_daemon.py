import json
import os
import socket
import subprocess
import urllib.request

import pytest
from fabricgym.runs import runs_dir

from fabricgym_studio import daemon
from fabricgym_studio.daemon import DaemonError, ServerState

pytestmark = pytest.mark.unit


def _state(tmp_path, pid, port=8787):
    return ServerState(
        pid=pid,
        host="127.0.0.1",
        port=port,
        results=str(tmp_path),
        log=str(tmp_path / "serve.log"),
        started="2026-10-06T00:00:00+00:00",
    )


def _record(state_file, state):
    state_file.write_text(json.dumps(state.__dict__))


def _exited_pid():
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_no_state_file_means_no_server(tmp_path):
    state_file = tmp_path / "state.json"
    assert daemon.read_state(state_file) is None
    assert daemon.stop(state_file=state_file) is None


def test_an_unreadable_state_file_is_an_error_not_no_server(tmp_path):
    state_file = tmp_path / "state.json"
    state_file.write_text("{not json")
    with pytest.raises(DaemonError, match="unreadable server state"):
        daemon.read_state(state_file)
    assert state_file.exists()


def test_stop_clears_the_state_of_a_server_that_already_exited(tmp_path):
    state_file = tmp_path / "state.json"
    state = _state(tmp_path, _exited_pid())
    _record(state_file, state)
    assert daemon.stop(state_file=state_file) == (state, False)
    assert not state_file.exists()


def test_a_reused_pid_running_something_else_is_not_the_server(tmp_path):
    other = subprocess.Popen(["sleep", "30"])
    try:
        assert not daemon.is_running(_state(tmp_path, other.pid))
    finally:
        other.kill()
        other.wait()


def test_a_pid_that_neither_proc_nor_ps_can_name_is_not_the_server(tmp_path, monkeypatch):
    def no_ps(*args, **kwargs):
        raise FileNotFoundError("ps")

    monkeypatch.setattr(daemon, "_PROC", tmp_path / "no-proc")
    monkeypatch.setattr(daemon.subprocess, "run", no_ps)
    assert not daemon.is_running(_state(tmp_path, os.getpid()))


def test_start_refuses_while_a_server_is_running(tmp_path, monkeypatch):
    state_file = tmp_path / "state.json"
    _record(state_file, _state(tmp_path, 4242))
    monkeypatch.setattr(daemon, "is_running", lambda state: True)
    with pytest.raises(
        DaemonError, match=r"already running at http://127\.0\.0\.1:8787 \(PID 4242\)"
    ):
        daemon.start(tmp_path, "127.0.0.1", 8787, state_file=state_file, log_file=tmp_path / "l")
    assert json.loads(state_file.read_text())["pid"] == 4242


def test_a_server_that_dies_during_start_fails_with_its_log_tail(tmp_path):
    state_file, log_file = tmp_path / "state.json", tmp_path / "serve.log"
    missing = tmp_path / "no-such-results"
    with pytest.raises(DaemonError, match="exited with code 1") as err:
        daemon.start(missing, "127.0.0.1", _free_port(), state_file=state_file, log_file=log_file)
    assert "no-such-results" in str(err.value).replace("\n", "")
    assert not state_file.exists()


def test_start_then_stop_a_real_server(tmp_path):
    state_file, log_file = tmp_path / "state.json", tmp_path / "serve.log"
    results = tmp_path / "results"
    runs_dir(results).mkdir(parents=True)
    port = _free_port()
    state = daemon.start(results, "127.0.0.1", port, state_file=state_file, log_file=log_file)
    try:
        assert daemon.read_state(state_file) == state and daemon.is_running(state)
        with urllib.request.urlopen(f"{state.url}/healthz", timeout=5) as response:
            assert json.load(response) == {"ok": True}
    finally:
        stopped = daemon.stop(state_file=state_file)
    assert stopped == (state, True)
    assert not daemon.is_running(state) and not state_file.exists()
    assert "Finished server process" in log_file.read_text()


def test_the_state_and_log_files_are_the_studios_own(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from fabricgym import installation

    monkeypatch.setattr(installation, "current", lambda: SimpleNamespace(bootstrap_dir=tmp_path))
    assert daemon.default_state_file() == tmp_path / "fabricgym-studio.json"
    assert daemon.default_log_file() == tmp_path / "logs" / "fabricgym-studio.log"


def test_the_launch_command_is_the_studios_foreground_start(monkeypatch, tmp_path):
    seen = {}

    class ExitedProc:
        pid = 4242
        returncode = 1

        def poll(self):
            return 1

    def fake_popen(cmd, **kwargs):
        seen["cmd"] = cmd
        return ExitedProc()

    monkeypatch.setattr(daemon.subprocess, "Popen", fake_popen)
    with pytest.raises(daemon.DaemonError):
        daemon.start(
            tmp_path,
            "127.0.0.1",
            8799,
            state_file=tmp_path / "s.json",
            log_file=tmp_path / "l.log",
            timeout=1.0,
        )
    assert seen["cmd"][1:5] == ["-m", "fabricgym_studio", "start", "--foreground"]


def test_wildcard_binds_are_probed_over_loopback():
    assert daemon._probe_netloc("0.0.0.0", 8787) == "127.0.0.1:8787"
    assert daemon._probe_netloc("::", 8787) == "[::1]:8787"
    assert daemon._probe_netloc("dash.example", 8787) == "dash.example:8787"


def test_start_passes_render_workers(monkeypatch, tmp_path):
    seen = {}

    class ExitedProc:
        """A server that exits at once: `start` raises, after building the command."""

        pid = 4242
        returncode = 1

        def poll(self):
            return 1

    def fake_popen(cmd, **kwargs):
        seen["cmd"] = cmd
        return ExitedProc()

    monkeypatch.setattr(daemon.subprocess, "Popen", fake_popen)
    with pytest.raises(daemon.DaemonError, match="exited with code 1"):
        daemon.start(
            tmp_path,
            "127.0.0.1",
            8799,
            render_workers=3,
            state_file=tmp_path / "s.json",
            log_file=tmp_path / "l.log",
            timeout=1.0,
        )
    assert seen["cmd"][-2:] == ["--render-workers", "3"]


def test_stop_falls_back_to_killing_the_whole_process_group(tmp_path, monkeypatch):
    # The server leads its own session, so its group holds the render workers too.
    state_file = tmp_path / "state.json"
    state = _state(tmp_path, 4242)
    _record(state_file, state)
    sent = []
    monkeypatch.setattr(daemon, "is_running", lambda s: True)
    monkeypatch.setattr(daemon.os, "kill", lambda pid, sig: sent.append(("kill", pid, sig)))
    monkeypatch.setattr(daemon.os, "killpg", lambda pgid, sig: sent.append(("killpg", pgid, sig)))
    assert daemon.stop(state_file=state_file, timeout=0) == (state, True)
    assert ("killpg", 4242, daemon.signal.SIGKILL) in sent
    assert ("kill", 4242, daemon.signal.SIGKILL) not in sent
    assert not state_file.exists()


def test_stop_survives_a_group_that_vanished_before_sigkill(tmp_path, monkeypatch):
    state_file = tmp_path / "state.json"
    _record(state_file, _state(tmp_path, 4242))
    monkeypatch.setattr(daemon, "is_running", lambda s: True)
    monkeypatch.setattr(daemon.os, "kill", lambda pid, sig: None)

    def gone(pgid, sig):
        raise ProcessLookupError

    monkeypatch.setattr(daemon.os, "killpg", gone)
    assert daemon.stop(state_file=state_file, timeout=0) is not None
    assert not state_file.exists()


def test_start_records_the_loaded_plugins(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "loaded_plugins", lambda: ("a 1.0", "b 2.0"))
    state_file = tmp_path / "state.json"
    monkeypatch.setattr(daemon, "_healthy", lambda url: True)
    state = daemon.start(
        tmp_path, "127.0.0.1", 1, state_file=state_file, log_file=tmp_path / "l.log"
    )
    try:
        assert state.plugins == ("a 1.0", "b 2.0")
        assert daemon.read_state(state_file).plugins == ("a 1.0", "b 2.0")
    finally:
        daemon.stop(state_file=state_file, timeout=1)


def test_state_file_from_an_older_studio_has_no_plugins(tmp_path):
    state_file = tmp_path / "state.json"
    state_file.write_text(
        '{"pid": 1, "host": "h", "port": 1, "results": "r", "log": "l", "started": "s"}'
    )
    assert daemon.read_state(state_file).plugins is None


def _dead_pid():
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


def test_process_start_is_stable_for_a_live_process():
    start = daemon.process_start(os.getpid())
    assert start
    assert daemon.process_start(os.getpid()) == start


def test_process_start_of_a_gone_process_is_none():
    assert daemon.process_start(_dead_pid()) is None


def test_proc_start_reads_field_22_past_a_tricky_command_name(tmp_path):
    (tmp_path / "42").mkdir()
    # Fields 3..21 are placeholders; field 22 (starttime) is 98765.
    rest = " ".join(str(n) for n in range(3, 22))
    (tmp_path / "42" / "stat").write_text(f"42 (a b) c) {rest} 98765 0 0\n")
    assert daemon._proc_start(42, proc=tmp_path) == "proc:98765"
    assert daemon._proc_start(43, proc=tmp_path) is None


def test_proc_start_unreadable_is_an_error(tmp_path):
    (tmp_path / "42").mkdir()
    (tmp_path / "42" / "stat").mkdir()  # reading a directory: OSError, not "gone"
    with pytest.raises(RuntimeError, match="pid 42"):
        daemon._proc_start(42, proc=tmp_path)


def test_ps_start_without_ps_is_an_error(monkeypatch):
    def no_ps(*args, **kwargs):
        raise FileNotFoundError("ps")

    monkeypatch.setattr(daemon.subprocess, "run", no_ps)
    with pytest.raises(RuntimeError, match="start time"):
        daemon._ps_start(os.getpid())
