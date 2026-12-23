import hashlib
import json
import socket
import time

import pytest
from fabricgym import installation
from fabricgym.runs import runs_dir
from typer.testing import CliRunner

from fabricgym_studio import cli, daemon
from fabricgym_studio.cli import app
from fabricgym_studio.compare_cache import cache_root
from tests.conftest import live_run

pytestmark = pytest.mark.unit


_REAL_STATE_FILE = daemon.default_state_file


@pytest.fixture(autouse=True)
def _state_file(tmp_path, monkeypatch):
    """The background state lives in the test's tmp dir, never a real installation's."""
    monkeypatch.setattr(daemon, "default_state_file", lambda: tmp_path / "state.json")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _fake_uvicorn(monkeypatch, calls):
    import uvicorn

    monkeypatch.setattr(
        uvicorn, "run", lambda app, host, port: calls.update(host=host, port=port, app=app)
    )


def test_foreground_refuses_a_missing_results_dir(tmp_path):
    result = CliRunner().invoke(app, ["start", "-f", "--results", str(tmp_path / "nope")])
    assert result.exit_code == 1
    assert "nope" in result.output.replace("\n", "")


def test_foreground_starts_uvicorn_with_the_app(tmp_path, monkeypatch):
    calls = {}
    runs_dir(tmp_path).mkdir(parents=True)
    _fake_uvicorn(monkeypatch, calls)
    result = CliRunner().invoke(
        app, ["start", "--foreground", "--results", str(tmp_path), "--port", "9999"]
    )
    try:
        assert result.exit_code == 0, result.output
        assert calls["host"] == "127.0.0.1" and calls["port"] == 9999
    finally:
        calls["app"].state.service.close()  # chDB allows one live session per process


def test_foreground_names_the_results_root_and_admits_the_bind_host(tmp_path, monkeypatch):
    calls = {}
    runs_dir(tmp_path).mkdir(parents=True)
    _fake_uvicorn(monkeypatch, calls)
    result = CliRunner().invoke(
        app, ["start", "-f", "--results", str(tmp_path), "--host", "dash.example"]
    )
    try:
        assert result.exit_code == 0, result.output
        assert f"Serving {tmp_path} at" in result.output.replace("\n", "")
        assert calls["app"].state.results_root == tmp_path
        assert "dash.example" in calls["app"].state.allowed_hosts
    finally:
        calls["app"].state.service.close()


def test_start_help_describes_the_results_root():
    result = CliRunner().invoke(app, ["start", "--help"], env={"COLUMNS": "200"})
    assert "Results root to serve" in result.output and "runs/" in result.output
    assert "--foreground" in result.output


def test_root_help_names_the_tool_and_lists_the_commands():
    result = CliRunner().invoke(app, ["--help"], env={"COLUMNS": "200"})
    assert result.exit_code == 0
    assert "fabricgym-studio" in result.output
    for command in ("start", "stop", "status"):
        assert command in result.output
    assert CliRunner().invoke(app, ["serve"]).exit_code == 2  # one way to run it: start


def test_start_hands_the_results_root_to_the_daemon(tmp_path, monkeypatch):
    calls = {}

    def fake_start(results, host, port, *, render_workers=1):
        calls.update(results=results, host=host, port=port)
        return daemon.ServerState(1234, host, port, str(results), "/tmp/l", "now")

    runs_dir(tmp_path).mkdir(parents=True)
    monkeypatch.setattr(daemon, "start", fake_start)
    result = CliRunner().invoke(
        app, ["start", "--results", str(tmp_path), "--port", str(_free_port())]
    )
    assert result.exit_code == 0, result.output
    assert calls["results"] == tmp_path and calls["host"] == "127.0.0.1"
    assert "http://127.0.0.1:" in result.output and "1234" in result.output
    assert "fabricgym-studio stop" in result.output


def test_start_reports_a_failed_start(tmp_path, monkeypatch):
    def failing_start(results, host, port, *, render_workers=1):
        raise daemon.DaemonError("the dashboard server exited with code 1 during start")

    runs_dir(tmp_path).mkdir(parents=True)
    monkeypatch.setattr(daemon, "start", failing_start)
    result = CliRunner().invoke(
        app, ["start", "--results", str(tmp_path), "--port", str(_free_port())]
    )
    assert result.exit_code == 1
    assert "exited with code 1" in result.output


