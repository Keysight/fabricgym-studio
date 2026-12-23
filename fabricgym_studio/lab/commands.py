"""Build argument lists from the description's commands and run core's CLI as child processes.

An argument list is never a shell line: every value reaches it from a declared source (the
lab's parts, a field of an input file, the lab path, or a user value matching its declared
pattern), and none of them may be read as an option. A lab runs one command at a time.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from fabricgym_studio.daemon import process_start
from fabricgym_studio.lab.description import Command, Placeholder
from fabricgym_studio.lab.pipelines import LabFile, Parsed

MARKER_FILE = "fabricgym-studio-commands.json"
LOG_DIR = "lab-commands"
MAX_BUFFER = 1 << 20
MAX_JSON = 16 << 20
DEFAULT_PREFIX = (sys.executable, "-m", "fabricgym")
KILL_GRACE_S = 5.0
COUNT_TIMEOUT_S = 30.0
"""How long one lab's ``build-status`` or a guide command may take before its result is a failure."""
NO_WRAP_COLUMNS = 10000
"""The console width a command is started with: too wide for Rich ever to break a line. Its
stdout is a pipe, so Rich would otherwise break lines at 80 columns; the output panel wraps
them in the browser instead, at whatever width the window has when it is read. Off a
terminal core prints no full-width bars or panels in the commands the studio runs (its run
progress is plain log lines), and its tables shrink to their content."""

_TOKEN = re.compile(r"\{(\w+)\}")


class ArgvError(Exception):
    """An argument list cannot be built from the command and the values given."""


class CommandError(Exception):
    """A command that should print JSON failed; ``args[0]`` is its output."""


class BusyError(Exception):
    def __init__(self, running: Run) -> None:
        super().__init__(f"{running.lab_id} is already running {running.action}")
        self.running = running


def _derived_label(fabric: str, site: str, default_site: str | None) -> str:
    """``fabric`` for the description's default site (the bound pattern's default), else
    ``fabric@site``; the same rule as ``pipelines.file_label``."""
    return fabric if site == default_site else f"{fabric}@{site}"


class _Resolver:
    def __init__(
        self,
        cmd: Command,
        ctx: Mapping[str, str],
        files: Mapping[str, LabFile],
        user: Mapping[str, str],
        part_pattern: str,
        default_site: str | None,
    ) -> None:
        self._default_site = default_site
        self._cmd = cmd
        self._ctx = ctx
        self._files = files
        self._user = user
        self._part = re.compile(part_pattern)
        self._parsed = Parsed()

    def _part_value(self, name: str) -> str | None:
        value = self._ctx.get(name)
        if value is None:
            return None
        if not isinstance(value, str) or not self._part.fullmatch(value):
            raise ArgvError(f"{name} {value!r} is not a valid name")
        if value.startswith("-"):
            raise ArgvError(f"{name} {value!r} would be read as an option")
        return value

    def value(self, name: str) -> str | None:
        """The value of ``{name}``, or None when it is an optional placeholder left unset."""
        if name in ("fabric", "site"):
            return self._need(name, self._part_value(name))
        if name == "label":
            fabric = self._need("fabric", self._part_value("fabric"))
            site = self._need("site", self._part_value("site"))
            label = _derived_label(fabric, site, self._default_site)
            given = self._ctx.get("label")
            if given is not None and given != label:
                raise ArgvError(f"label {given!r} does not match {label!r}")
            return label
        if name == "lab":
            lab = self._ctx.get("lab")
            if not isinstance(lab, str) or not os.path.isabs(lab):
                raise ArgvError("the lab path must be absolute")
            return lab
        decl = self._cmd.placeholders.get(name)
        if decl is None and name in self._ctx:
            # A kind's own pattern part (the {name} of a credentials scaffold), declared nowhere.
            return self._need(name, self._part_value(name))
        if decl is None:
            raise ArgvError(f"placeholder {{{name}}} has no declared source")
        raw = self._declared(decl)
        if raw is None:
            if decl.optional:
                return None
            raise ArgvError(f"{name} is required")
        return raw

    @staticmethod
    def _need(name: str, value: str | None) -> str:
        if value is None:
            raise ArgvError(f"{name} is required")
        return value

    def _declared(self, decl: Placeholder) -> str | None:
        if decl.source == "field":
            f = self._files.get(decl.kind or "")
            if f is None or decl.field is None:
                return None
            try:
                value = self._parsed.raw_field(f, decl.field)
            except ValueError as exc:
                if decl.optional and f.kind is not None and f.kind.origin == "generated":
                    # A generated file is what the command rewrites, so one it cannot read
                    # must not block that command: the value is left unset.
                    return None
                raise ArgvError(f"{decl.name}: {exc}") from None
            if value is None:
                return None
            if not isinstance(value, str):
                raise ArgvError(f"{decl.name}: {f.rel} field {decl.field!r} is not a string")
            if not self._part.fullmatch(value):
                raise ArgvError(f"{decl.name}: {value!r} is not a valid name")
            return value
        value = self._user.get(decl.name)
        if value is None or value == "":
            return None
        if decl.pattern is None or not re.fullmatch(decl.pattern, value):
            raise ArgvError(f"{decl.name}: {value!r} does not match the allowed pattern")
        if value.startswith("-"):
            raise ArgvError(f"{decl.name}: {value!r} would be read as an option")
        return value

    def fill(self, text: str) -> str | None:
        missing = False

        def sub(m: re.Match[str]) -> str:
            nonlocal missing
            v = self.value(m.group(1))
            if v is None:
                missing = True
                return ""
            return v

        out = _TOKEN.sub(sub, text)
        return None if missing else out


