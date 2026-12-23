"""Building argument lists from the description's commands and running core's CLI."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from fabricgym_studio.lab.commands import (
    NO_WRAP_COLUMNS,
    ArgvError,
    BusyError,
    CommandError,
    CommandRunner,
    Run,
    build_argv,
    needs_acceptance,
    run_json,
    run_text,
)
from fabricgym_studio.lab.description import Acceptance, Command, Placeholder
from fabricgym_studio.lab.pipelines import LabFile
from tests.lab.conftest import FIXTURES

PART = r"[^/@.\-][^/@.]*"
FAKE = (sys.executable, str(FIXTURES / "fake_fabricgym.py"))
LAB = "/abs/lab1"


def cmd(argv: list, placeholders: dict[str, Placeholder] | None = None, **kw) -> Command:
    return Command(
        argv=tuple(tuple(a) if isinstance(a, list) else a for a in argv),
        effect="local",
        placeholders=placeholders or {},
        needs_acceptance=kw.get("needs_acceptance"),
        plan=None,
    )


def ph(name: str, source: str = "user", **kw) -> Placeholder:
    return Placeholder(
        name=name,
        source=source,  # type: ignore[arg-type]
        kind=kw.get("kind"),
        field=kw.get("field"),
        label=None,
        pattern=kw.get("pattern"),
        optional=kw.get("optional", False),
    )


def build(c: Command, ctx: dict[str, str] | None = None, **kw) -> list[str]:
    return build_argv(
        c,
        ctx if ctx is not None else {"fabric": "clos", "site": "local", "lab": LAB},
        files=kw.get("files", {}),
        user=kw.get("user", {}),
        part_pattern=PART,
        default_site=kw.get("default_site", "local"),
    )


def lab_file(tmp_path: Path, text: str) -> LabFile:
    p = tmp_path / "site.yaml"
    p.write_text(text)
    return LabFile(rel="sites/s1.yaml", path=p, kind=None, parts={}, shipped=False, has_draft=False)


def test_build_argv_fills_parts_and_lab() -> None:
    c = cmd(["fabric", "deploy", "-t", "{label}", "--lab-dir", "{lab}"])
    assert build(c) == ["fabric", "deploy", "-t", "clos", "--lab-dir", LAB]
    ctx = {"fabric": "clos", "site": "s1", "lab": LAB}
    assert build(c, ctx)[3] == "clos@s1"


def test_label_is_derived_never_taken_from_input() -> None:
    c = cmd(["x", "{label}"])
    with pytest.raises(ArgvError):
        build(c, {"fabric": "clos", "site": "s1", "lab": LAB, "label": "other"})
    ok = build(c, {"fabric": "clos", "site": "s1", "lab": LAB, "label": "clos@s1"})
    assert ok == ["x", "clos@s1"]


def test_build_argv_refuses_option_like_part() -> None:
    with pytest.raises(ArgvError):
        build(cmd(["fabric", "build", "{fabric}"]), {"fabric": "-rf", "site": "local", "lab": LAB})
    with pytest.raises(ArgvError):
        build(cmd(["x", "{site}"]), {"fabric": "a", "site": "a/b", "lab": LAB})


def test_option_like_part_refused_even_when_the_pattern_allows_it() -> None:
    c = cmd(["fabric", "build", "{fabric}"])
    ctx = {"fabric": "-rf", "site": "local", "lab": LAB}
    with pytest.raises(ArgvError, match="would be read as an option"):
        build_argv(c, ctx, files={}, user={}, part_pattern=".+", default_site="local")


def test_label_uses_the_descriptions_default_site() -> None:
    c = cmd(["x", "{label}"])
    assert build(c, {"fabric": "clos", "site": "home", "lab": LAB}, default_site="home") == [
        "x",
        "clos",
    ]
    assert build(c, {"fabric": "clos", "site": "local", "lab": LAB}, default_site="home") == [
        "x",
        "clos@local",
    ]
    assert build(c, {"fabric": "clos", "site": "local", "lab": LAB}, default_site=None) == [
        "x",
        "clos@local",
    ]


def test_lab_must_be_absolute() -> None:
    with pytest.raises(ArgvError):
        build(cmd(["x", "{lab}"]), {"fabric": "a", "site": "local", "lab": "rel/lab"})


def test_scaffold_needs_only_the_parts_it_uses() -> None:
    assert build(cmd(["init", "--site", "{site}"]), {"site": "s1", "lab": LAB}) == [
        "init",
        "--site",
        "s1",
    ]
    assert build(cmd(["init", "{fabric}"]), {"fabric": "clos", "lab": LAB}) == ["init", "clos"]
    with pytest.raises(ArgvError):
        build(cmd(["init", "{fabric}"]), {"site": "s1", "lab": LAB})


def test_a_kinds_own_pattern_part_fills_implicitly() -> None:
    # The credentials scaffold: {name} is the kind's own pattern part, declared nowhere.
    c = cmd(["credentials", "init", "{name}", "--lab-dir", "{lab}"])
    assert build(c, {"name": "c1", "lab": LAB}) == ["credentials", "init", "c1", "--lab-dir", LAB]
    with pytest.raises(ArgvError):
        build(c, {"name": "-rf", "lab": LAB})
    with pytest.raises(ArgvError):
        build(c, {"lab": LAB})


def test_site_scaffold_optional_user_placeholders() -> None:
    decls = {
        "where": ph("where", pattern="^[a-z0-9-]+$", optional=True),
        "endpoints": ph("endpoints", pattern="^[a-z0-9-]+$", optional=True),
    }
    c = cmd(
        ["fabric", "init", "--site", "{site}", "--lab-dir", "{lab}",
         ["--where", "{where}"], ["--endpoints", "{endpoints}"]],
        decls,
    )  # fmt: skip
    ctx = {"site": "s1", "lab": LAB}
    bare = ["fabric", "init", "--site", "s1", "--lab-dir", LAB]
    assert build(c, ctx) == bare
    assert build(c, ctx, user={"where": "sonic"}) == [*bare, "--where", "sonic"]
    both = build(c, ctx, user={"where": "sonic", "endpoints": "ixia-c"})
    assert both == [*bare, "--where", "sonic", "--endpoints", "ixia-c"]
    with pytest.raises(ArgvError):
        build(c, ctx, user={"where": "Not Valid"})


def test_unknown_placeholder_raises() -> None:
    with pytest.raises(ArgvError):
        build(cmd(["x", "{nope}"]))


def test_field_placeholder_from_site(tmp_path: Path) -> None:
    c = cmd(
        ["discover", ["--credentials", "{credentials}"]],
        {"credentials": ph("credentials", "field", kind="site", field="credentials")},
    )
    files = {"site": lab_file(tmp_path, "credentials: lab1\n")}
    assert build(c, files=files) == ["discover", "--credentials", "lab1"]


@pytest.mark.parametrize(
    "text",
    ["credentials: [a]\n", "credentials: 7\n", "credentials: -x\n", "credentials: a/b\n"],
)
def test_field_placeholder_must_be_a_label(tmp_path: Path, text: str) -> None:
    c = cmd(
        ["discover", ["--credentials", "{credentials}"]],
        {
            "credentials": ph(
                "credentials", "field", kind="site", field="credentials", optional=True
            )
        },
    )
    with pytest.raises(ArgvError):
        build(c, files={"site": lab_file(tmp_path, text)})


@pytest.mark.parametrize("text", ["credentials: [unclosed\n", "- just\n- a list\n"])
def test_unreadable_input_file_is_an_error_not_unset(tmp_path: Path, text: str) -> None:
    c = cmd(
        ["discover", ["--credentials", "{credentials}"]],
        {
            "credentials": ph(
                "credentials", "field", kind="site", field="credentials", optional=True
            )
        },
    )
    with pytest.raises(ArgvError, match="sites/s1.yaml"):
        build(c, files={"site": lab_file(tmp_path, text)})


@pytest.mark.parametrize("text", ["name: x\n", "credentials:\n", ""])
def test_absent_field_drops_optional_group(tmp_path: Path, text: str) -> None:
    c = cmd(
        ["discover", ["--credentials", "{credentials}"]],
        {
            "credentials": ph(
                "credentials", "field", kind="site", field="credentials", optional=True
            )
        },
    )
    assert build(c, files={"site": lab_file(tmp_path, text)}) == ["discover"]


def test_user_placeholder_pattern_enforced() -> None:
    c = cmd(
        ["deploy", ["--ssh-host", "{h}"]],
        {"h": ph("h", pattern=r"[A-Za-z0-9_.@:-]+", optional=True)},
    )
    assert build(c, user={"h": "box.example"}) == ["deploy", "--ssh-host", "box.example"]
    for bad in ("h; rm", "box.example\n"):
        with pytest.raises(ArgvError):
            build(c, user={"h": bad})


def test_user_placeholder_never_starts_with_dash() -> None:
    c = cmd(["deploy", "{h}"], {"h": ph("h", pattern=r"[A-Za-z0-9_.@:-]+")})
    with pytest.raises(ArgvError):
        build(c, user={"h": "-oProxyCommand"})


def test_optional_group_dropped_and_required_raises() -> None:
    c = cmd(
        ["deploy", ["--ssh-host", "{h}"]],
        {"h": ph("h", pattern=r".+", optional=True)},
    )
    assert build(c) == ["deploy"]
    assert build(c, user={"h": ""}) == ["deploy"]
    req = cmd(["deploy", "{h}"], {"h": ph("h", pattern=r".+")})
    with pytest.raises(ArgvError):
        build(req)


def run_fake(
    runner: CommandRunner,
    lab: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str = "exit",
    **env: str,
):
    monkeypatch.setenv("FAKE_MODE", mode)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return runner.start(lab, "deploy", ["a", "b"], cwd=tmp_path)


def poll(cond: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.01)


@pytest.fixture
def runner(tmp_path: Path) -> CommandRunner:
    return CommandRunner(tmp_path / "state", prefix=FAKE)


def test_runner_streams_output_and_logs(
    runner: CommandRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = run_fake(runner, "a1", tmp_path, monkeypatch, FAKE_EXIT="2")
    assert run.wait(10) == 2
    assert json.loads(run.output().splitlines()[0]) == ["a", "b"]
    log = tmp_path / "state" / "lab-commands" / "a1.log"
    assert log.read_text() == run.output()
    assert runner.get("a1") is run
    # a new run truncates the log
    run2 = run_fake(runner, "a1", tmp_path, monkeypatch, FAKE_EXIT="0")
    assert run2.wait(10) == 0
    assert log.read_text() == run2.output()
    assert runner.get("a1") is run2


def test_runner_records_each_run_beside_its_log(
    runner: CommandRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = run_fake(runner, "a1", tmp_path, monkeypatch, FAKE_EXIT="2")
    assert run.wait(10) == 2
    restarted = CommandRunner(tmp_path / "state", prefix=FAKE)
    assert restarted.get("a1") is None
    logged = restarted.last_logged("a1")
    assert logged is not None
    assert (logged.action, logged.argv, logged.returncode) == ("deploy", ["a", "b"], 2)
    assert logged.output == run.output()
    assert restarted.last_logged("b2") is None
    # A run that never ended (the studio stopped meanwhile) has a log but no exit code.
    gate = tmp_path / "gate"
    run = run_fake(runner, "a1", tmp_path, monkeypatch, "sleep", FAKE_GATE=str(gate))
    poll(lambda: bool(run.output()))
    unfinished = CommandRunner(tmp_path / "state", prefix=FAKE).last_logged("a1")
    assert unfinished is not None
    assert (unfinished.argv, unfinished.returncode) == (["a", "b"], None)
    gate.write_text("")
    assert run.wait(10) is not None


def test_second_command_in_lab_is_refused(
    runner: CommandRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = tmp_path / "gate"
    first = run_fake(runner, "a1", tmp_path, monkeypatch, "sleep", FAKE_GATE=str(gate))
    with pytest.raises(BusyError) as exc:
        runner.start("a1", "deploy", ["c"], cwd=tmp_path)
    assert exc.value.running is first
    monkeypatch.setenv("FAKE_MODE", "exit")
    other = runner.start("b2", "deploy", ["c"], cwd=tmp_path)  # another lab may run
    assert other.wait(10) == 0
    assert [r.lab_id for r in runner.active()] == ["a1"]
    gate.touch()
    assert first.wait(10) == 0
    poll(lambda: not runner.active())
    assert runner.start("a1", "deploy", ["c"], cwd=tmp_path).wait(10) == 0  # free again


def test_concurrent_starts_admit_one(
    runner: CommandRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = tmp_path / "gate"
    monkeypatch.setenv("FAKE_MODE", "sleep")
    monkeypatch.setenv("FAKE_GATE", str(gate))
    results: list[object] = []
    barrier = threading.Barrier(6)

    def go() -> None:
        barrier.wait()
        try:
            results.append(runner.start("a1", "deploy", [], cwd=tmp_path))
        except BusyError as e:
            results.append(e)

    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    admitted = [r for r in results if isinstance(r, Run)]
    assert len(admitted) == 1
    assert sum(isinstance(r, BusyError) for r in results) == 5
    gate.touch()
    assert admitted[0].wait(10) == 0


def test_marker_file_lists_active_runs(
    runner: CommandRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "state" / "fabricgym-studio-commands.json"
    gate = tmp_path / "gate"
    run = run_fake(runner, "a1", tmp_path, monkeypatch, "sleep", FAKE_GATE=str(gate))
    entries = json.loads(marker.read_text())
    assert [(e["lab"], e["action"]) for e in entries] == [("a1", "deploy")]
    assert isinstance(entries[0]["pid"], int)
    gate.touch()
    assert run.wait(10) == 0
    poll(lambda: not marker.exists())
    assert not list(marker.parent.glob("*.tmp"))


def test_stdin_is_devnull(
    runner: CommandRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = run_fake(runner, "a1", tmp_path, monkeypatch, "stdin")
    assert run.wait(10) == 0
    assert 'stdin:""' in run.output()


def test_output_buffer_keeps_tail_log_keeps_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fabricgym_studio.lab.commands as mod

    monkeypatch.setattr(mod, "MAX_BUFFER", 200)
    runner = CommandRunner(tmp_path / "state", prefix=FAKE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "".join(f"line{i:04d}\n" for i in range(100)))
    run = runner.start("a1", "x", [], cwd=tmp_path)
    assert run.wait(10) == 0
    assert len(run.output().encode()) <= 200
    assert run.output().endswith("line0099\n")
    assert "line0000" in (tmp_path / "state" / "lab-commands" / "a1.log").read_text()


def test_run_json_parses_and_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", '{"a": [1]}')
    assert run_json(["x"], cwd=tmp_path, prefix=FAKE, timeout_s=10) == {"a": [1]}
    monkeypatch.setenv("FAKE_STDOUT", "not json")
    with pytest.raises(CommandError):
        run_json(["x"], cwd=tmp_path, prefix=FAKE, timeout_s=10)
    monkeypatch.setenv("FAKE_STDOUT", "{}")
    monkeypatch.setenv("FAKE_EXIT", "1")
    with pytest.raises(CommandError):
        run_json(["x"], cwd=tmp_path, prefix=FAKE, timeout_s=10)


def test_run_text_returns_stdout_exactly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "a: 1\nb: </script>\n")
    out = run_text(["x"], cwd=tmp_path, prefix=FAKE, timeout_s=10)
    assert out == "a: 1\nb: </script>\n"


def test_run_text_nonzero_is_command_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "boom")
    monkeypatch.setenv("FAKE_EXIT", "1")
    with pytest.raises(CommandError, match="boom"):
        run_text(["x"], cwd=tmp_path, prefix=FAKE, timeout_s=10)


def test_run_text_over_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import fabricgym_studio.lab.commands as mod

    monkeypatch.setattr(mod, "MAX_JSON", 100)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "x" * 500)
    with pytest.raises(CommandError, match="limit"):
        run_text(["x"], cwd=tmp_path, prefix=FAKE, timeout_s=10)


def test_run_text_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_HANG", "1")
    monkeypatch.setenv("FAKE_STDOUT", "x")
    with pytest.raises(CommandError, match="timed out"):
        run_text(["x"], cwd=tmp_path, prefix=FAKE, timeout_s=0.5)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_run_json_timeout_kills_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    grand = tmp_path / "grand"
    monkeypatch.setenv("FAKE_MODE", "hang")
    monkeypatch.setenv("FAKE_GRANDCHILD", str(grand))
    with pytest.raises(CommandError):
        run_json(["x"], cwd=tmp_path, prefix=FAKE, timeout_s=3)
    pid = int(grand.read_text())
    poll(lambda: not alive(pid))


def test_run_json_kills_grandchildren_after_normal_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    grand = tmp_path / "grand"
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "{}")
    monkeypatch.setenv("FAKE_GRANDCHILD", str(grand))
    assert run_json(["x"], cwd=tmp_path, prefix=FAKE, timeout_s=10) == {}
    poll(lambda: not alive(int(grand.read_text())))


def test_run_json_stops_a_flood_while_it_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fabricgym_studio.lab.commands as mod

    monkeypatch.setattr(mod, "MAX_JSON", 100)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_HANG", "1")
    monkeypatch.setenv("FAKE_STDOUT", "x" * 5000)
    start = time.monotonic()
    with pytest.raises(CommandError, match="limit"):
        run_json(["x"], cwd=tmp_path, prefix=FAKE, timeout_s=60)
    assert time.monotonic() - start < 30


def test_run_json_refuses_huge_stdout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import fabricgym_studio.lab.commands as mod

    monkeypatch.setattr(mod, "MAX_JSON", 100)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", json.dumps(["x" * 500]))
    with pytest.raises(CommandError):
        run_json(["x"], cwd=tmp_path, prefix=FAKE, timeout_s=10)


def test_needs_acceptance_exit_code(
    runner: CommandRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = cmd(["x"], needs_acceptance=Acceptance(3, ("--yes",)))
    run = run_fake(runner, "a1", tmp_path, monkeypatch, FAKE_EXIT="3")
    assert run.wait(10) == 3
    assert needs_acceptance(run, c)
    assert not needs_acceptance(run, cmd(["x"]))
    run2 = run_fake(runner, "a1", tmp_path, monkeypatch, FAKE_EXIT="0")
    assert run2.wait(10) == 0
    assert not needs_acceptance(run2, c)


class _BrokenLog:
    def write(self, data: bytes) -> int:
        raise OSError("No space left on device")

    def flush(self) -> None:
        raise OSError("No space left on device")

    def close(self) -> None:
        pass


def test_log_failure_keeps_lab_busy_until_child_exits(
    runner: CommandRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fabricgym_studio.lab.commands as mod

    monkeypatch.setattr(mod, "_open_log", lambda path: _BrokenLog())
    gate = tmp_path / "gate"
    run = run_fake(runner, "a1", tmp_path, monkeypatch, "sleep", FAKE_GATE=str(gate))
    poll(lambda: "a" in run.output())  # the child's first line was read despite the log failing
    assert runner.active() == [run]
    with pytest.raises(BusyError):
        runner.start("a1", "deploy", [], cwd=tmp_path)
    gate.touch()
    assert run.wait(10) == 0
    assert run.returncode == 0
    assert runner.active() == []


def test_failed_start_kills_child_and_frees_lab(
    runner: CommandRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pidfile = tmp_path / "pid"
    gate = tmp_path / "gate"
    boom = {"on": True}
    real = CommandRunner._write_marker

    def flaky(self: CommandRunner) -> None:
        if boom["on"]:
            raise OSError("marker unwritable")
        real(self)

    monkeypatch.setattr(CommandRunner, "_write_marker", flaky)
    with pytest.raises(OSError, match="marker"):
        run_fake(
            runner,
            "a1",
            tmp_path,
            monkeypatch,
            "sleep",
            FAKE_GATE=str(gate),
            FAKE_PIDFILE=str(pidfile),
        )
    assert runner.active() == []
    assert runner.get("a1") is None
    if pidfile.exists():
        assert not alive(int(pidfile.read_text()))
    boom["on"] = False
    gate.touch()
    assert run_fake(runner, "a1", tmp_path, monkeypatch).wait(10) == 0


def test_failed_start_keeps_the_last_good_log(
    runner: CommandRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert run_fake(runner, "a1", tmp_path, monkeypatch).wait(10) == 0
    log = tmp_path / "state" / "lab-commands" / "a1.log"
    good = log.read_text()
    with pytest.raises(OSError):
        runner.start("a1", "deploy", [], cwd=tmp_path / "missing")
    assert log.read_text() == good


@pytest.mark.parametrize("bad", ["../x", "A1", "", "a b", "x/y"])
def test_start_refuses_odd_lab_ids(runner: CommandRunner, tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError):
        runner.start(bad, "deploy", [], cwd=tmp_path)


def test_start_accepts_workspace_id(runner: CommandRunner, tmp_path: Path) -> None:
    assert runner.start("workspace", "deploy", ["a"], cwd=tmp_path).wait(10) == 0


# Output by position (ui-refinement.md#output): positions are absolute byte offsets in the
# run's whole output, so they stay right when the 1 MiB buffer drops its oldest bytes.


def fresh_run() -> Run:
    return Run("a1", "deploy", ["a"], 0.0)


def test_output_since_returns_only_what_follows_the_position() -> None:
    run = fresh_run()
    run._append(b"one\ntwo\n")
    assert run.output_since(0) == ("one\ntwo\n", 8, False)
    run._append(b"three\n")
    assert run.output_since(8) == ("three\n", 14, False)
    assert run.output_since(14) == ("", 14, False)
    assert run.end_position() == 14
    # A position past the end (another run's) asks for nothing and is brought back to the end.
    assert run.output_since(99) == ("", 14, False)


def test_a_dropped_position_is_trimmed_and_gets_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    import fabricgym_studio.lab.commands as mod

    monkeypatch.setattr(mod, "MAX_BUFFER", 10)
    run = fresh_run()
    run._append(b"0123456789")
    run._append(b"abcde")
    assert run.output() == "56789abcde"
    assert run.end_position() == 15
    assert run.output_since(2) == ("56789abcde", 15, True)
    assert run.output_since(5) == ("56789abcde", 15, False)
    assert run.output_since(12) == ("cde", 15, False)


def test_a_character_cut_by_the_trim_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    import fabricgym_studio.lab.commands as mod

    monkeypatch.setattr(mod, "MAX_BUFFER", 10)
    run = fresh_run()
    run._append(b"abcd" + "é".encode() + b"fghijklmn")  # 15 bytes: the cut falls inside é
    assert run.output() == "fghijklmn"
    assert run.output_since(0) == ("fghijklmn", 15, True)
    assert run.end_position() == 15


def test_a_character_across_a_poll_boundary_waits_for_its_end() -> None:
    run = fresh_run()
    euro = "€".encode()
    run._append(b"x" + euro[:2])
    assert run.output_since(0) == ("x", 1, False)
    assert run.activity() == "x"
    run._append(euro[2:] + b"\n")
    assert run.output_since(1) == ("€\n", 5, False)
    # A stale position past the end never lands after a character still arriving.
    run._append(euro[:2])
    assert run.output_since(99) == ("", 5, False)
    run._append(euro[2:])
    assert run.output_since(5) == ("€", 8, False)
    run._done.set()
    run._append(euro[:1])
    text, nxt, _ = run.output_since(8)
    assert nxt == 9 and len(text) == 1


@pytest.mark.parametrize("cap", [1 << 20, 64])
def test_polls_from_each_next_together_equal_the_whole_output(
    monkeypatch: pytest.MonkeyPatch, cap: int
) -> None:
    import fabricgym_studio.lab.commands as mod

    monkeypatch.setattr(mod, "MAX_BUFFER", cap)
    whole = "héllo wörld € 😀 ok\n" * 40
    data = whole.encode()
    run = fresh_run()
    pos, got = 0, []
    for i in range(0, len(data), 3):  # 3-byte chunks split most multi-byte characters
        run._append(data[i : i + 3])
        text, pos, trimmed = run.output_since(pos)
        assert not trimmed and "�" not in text
        got.append(text)
    assert "".join(got) == whole
    assert pos == run.end_position() == len(data)


def test_activity_is_the_last_non_empty_line() -> None:
    run = fresh_run()
    assert run.activity() is None
    run._append(b"step one\nConfiguring BGP on leaf2  \n\n   \n")
    assert run.activity() == "Configuring BGP on leaf2"
    run._append(b"10%\r20%\r")
    assert run.activity() == "20%"
    run._append(b"\n" + b"y" * 500 + b"\n")
    activity = run.activity()
    assert activity is not None and len(activity) <= 200 and activity.endswith("…")


def test_run_records_when_it_ended(
    runner: CommandRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = run_fake(runner, "a1", tmp_path, monkeypatch, FAKE_EXIT="0")
    assert run.wait(10) == 0
    assert run.ended_at is not None and run.ended_at >= run.started_at


def test_logged_run_reads_by_position_from_a_character_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fabricgym_studio.lab.commands as mod

    monkeypatch.setattr(mod, "MAX_BUFFER", 10)
    logs = tmp_path / "state" / "lab-commands"
    logs.mkdir(parents=True)
    # 16 bytes: the last 10 start inside é, which is skipped rather than shown as U+FFFD.
    (logs / "a1.log").write_bytes(b"aaaaa" + "é".encode() + b"bbbbbbbbb")
    logged = CommandRunner(tmp_path / "state", prefix=FAKE).last_logged("a1")
    assert logged is not None
    assert logged.output == "bbbbbbbbb"
    # Positions are absolute in the whole log, as a live run's are: the kept bytes start at 7.
    assert logged.output_since(0) == ("bbbbbbbbb", 16, True)
    assert logged.output_since(7) == ("bbbbbbbbb", 16, False)
    assert logged.output_since(13) == ("bbb", 16, False)
    assert logged.end_position() == 16
    assert logged.activity() == "bbbbbbbbb"
    assert logged.id == "logged"  # no record says which run wrote it


def test_a_restart_keeps_positions_and_the_run_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fabricgym_studio.lab.commands as mod

    monkeypatch.setattr(mod, "MAX_BUFFER", 12)
    runner = CommandRunner(tmp_path / "state", prefix=FAKE)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT", "".join(f"line{i}\n" for i in range(10)))
    run = runner.start("a1", "x", [], cwd=tmp_path)
    assert run.wait(10) == 0
    logged = CommandRunner(tmp_path / "state", prefix=FAKE).last_logged("a1")
    assert logged is not None
    assert logged.id == run.id
    assert logged.end_position() == run.end_position()
    assert logged.output_since(run.end_position() - 6) == run.output_since(run.end_position() - 6)
    assert logged.output_since(0) == run.output_since(0)


def test_each_run_has_its_own_id(
    runner: CommandRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = run_fake(runner, "a1", tmp_path, monkeypatch, FAKE_EXIT="0")
    assert first.wait(10) == 0
    second = run_fake(runner, "a1", tmp_path, monkeypatch, FAKE_EXIT="0")
    assert second.wait(10) == 0
    assert first.id and second.id and first.id != second.id


def test_a_run_whose_watcher_failed_has_ended() -> None:
    run = fresh_run()
    assert not run.ended
    run._done.set()  # the watcher's finally, with no exit code
    assert run.ended and run.returncode is None


# --- commands print unwrapped; the browser wraps at display time ---


def test_a_command_is_started_too_wide_to_wrap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A pipe is no terminal, so Rich in the command would break its lines at 80 columns.
    # The studio's own terminal is not the panel either: its COLUMNS is replaced.
    monkeypatch.setenv("COLUMNS", "37")
    show = "import os; print(os.environ.get('COLUMNS'))"
    runner = CommandRunner(tmp_path / "state", prefix=(sys.executable, "-c", show))
    run = runner.start("c1", "deploy", [], cwd=tmp_path)
    assert run.wait(10) == 0
    assert run.output().strip() == str(NO_WRAP_COLUMNS)


def test_a_long_rich_line_comes_through_whole(tmp_path: Path) -> None:
    line = "report written to /" + "/".join(["readme-demo-e2e2"] * 12)
    script = f"from rich.console import Console; Console().print({line!r})"
    runner = CommandRunner(tmp_path / "state", prefix=(sys.executable, "-c", script))
    run = runner.start("c1", "deploy", [], cwd=tmp_path)
    assert run.wait(10) == 0
    assert run.output() == line + "\n"