def test_start_passes_render_workers(monkeypatch, tmp_path):
    captured = {}

    def fake_start(results, host, port, **kwargs):
        captured.update(kwargs)
        return daemon.ServerState(
            pid=1, host=host, port=port, results=str(results), log="l", started="now"
        )

    monkeypatch.setattr(daemon, "start", fake_start)
    runs_dir(tmp_path).mkdir(parents=True)
    result = CliRunner().invoke(
        app,
        [
            "start",
            "--results",
            str(tmp_path),
            "--port",
            str(_free_port()),
            "--render-workers",
            "2",
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured["render_workers"] == 2


def test_start_rejects_zero_render_workers(tmp_path):
    result = CliRunner().invoke(
        app, ["start", "-f", "--results", str(tmp_path), "--render-workers", "0"]
    )
    assert result.exit_code == 2
    assert "--render-workers" in result.output
    assert "greater than or equal" in result.output  # Rich wraps the bound onto the next line


def test_status_and_stop_without_a_server(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "default_state_file", lambda: tmp_path / "state.json")
    status = CliRunner().invoke(app, ["status"])
    assert status.exit_code == 1 and "No background dashboard server" in status.output
    stop = CliRunner().invoke(app, ["stop"])
    assert stop.exit_code == 0 and "No background dashboard server" in stop.output


def test_status_reports_a_dead_server_and_its_log(tmp_path, monkeypatch):
    state_file = tmp_path / "state.json"
    state_file.write_text(
        '{"pid": 4242, "host": "127.0.0.1", "port": 8787, "results": "r",'
        ' "log": "/logs/serve.log", "started": "now"}'
    )
    monkeypatch.setattr(daemon, "default_state_file", lambda: state_file)
    monkeypatch.setattr(daemon, "is_running", lambda state: False)
    result = CliRunner().invoke(app, ["status"])
    assert result.exit_code == 1
    assert "PID 4242" in result.output and "/logs/serve.log" in result.output.replace("\n", "")


def _live_status(tmp_path, monkeypatch, plugins_field, installed):
    import json

    from fabricgym_studio import plugins as plugins_mod

    state_file = tmp_path / "state.json"
    body = {
        "pid": 4242,
        "host": "127.0.0.1",
        "port": 8787,
        "results": "r",
        "log": "/l",
        "started": "now",
    }
    if plugins_field is not None:
        body["plugins"] = plugins_field
    state_file.write_text(json.dumps(body))
    monkeypatch.setattr(daemon, "default_state_file", lambda: state_file)
    monkeypatch.setattr(daemon, "is_running", lambda state: True)
    monkeypatch.setattr(plugins_mod, "loaded_plugins", lambda: tuple(installed))
    return CliRunner().invoke(app, ["status"])


def test_status_lists_the_plugins_the_server_loaded(tmp_path, monkeypatch):
    result = _live_status(tmp_path, monkeypatch, ["a 1.0", "b 2.0"], ["a 1.0", "b 2.0"])
    assert result.exit_code == 0
    assert "Plugins: a 1.0, b 2.0" in result.output
    assert "restart" not in result.output


def test_status_says_none_without_plugins(tmp_path, monkeypatch):
    result = _live_status(tmp_path, monkeypatch, [], [])
    assert "Plugins: none" in result.output


def test_status_of_an_older_studio_state_file_says_unknown(tmp_path, monkeypatch):
    result = _live_status(tmp_path, monkeypatch, None, ["a 1.0"])
    assert result.exit_code == 0
    assert "Plugins: unknown (started by an older Studio)" in result.output
    assert "restart" not in result.output  # nothing to compare against


def test_status_says_when_the_installed_plugins_changed(tmp_path, monkeypatch):
    result = _live_status(tmp_path, monkeypatch, ["a 1.0"], ["a 1.0", "b 2.0"])
    assert "Plugins: a 1.0" in result.output
    assert "Plugins changed since start; restart to load them." in " ".join(result.output.split())


def test_foreground_takes_the_results_root_and_reads_its_runs(tmp_path, monkeypatch):
    calls = {}
    runs_dir(tmp_path).mkdir(parents=True)
    _fake_uvicorn(monkeypatch, calls)
    result = CliRunner().invoke(
        app, ["start", "-f", "--results", str(tmp_path), "--port", str(_free_port())]
    )
    try:
        assert result.exit_code == 0, result.output
        state = calls["app"].state
        assert state.results_root == tmp_path
        assert state.service._workspace.runs_dir == runs_dir(tmp_path)
        assert cache_root(state.results_root) == tmp_path / ".fabricgym-studio" / "compare"
    finally:
        calls["app"].state.service.close()


@pytest.mark.parametrize("flags", [[], ["-f"]])
def test_a_root_without_runs_is_refused(tmp_path, flags):
    """A runs directory is not a results root: serving one is refused, not walked up from."""
    result = CliRunner().invoke(app, ["start", *flags, "--results", str(tmp_path)])
    assert result.exit_code == 1
    assert str(runs_dir(tmp_path)) in result.output.replace("\n", "")


def test_start_reports_a_port_in_use(tmp_path, monkeypatch):
    """Another server (core's dashboard, say) already holds the port: fail fast, spawn nothing."""
    runs_dir(tmp_path).mkdir(parents=True)
    spawned = []
    monkeypatch.setattr(daemon, "start", lambda *a, **k: spawned.append(a))
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        port = held.getsockname()[1]
        for flags in ([], ["-f"]):
            result = CliRunner().invoke(
                app, ["start", *flags, "--results", str(tmp_path), "--port", str(port)]
            )
            assert result.exit_code == 1, result.output
            output = result.output.replace("\n", " ")
            assert str(port) in output and "in use" in output
    assert spawned == []


@pytest.mark.parametrize("flags", [[], ["-f"]])
def test_serve_without_an_installation(monkeypatch, flags):
    message = "no installation; run fabricgym setup"

    def no_installation():
        raise installation.NoInstallationError(message)

    monkeypatch.setattr(cli.installation, "results_root", no_installation)
    result = CliRunner().invoke(app, ["start", *flags])
    assert result.exit_code == 1
    assert message in result.output.replace("\n", " ")
    assert "Traceback" not in result.output


@pytest.mark.parametrize("command", ["start", "status", "stop"])
def test_background_commands_without_an_installation(tmp_path, monkeypatch, command):
    """The background server keeps its state in the installation: without one the
    commands exit 1 with its message and the way around it, not a traceback."""
    message = "no installation; run fabricgym setup"

    def no_installation():
        raise installation.NoInstallationError(message)

    monkeypatch.setattr(installation, "current", no_installation)
    monkeypatch.setattr(daemon, "default_state_file", _REAL_STATE_FILE)
    runs_dir(tmp_path).mkdir(parents=True)
    args = [command]
    if command == "start":
        args += ["--results", str(tmp_path), "--port", str(_free_port())]
    result = CliRunner().invoke(app, args)
    output = result.output.replace("\n", " ")
    assert result.exit_code == 1, result.output
    assert message in output
    assert "start -f" in output and "installation" in output
    assert "Traceback" not in result.output


def test_a_second_start_names_the_running_server_not_the_port(tmp_path, monkeypatch):
    """The studio's own server holds the port: say so and how to stop it, as core did."""
    runs_dir(tmp_path).mkdir(parents=True)
    state_file = tmp_path / "state.json"
    monkeypatch.setattr(daemon, "default_state_file", lambda: state_file)
    spawned = []
    monkeypatch.setattr(daemon, "start", lambda *a, **k: spawned.append(a))
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        port = held.getsockname()[1]
        state_file.write_text(
            json.dumps(
                {
                    "pid": 4242,
                    "host": "127.0.0.1",
                    "port": port,
                    "results": str(tmp_path),
                    "log": "l",
                    "started": "now",
                }
            )
        )
        monkeypatch.setattr(daemon, "is_running", lambda state: True)
        result = CliRunner().invoke(app, ["start", "--results", str(tmp_path), "--port", str(port)])
    output = result.output.replace("\n", " ")
    assert result.exit_code == 1, result.output
    assert "already running" in output and "fabricgym-studio stop" in output
    assert "in use" not in output
    assert spawned == []


# ---- clean: the compare cache (ported from core's `results clean --compare`) ----


def _render(cache, name, run_ids, *, key=True):
    d = cache / name
    d.mkdir(parents=True)
    (d / "r.html").write_text("x" * 1000)
    (d / "index.json").write_text("[]")
    (d / "last-opened").write_text(repr(time.time()))
    if key:
        (d / "key.json").write_text(
            json.dumps(
                {
                    "run_ids": list(run_ids),
                    "fingerprints": [[r, "finished", 1] for r in run_ids],
                    "version": "0",
                    "report_ids": [],
                }
            )
        )


def _snapshot(root):
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _clean(tmp_path, *args, **kwargs):
    return CliRunner().invoke(app, ["clean", "--results", str(tmp_path), *args], **kwargs)


@pytest.fixture
def results_tree(tmp_path):
    """Runs a, b and p; renders over (a, b), over (a, gone) and one unreadable."""
    for run_id in ("a", "b", "p"):
        live_run(runs_dir(tmp_path), run_id)
    cache = cache_root(tmp_path)
    _render(cache, "r_ab", ("a", "b"))
    _render(cache, "r_orphan", ("a", "gone"))
    _render(cache, "r_bad", (), key=False)
    (cache / ".staging" / "j").mkdir(parents=True)
    return runs_dir(tmp_path), cache


def test_clean_with_no_cache_says_nothing_to_clean(tmp_path):
    runs_dir(tmp_path).mkdir(parents=True)
    result = _clean(tmp_path, "--force")
    assert result.exit_code == 0, result.output
    assert "nothing to clean" in result.output.lower()
    assert not (tmp_path / ".fabricgym-studio").exists()


def test_clean_prunes_renders_of_deleted_runs(results_tree, tmp_path):
    _, cache = results_tree
    before = _snapshot(cache)
    listed = _clean(tmp_path, "--unused-for", "52w")
    assert listed.exit_code == 0, listed.output
    assert "Would delete 2 comparison renders (" in listed.output
    assert "r_orphan" in listed.output and "r_bad" in listed.output
    assert "r_ab" not in listed.output
    assert _snapshot(cache) == before
    result = _clean(tmp_path, "--unused-for", "52w", "--force")
    assert result.exit_code == 0, result.output
    assert sorted(p.name for p in cache.iterdir()) == [".staging", "r_ab"]


def test_old_core_cache_is_never_served_or_cleaned(make_client, tmp_path):
    """Core's old ``reports/_compare`` render, complete and over runs that exist, is
    neither served nor listed nor deleted by the studio."""
    for run_id in ("a", "b"):
        live_run(runs_dir(tmp_path), run_id)
    digest = "0123456789abcdef"
    old_cache = tmp_path / "reports" / "_compare"
    _render(old_cache, digest, ("a", "b"))
    (old_cache / digest / "x.html").write_text("old render")
    before = _snapshot(tmp_path / "reports")
    assert before  # a vacuous snapshot would compare {} to {}
    client = make_client()
    try:
        assert client.get(f"/compare/report/{digest}/x.html").status_code == 404
    finally:
        client.__exit__(None, None, None)  # chDB allows one live session per process
    result = _clean(tmp_path, "--force")
    assert result.exit_code == 0, result.output
    assert digest not in result.output
    assert _snapshot(tmp_path / "reports") == before


@pytest.mark.parametrize(
    "args",
    [
        ["--force"],
        ["--unused-for", "1h", "--force"],
        ["--max-size", "1B", "--force"],
        ["--unused-for", "1h", "--max-size", "1B", "--force"],
    ],
)
def test_clean_never_touches_runs(results_tree, tmp_path, args):
    runs, cache = results_tree
    before = _snapshot(runs)
    result = _clean(tmp_path, *args)
    assert result.exit_code == 0, result.output
    assert _snapshot(runs) == before
    assert (cache / ".staging" / "j").is_dir()


def test_clean_alone_removes_every_render(results_tree, tmp_path):
    _, cache = results_tree
    result = _clean(tmp_path, "--force")
    assert result.exit_code == 0, result.output
    assert [p.name for p in cache.iterdir()] == [".staging"]


@pytest.mark.parametrize("args", [["--unused-for", "1d3"], ["--max-size", "lots"]])
def test_clean_refuses_a_malformed_age_or_size(results_tree, tmp_path, args):
    _, cache = results_tree
    before = _snapshot(cache)
    result = _clean(tmp_path, *args, "--force")
    assert result.exit_code == 2
    assert _snapshot(cache) == before


def test_clean_nothing_to_prune_exits_zero(results_tree, tmp_path):
    _clean(tmp_path, "--force")
    result = _clean(tmp_path, "--force")
    assert result.exit_code == 0 and "No comparison renders" in result.output


def test_clean_without_an_installation_exits_with_its_message(monkeypatch):
    message = "no installation; run fabricgym setup"

    def no_installation():
        raise installation.NoInstallationError(message)

    monkeypatch.setattr(cli.installation, "results_root", no_installation)
    result = CliRunner().invoke(app, ["clean"])
    assert result.exit_code == 1
    assert message in result.output.replace("\n", " ")


def _spawn_group():
    """A sleeping child that leads its own process group, as CommandRunner's are."""
    import subprocess
    import sys

    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True
    )


def _marker(tmp_path, entries):
    import json

    path = tmp_path / "fabricgym-studio-commands.json"
    path.write_text(json.dumps(entries))
    return path


def test_stop_refuses_while_commands_run(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "default_state_file", lambda: tmp_path / "state.json")
    child = _spawn_group()
    try:
        _marker(tmp_path, [{"pid": child.pid, "lab": "lab1", "action": "deploy"}])
        result = CliRunner().invoke(app, ["stop"])
        assert result.exit_code == 1
        assert "lab1" in result.output and "deploy" in result.output
        assert str(child.pid) in result.output and "--force" in result.output
        assert child.poll() is None
    finally:
        child.kill()
        child.wait()


def test_stop_force_kills_commands(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "default_state_file", lambda: tmp_path / "state.json")
    child = _spawn_group()
    try:
        _marker(tmp_path, [{"pid": child.pid, "lab": "lab1", "action": "deploy"}])
        result = CliRunner().invoke(app, ["stop", "--force"])
        assert result.exit_code == 0, result.output
        assert "lab1" in result.output and "deploy" in result.output
        assert str(child.pid) in result.output
        assert child.wait(timeout=10) is not None
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def test_stop_ignores_stale_marker_entries_and_leaves_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "default_state_file", lambda: tmp_path / "state.json")
    done = _spawn_group()
    done.kill()
    done.wait()
    entries = [{"pid": done.pid, "lab": "lab1", "action": "deploy"}]
    marker = _marker(tmp_path, entries)
    before = marker.read_text()
    assert daemon.active_commands(tmp_path) == []
    assert marker.read_text() == before  # the runner owns the file; the CLI never rewrites it
    result = CliRunner().invoke(app, ["stop"])
    assert result.exit_code == 0 and "No background dashboard server" in result.output
    assert marker.read_text() == before