def build_argv(
    cmd: Command,
    ctx: Mapping[str, str],
    *,
    files: Mapping[str, LabFile],
    user: Mapping[str, str],
    part_pattern: str,
    default_site: str | None,
) -> list[str]:
    """The argument list for ``cmd`` (without the program prefix), or ``ArgvError``.

    ``ctx`` holds ``fabric``, ``site`` and ``lab``; only the parts the argv uses are needed.
    ``label`` is derived from them (``default_site`` is the site a label leaves out:
    ``pipelines.default_site(desc)``) and, if ``ctx`` also names one, must equal it.
    """
    r = _Resolver(cmd, ctx, files, user, part_pattern, default_site)
    out: list[str] = []
    for item in cmd.argv:
        if isinstance(item, tuple):
            group = [r.fill(t) for t in item]
            if all(g is not None for g in group):
                out.extend(g for g in group if g is not None)
        else:
            filled = r.fill(item)
            if filled is None:
                raise ArgvError(f"{item!r} has an unset placeholder")
            out.append(filled)
    return out


_LAB_ID = re.compile(r"[0-9a-f]+|workspace")


def _open_log(path: Path) -> IO[bytes]:
    return path.open("wb")


def _kill_group(proc: subprocess.Popen[Any], sig: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, sig)


ACTIVITY_MAX = 200
"""The longest step line a run's last output line is shown as, in characters."""


def _is_continuation(byte: int) -> bool:
    return byte & 0xC0 == 0x80


def _lead_skip(data: bytes | bytearray) -> int:
    """How many bytes at the front of ``data`` continue a character cut off before it."""
    n = 0
    while n < min(3, len(data)) and _is_continuation(data[n]):
        n += 1
    return n


def _complete_len(data: bytes | bytearray) -> int:
    """The length of ``data`` up to its last complete UTF-8 character: an incomplete sequence
    at the end (the rest of it not yet read) is left out."""
    i = len(data) - 1
    while i >= max(0, len(data) - 4) and _is_continuation(data[i]):
        i -= 1
    if i < 0:
        return len(data)
    lead = data[i]
    need = (
        2 if lead & 0xE0 == 0xC0 else 3 if lead & 0xF0 == 0xE0 else 4 if lead & 0xF8 == 0xF0 else 1
    )
    return i if len(data) - i < need else len(data)


def _since(data: bytes, base: int, pos: int, *, complete: bool) -> tuple[str, int, bool]:
    """The text after absolute position ``pos`` of an output whose kept bytes ``data`` start
    at ``base``: (text, the position after it, whether ``pos`` had been dropped). Unless
    ``complete``, the text stops before an incomplete last character, and so does a stale
    position past the end."""
    trimmed = pos < base
    end = len(data) if complete else _complete_len(data)
    start = 0 if trimmed else min(pos - base, end)
    return data[start:end].decode("utf-8", errors="replace"), base + end, trimmed


