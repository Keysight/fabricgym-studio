"""Compare render jobs: one worker process per ordered run set (spec
"Compare reports"). At most ``workers`` run at once; the rest wait."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal, TypeGuard

from fabricgym_studio.compare_cache import (
    STAGING_DIRNAME,
    RenderKey,
    ReportOutcome,
    clear_staging,
    load,
    promote,
    read_index,
)
from fabricgym_studio.render_worker import PROGRESS_FILE, has_errors
from fabricgym_studio.tasks import Steps

RENDER_TIMEOUT_S = 600
JobState = Literal["waiting", "running", "done", "failed"]


@dataclass
class Job:
    key: RenderKey
    state: JobState
    submitted: float
    started: float | None = None
    # When the job ended, however it ended (rendered, failed, timed out); with ``started``,
    # how long a failed render ran, which its task panel says.
    ended: float | None = None
    result_dir: Path | None = None
    outcomes: list[ReportOutcome] | None = None
    cached: bool = False
    failure: str | None = None
    run_dirs: tuple[Path, ...] = ()
    cacheable: bool = True
    proc: subprocess.Popen | None = field(default=None, repr=False)
    # Filled by ``RenderJobs.snapshot`` only: the reports a running job's worker has
    # recorded, and how many renders are ahead of a waiting one.
    progress: Steps | None = None
    queue_ahead: int | None = None


class RenderJobs:
    def __init__(
        self,
        root: Path,
        *,
        workers: int = 1,
        command: Sequence[str] = (sys.executable, "-m", "fabricgym_studio.render_worker"),
        timeout: float = RENDER_TIMEOUT_S,
        still_valid: Callable[[RenderKey], bool] = lambda key: True,
    ) -> None:
        if workers < 1:
            raise ValueError("render workers must be at least 1")
        self._root = Path(root)
        self._workers = workers
        self._command = tuple(command)
        self._timeout = timeout
        self._still_valid = still_valid
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._waiting: list[str] = []
        self._closed = False
        clear_staging(self._root)

    def get(self, digest: str) -> Job | None:
        with self._lock:
            return self._jobs.get(digest)

    def snapshot(self, job: Job) -> Job:
        """A copy of ``job`` taken under the lock, so its state, outcomes and
        result directory belong together while a page is rendered from it.

        A running job carries the worker's progress record (``None`` until the
        first one, or for one it cannot read); a waiting job, how many renders are
        ahead of it: those running and those earlier in the queue."""
        with self._lock:
            outcomes = list(job.outcomes) if job.outcomes is not None else None
            queue_ahead = None
            if job.state == "waiting":
                digest = job.key.digest()
                earlier = self._waiting.index(digest) if digest in self._waiting else 0
                queue_ahead = self._running_locked() + earlier
            copy = replace(job, outcomes=outcomes, queue_ahead=queue_ahead, progress=None)
        # Read outside the lock: the file is the worker's, and a job that ends
        # meanwhile only makes the read miss, which is "no steps".
        if copy.state == "running" and copy.result_dir is not None:
            copy.progress = _read_progress(copy.result_dir)
        return copy

    def result_dir(self, digest: str) -> Path | None:
        with self._lock:
            job = self._jobs.get(digest)
            return job.result_dir if job is not None and job.state == "done" else None

    def submit(self, key: RenderKey, run_dirs: Sequence[Path], *, cacheable: bool) -> Job:
        digest = key.digest()
        with self._lock:
            existing = self._jobs.get(digest)
            if existing is not None and existing.state in ("waiting", "running"):
                return existing
            if (
                existing is not None
                and existing.state == "done"
                and existing.cached
                and load(self._root, key) is not None
            ):
                return existing
            # A cached job whose files were damaged falls through to a re-render;
            # promote() replaces the damaged directory.
            if existing is not None and existing.result_dir and not existing.cached:
                _remove(existing.result_dir)
            if cacheable:
                outcomes = load(self._root, key)
                if outcomes is not None:
                    job = Job(
                        key,
                        "done",
                        time.time(),
                        result_dir=self._root / digest,
                        outcomes=outcomes,
                        cached=True,
                    )
                    self._jobs[digest] = job
                    return job
            job = Job(key, "waiting", time.time(), run_dirs=tuple(run_dirs), cacheable=cacheable)
            self._jobs[digest] = job
            self._waiting.append(digest)
            self._start_waiting_locked()
            return job

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            running = [j for j in self._jobs.values() if j.state == "running" and j.proc]
        for job in running:
            _kill(job.proc)

    # -- internals ---------------------------------------------------------

    def _running_locked(self) -> int:
        return sum(1 for j in self._jobs.values() if j.state == "running")

    def _start_waiting_locked(self) -> None:
        while self._waiting and self._running_locked() < self._workers and not self._closed:
            job = self._jobs[self._waiting.pop(0)]
            staging = self._root / STAGING_DIRNAME / f"{job.key.digest()}-{uuid.uuid4().hex[:8]}"
            spec = staging.parent / f"{staging.name}.json"
            try:
                staging.mkdir(parents=True)
                spec.write_text(
                    json.dumps(
                        {
                            "run_dirs": [str(d) for d in job.run_dirs],
                            "out_dir": str(staging),
                            "show_findings": job.key.show_findings,
                        }
                    )
                )
                proc = subprocess.Popen([*self._command, str(spec)])
            except Exception as exc:  # noqa: BLE001 - any start failure fails this job only
                _remove(staging)
                spec.unlink(missing_ok=True)
                job.failure = f"could not start the render worker: {type(exc).__name__}: {exc}"
                job.state, job.ended = "failed", time.time()
                continue
            job.proc, job.started, job.result_dir = proc, time.time(), staging
            job.state = "running"
            threading.Thread(target=self._watch, args=(job, spec), daemon=True).start()

    def _watch(self, job: Job, spec: Path) -> None:
        assert job.proc is not None and job.result_dir is not None
        staging = job.result_dir
        outcomes: list[ReportOutcome] | None = None
        promote_to: Path | None = None
        try:
            try:
                code = job.proc.wait(timeout=self._timeout)
                failure = None if code == 0 else _describe_exit(code)
            except subprocess.TimeoutExpired:
                _kill(job.proc)
                failure = f"timed out after {self._timeout:g} s"
            spec.unlink(missing_ok=True)
            if failure is None:
                outcomes = read_index(staging)
                if outcomes is None:
                    failure = "the worker exited without writing its index"
                elif job.cacheable and not has_errors(outcomes) and self._still_valid(job.key):
                    promote_to = promote(staging, self._root, job.key)
        except Exception as exc:  # noqa: BLE001 - never leave the job "running"
            failure = f"{type(exc).__name__}: {exc}"
            promote_to = None
        with self._lock:
            job.proc, job.ended = None, time.time()
            if failure is not None:
                _remove(staging)
                job.failure, job.result_dir = failure, None
                job.state = "failed"
            else:
                job.outcomes = outcomes
                if promote_to is not None:
                    job.result_dir, job.cached = promote_to, True
                job.state = "done"
            self._start_waiting_locked()


def _read_progress(directory: Path) -> Steps | None:
    """The worker's progress record as steps of the unit "Report", or ``None`` for a
    missing, torn or malformed one: the panel then shows no steps, never an error."""
    try:
        data = json.loads((directory / PROGRESS_FILE).read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    done, total, title = data.get("done"), data.get("total"), data.get("title")
    if not (_is_int(done) and _is_int(total) and isinstance(title, str)):
        return None
    if not 0 <= done <= total or total < 1:
        return None
    return Steps(done=done, total=total, label=title, unit="Report")


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _describe_exit(code: int) -> str:
    if code < 0:
        sig = -code
        try:
            name = signal.Signals(sig).name
        except ValueError:
            name = f"signal {sig}"
        if sig == signal.SIGKILL:
            return f"killed by {name}; the system most likely ran out of memory"
        return f"killed by {name}"
    return f"exit status {code}"


def _kill(proc: subprocess.Popen | None) -> None:
    if proc is not None and proc.poll() is None:
        try:
            os.kill(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def _remove(path: Path | None) -> None:
    if path is not None:
        shutil.rmtree(path, ignore_errors=True)