def test_reused_pid_is_stale_and_never_killed(tmp_path, monkeypatch):
    """The pid is alive and leads its group, but it started at another time: not ours."""
    monkeypatch.setattr(daemon, "default_state_file", lambda: tmp_path / "state.json")
    child = _spawn_group()
    try:
        entry = {"pid": child.pid, "lab": "lab1", "action": "deploy"}
        real = daemon.process_start(child.pid)
        assert real
        _marker(tmp_path, [{**entry, "started": "Thu Jan  1 00:00:00 1970"}])
        assert daemon.active_commands(tmp_path) == []
        assert daemon.kill_commands([{**entry, "started": "Thu Jan  1 00:00:00 1970"}]) == ([], [])
        assert CliRunner().invoke(app, ["stop", "--force"]).exit_code == 0
        assert child.poll() is None
        _marker(tmp_path, [{**entry, "started": real}])
        assert daemon.active_commands(tmp_path) == [{**entry, "started": real}]
    finally:
        child.kill()
        child.wait()


def test_a_pid_that_is_not_a_group_leader_is_stale(tmp_path):
    import os

    # This test process is alive but leads no group of its own (pytest's parent does).
    assert os.getpgid(os.getpid()) != os.getpid()
    _marker(tmp_path, [{"pid": os.getpid(), "lab": "lab1", "action": "deploy"}])
    assert daemon.active_commands(tmp_path) == []