def last_line(data: bytes) -> str | None:
    """The last non-empty line of ``data``, cut to ``ACTIVITY_MAX`` characters: the output
    shown as a step line, as it is, with nothing read from it (ui-refinement.md#command-progress)."""
    tail = data[: _complete_len(data)].rstrip()
    if not tail:
        return None
    cut = max(tail.rfind(b"\n"), tail.rfind(b"\r"))
    line = tail[cut + 1 :][: ACTIVITY_MAX * 4].decode("utf-8", errors="replace").strip()
    return line if len(line) <= ACTIVITY_MAX else line[: ACTIVITY_MAX - 1] + "…"


@dataclass
class Run:
    lab_id: str
    action: str
    argv: list[str]
    started_at: float
    id: str = field(default_factory=lambda: secrets.token_hex(6))
    """Which run this is, kept in its record: a poll that names another run is stale."""
    pid: int = 0
    pid_started: str | None = None
    returncode: int | None = None
    ended_at: float | None = None
    label: str | None = None
    """What the command acts on ("clos@s1"), as its confirmation names it; kept in its record."""
    _buffer: bytearray = field(default_factory=bytearray, repr=False)
    _dropped: int = field(default=0, repr=False)
    """Bytes of output dropped from the front of ``_buffer``: where it starts in the whole."""
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _done: threading.Event = field(default_factory=threading.Event, repr=False)

    def output(self) -> str:
        with self._lock:
            return bytes(self._buffer).decode("utf-8", errors="replace")

    def output_since(self, pos: int) -> tuple[str, int, bool]:
        """The output after absolute byte position ``pos`` of the run's whole output: (text,
        the position just after it, ``trimmed``). ``trimmed``: ``pos`` was dropped from the
        buffer, so the text starts at the oldest byte kept. While the run goes on, the text
        stops before a character whose bytes have not all arrived; the next poll gets it."""
        complete = self._done.is_set()  # read first: once set, the buffer is final
        with self._lock:
            # From the poll's position on, but with the last bytes always, so a character
            # still arriving is seen even by a stale position past the end.
            skip = min(max(0, pos - self._dropped), max(0, len(self._buffer) - 4))
            data, base = bytes(self._buffer[skip:]), self._dropped + skip
        return _since(data, base, pos, complete=complete)

    def end_position(self) -> int:
        """The position just after the output so far, the unit of ``output_since``."""
        with self._lock:
            return self._dropped + len(self._buffer)

    def activity(self) -> str | None:
        """The last non-empty line of the output so far, cut to one line."""
        window = ACTIVITY_MAX * 4 + 4096  # a longer last line is shown from inside it
        with self._lock:
            data = bytes(self._buffer[-window:])
        return last_line(data[_lead_skip(data) :] if len(data) == window else data)

    @property
    def ended(self) -> bool:
        """The run has ended and released its lab (its exit code may still be None, when
        its watcher failed before the process reported one)."""
        return self._done.is_set()

    def wait(self, timeout: float | None = None) -> int | None:
        """Block until the run has ended and released its lab; None if ``timeout`` passes."""
        if not self._done.wait(timeout):
            return None
        return self.returncode

    def _append(self, chunk: bytes) -> None:
        with self._lock:
            self._buffer += chunk
            if len(self._buffer) > MAX_BUFFER:
                drop = len(self._buffer) - MAX_BUFFER
                # Never keep the tail of a character whose start was dropped.
                drop += _lead_skip(self._buffer[drop : drop + 3])
                del self._buffer[:drop]
                self._dropped += drop


@dataclass(frozen=True)
class LoggedRun:
    """A lab's last run as its log and record left it, read back after a studio restart.

    ``argv`` and ``action`` are None when the run's record is missing or unreadable;
    ``returncode`` is None when the run had not ended when the studio stopped. ``data`` is
    the log's last bytes, from ``base`` in the whole log: positions are absolute, as the
    live run's were. ``id`` is the run's (``"logged"`` when no record names it); ``label``
    what it acted on, from the record (None when it names none)."""

    action: str | None
    argv: list[str] | None
    returncode: int | None
    data: bytes
    base: int = 0
    id: str = "logged"
    label: str | None = None

    @property
    def output(self) -> str:
        return self.data.decode("utf-8", errors="replace")

    def output_since(self, pos: int) -> tuple[str, int, bool]:
        """As ``Run.output_since``, over the bytes the log kept."""
        return _since(self.data, self.base, pos, complete=True)

    def end_position(self) -> int:
        return self.base + len(self.data)

    def activity(self) -> str | None:
        return last_line(self.data)


def _write_record(path: Path, run: Run) -> None:
    """The record beside a run's log: what ran and how it ended (best effort)."""
    record = {
        "id": run.id,
        "action": run.action,
        "label": run.label,
        "argv": run.argv,
        "returncode": run.returncode,
    }
    with contextlib.suppress(OSError):
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(record))
        os.replace(tmp, path)


def _read_record(path: Path) -> dict[str, Any]:
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


class CommandRunner:
    def __init__(self, state_dir: Path, *, prefix: Sequence[str] = DEFAULT_PREFIX) -> None:
        self._state = Path(state_dir)
        self._prefix = tuple(prefix)
        self._lock = threading.Lock()
        self._active: dict[str, Run] = {}
        self._last: dict[str, Run] = {}

    @property
    def state_dir(self) -> Path:
        """Where the logs and the running-commands marker are kept."""
        return self._state

    def get(self, lab_id: str) -> Run | None:
        with self._lock:
            return self._active.get(lab_id) or self._last.get(lab_id)

    def active(self) -> list[Run]:
        with self._lock:
            return list(self._active.values())

    def last_logged(self, lab_id: str) -> LoggedRun | None:
        """The lab's last run from its log and record in the state directory (the last
        ``MAX_BUFFER`` bytes of output), or None when this lab has no log."""
        if not _LAB_ID.fullmatch(lab_id):
            return None
        log = self._state / LOG_DIR / f"{lab_id}.log"
        try:
            with log.open("rb") as f:
                start = f.seek(max(0, f.seek(0, os.SEEK_END) - MAX_BUFFER))
                data = f.read()
        except OSError:
            return None
        skip = _lead_skip(data) if start else 0  # the cut fell inside a character
        record = _read_record(log.with_suffix(".json"))
        action, argv, code = record.get("action"), record.get("argv"), record.get("returncode")
        run_id, label = record.get("id"), record.get("label")
        return LoggedRun(
            action=action if isinstance(action, str) else None,
            argv=argv if isinstance(argv, list) and all(isinstance(a, str) for a in argv) else None,
            returncode=code if isinstance(code, int) and not isinstance(code, bool) else None,
            data=data[skip:],
            base=start + skip,
            id=run_id if isinstance(run_id, str) and run_id else "logged",
            label=label if isinstance(label, str) and label else None,
        )

    def start(
        self, lab_id: str, action: str, argv: list[str], *, cwd: Path, label: str | None = None
    ) -> Run:
        if not _LAB_ID.fullmatch(lab_id):
            raise ValueError(f"invalid lab id {lab_id!r}")
        run = Run(lab_id, action, list(argv), time.time(), label=label)
        # The lock is held across the spawn: it is a fork+exec, and one global lock keeps the
        # busy check, the registration and the marker consistent. Acceptable at this scale.
        with self._lock:
            running = self._active.get(lab_id)
            if running is not None:
                raise BusyError(running)
            proc = subprocess.Popen(
                [*self._prefix, *argv],
                cwd=cwd,
                env={**os.environ, "COLUMNS": str(NO_WRAP_COLUMNS)},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            run.pid = proc.pid
            log: IO[bytes] | None = None
            try:
                run.pid_started = process_start(proc.pid)
                log_dir = self._state / LOG_DIR
                log_dir.mkdir(parents=True, exist_ok=True)
                log = _open_log(log_dir / f"{lab_id}.log")
                _write_record(log_dir / f"{lab_id}.json", run)
                self._active[lab_id] = run
                self._last[lab_id] = run
                self._write_marker()
                threading.Thread(
                    target=self._watch, args=(run, proc, log), name=f"run-{lab_id}", daemon=True
                ).start()
            except BaseException:
                _kill_group(proc, signal.SIGKILL)
                proc.wait()
                if proc.stdout is not None:
                    proc.stdout.close()
                if log is not None:
                    with contextlib.suppress(Exception):
                        log.close()
                if self._active.get(lab_id) is run:
                    del self._active[lab_id]
                    if self._last.get(lab_id) is run:
                        del self._last[lab_id]
                    with contextlib.suppress(Exception):
                        self._write_marker()
                raise
        return run

    def _watch(self, run: Run, proc: subprocess.Popen[bytes], log: IO[bytes] | None) -> None:
        try:
            try:
                assert proc.stdout is not None
                while chunk := proc.stdout.read1(65536):  # type: ignore[attr-defined]
                    run._append(chunk)
                    if log is not None:
                        try:
                            log.write(chunk)
                            log.flush()
                        except Exception:  # disk full or the like: keep draining, stop logging
                            with contextlib.suppress(Exception):
                                log.close()
                            log = None
            except Exception:
                _kill_group(proc, signal.SIGKILL)
            run.returncode = proc.wait()
            run.ended_at = time.time()
            _write_record(self._state / LOG_DIR / f"{run.lab_id}.json", run)
        finally:
            if log is not None:
                with contextlib.suppress(Exception):
                    log.close()
            try:
                with self._lock:
                    if self._active.get(run.lab_id) is run:
                        del self._active[run.lab_id]
                    with contextlib.suppress(Exception):
                        self._write_marker()
            finally:
                run._done.set()

    def _write_marker(self) -> None:
        """Caller holds the lock."""
        marker = self._state / MARKER_FILE
        if not self._active:
            marker.unlink(missing_ok=True)
            return
        entries = [
            {"pid": r.pid, "lab": r.lab_id, "action": r.action, "started": r.pid_started}
            for r in self._active.values()
        ]
        tmp = marker.with_name(marker.name + ".tmp")
        tmp.write_text(json.dumps(entries))
        os.replace(tmp, marker)


def _capture(
    argv: Sequence[str],
    *,
    cwd: Path,
    prefix: Sequence[str],
    timeout_s: float,
) -> tuple[str, str]:
    """Run a short command; return ``(stdout, stderr)`` or raise ``CommandError``.

    Raises on timeout, output over ``MAX_JSON``, or a nonzero exit (message: stderr, else stdout).
    """
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(
            [*prefix, *argv],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            start_new_session=True,
        )
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                proc.wait(timeout=0.05)
                break
            except subprocess.TimeoutExpired:
                pass
            if os.fstat(out.fileno()).st_size > MAX_JSON:
                _kill_group(proc, signal.SIGKILL)
                proc.wait()
                raise CommandError(f"output is over the {MAX_JSON} byte limit")
            if time.monotonic() >= deadline:
                _kill_group(proc, signal.SIGKILL)
                proc.wait()
                raise CommandError(f"timed out after {timeout_s:g}s")
        _kill_group(proc, signal.SIGKILL)  # grandchildren that outlived the command
        size = os.fstat(out.fileno()).st_size
        if size > MAX_JSON:
            raise CommandError(f"output is {size} bytes, over the {MAX_JSON} byte limit")
        out.seek(0)
        text = out.read().decode("utf-8", errors="replace")
        err.seek(0)
        errors = err.read(65536).decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise CommandError(errors or text)
    return text, errors


def run_text(
    argv: Sequence[str],
    *,
    cwd: Path,
    prefix: Sequence[str] = DEFAULT_PREFIX,
    timeout_s: float,
) -> str:
    """Run a short command and return its stdout exactly; ``CommandError`` on any failure."""
    return _capture(argv, cwd=cwd, prefix=prefix, timeout_s=timeout_s)[0]


def run_json(
    argv: Sequence[str],
    *,
    cwd: Path,
    prefix: Sequence[str] = DEFAULT_PREFIX,
    timeout_s: float,
) -> Any:
    """Run a short command and parse its stdout as JSON; ``CommandError`` on any failure."""
    text, errors = _capture(argv, cwd=cwd, prefix=prefix, timeout_s=timeout_s)
    try:
        return json.loads(text)
    except ValueError:
        raise CommandError(errors or text) from None


def needs_acceptance(run: Run, cmd: Command) -> bool:
    return cmd.needs_acceptance is not None and run.returncode == cmd.needs_acceptance.exit_code


def stopped_by_namespace_change(run: Run | LoggedRun, namespace_exit: int | None) -> bool:
    """Whether ``run`` ended with the exit code the installation description publishes for a
    plugin namespace change (``namespace_exit``, None when it publishes none)."""
    return namespace_exit is not None and run.returncode == namespace_exit