def test_force_warns_when_a_group_cannot_be_signalled(tmp_path, monkeypatch):
    import os

    monkeypatch.setattr(daemon, "default_state_file", lambda: tmp_path / "state.json")
    entry = {"pid": 4242, "lab": "lab1", "action": "deploy"}
    monkeypatch.setattr(daemon, "active_commands", lambda _d: [entry])
    monkeypatch.setattr(daemon, "_is_ours", lambda _e: True)

    def deny(pid, sig):
        raise PermissionError

    monkeypatch.setattr(os, "killpg", deny)
    result = CliRunner().invoke(app, ["stop", "--force"])
    assert "could not signal PID 4242" in result.output


def test_force_kill_escalates_to_sigkill(tmp_path):
    import subprocess
    import sys

    stubborn = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN);"
            " print('up', flush=True); time.sleep(60)",
        ],
        start_new_session=True,
        stdout=subprocess.PIPE,
    )
    try:
        assert stubborn.stdout.readline().strip() == b"up"
        killed, failed = daemon.kill_commands(
            [{"pid": stubborn.pid, "lab": "lab1", "action": "deploy"}], grace=0.5
        )
        assert [k["pid"] for k in killed] == [stubborn.pid] and failed == []
        assert stubborn.wait(timeout=10) == -9
    finally:
        if stubborn.poll() is None:
            stubborn.kill()
            stubborn.wait()
        stubborn.stdout.close()


def test_stop_refuses_while_an_experiment_runs_and_force_kills_it(tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "default_state_file", lambda: tmp_path / "state.json")
    child = _spawn_group()
    try:
        entry = {"pid": child.pid, "lab": "0123456789abcdef", "action": "run"}
        runner_dir = tmp_path / daemon.EXPERIMENTS_STATE_DIR
        runner_dir.mkdir()
        _marker(runner_dir, [entry])  # the experiment runner's marker, not the bootstrap's
        assert daemon.all_active_commands(tmp_path) == [entry]
        refused = CliRunner().invoke(app, ["stop"])
        assert refused.exit_code == 1 and f"PID {child.pid}" in refused.output
        assert "still running commands" in refused.output and child.poll() is None
        forced = CliRunner().invoke(app, ["stop", "--force"])
        assert "Killed" in forced.output and f"PID {child.pid}" in forced.output
        child.wait(timeout=10)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


# The pin check at start-up (plugin-namespaces.md#d8): both modes, before anything serves.

D8_TEXT = (
    "error: fabricgym-otg now declares namespace 'other'; it declared 'otg'\n"
    "when FabricGym first saw it. A plugin update that changes its namespace\n"
    "changes what it may register. If you expect this change:\n"
    "    fabricgym plugins accept fabricgym-otg\n"
)


def _refuse_pin(monkeypatch, exc):
    def verify():
        raise exc

    monkeypatch.setattr(installation, "verify_plugin_namespaces", verify)


@pytest.mark.parametrize("flags", [["-f"], []])
def test_start_with_a_changed_namespace_exits_before_serving(tmp_path, monkeypatch, flags):
    runs_dir(tmp_path).mkdir(parents=True)
    served = {}
    _fake_uvicorn(monkeypatch, served)
    monkeypatch.setattr(daemon, "start", lambda *a, **k: served.update(daemon=True))
    _refuse_pin(monkeypatch, installation.PluginNamespaceChanged(D8_TEXT.rstrip("\n")))
    result = CliRunner().invoke(app, ["start", *flags, "--results", str(tmp_path)])
    assert result.exit_code != 0
    assert "".join(result.output.split()) == "".join(D8_TEXT.split())
    assert served == {}


def test_start_with_an_unreadable_pin_record_exits_before_serving(tmp_path, monkeypatch):
    runs_dir(tmp_path).mkdir(parents=True)
    served = {}
    _fake_uvicorn(monkeypatch, served)
    _refuse_pin(monkeypatch, installation.PinRecordError("error: the record /x is malformed."))
    result = CliRunner().invoke(app, ["start", "-f", "--results", str(tmp_path)])
    assert result.exit_code != 0 and "malformed" in result.output and served == {}


def test_version_names_studio_and_the_core_it_runs_on():
    import fabricgym

    import fabricgym_studio

    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0, result.output
    assert result.output.strip() == (
        f"FabricGym Studio v{fabricgym_studio.__version__} (FabricGym v{fabricgym.__version__})"
    )
