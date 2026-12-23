import sys
import time
from pathlib import Path

import pytest
from fabricgym.runs import RunEntry

from fabricgym_studio import compare_cache as cc
from fabricgym_studio.render_jobs import RenderJobs

pytestmark = pytest.mark.unit

STANDIN = """
import json, sys, time, pathlib
job = json.loads(pathlib.Path(sys.argv[1]).read_text())
out = pathlib.Path(job["out_dir"])
# out_dir is <results root>/.fabricgym-studio/compare/.staging/<id>; the test writes <results root>/mode
mode_file = out.parents[3] / "mode"
mode = mode_file.read_text().strip() if mode_file.exists() else "ok"
if mode.startswith("sleep"):
    time.sleep(float(mode.split()[1]))
if mode == "crash":
    sys.exit(7)
if mode == "kill":
    import os, signal
    os.kill(os.getpid(), signal.SIGKILL)
status = "error" if mode == "error" else "rendered"
(out / "r.html").write_text("<html>ok</html>")
(out / "index.json").write_text(json.dumps([{"id": "r", "title": "R", "status": status,
    "html": "r.html" if status == "rendered" else None, "verdict": "pass" if status == "rendered" else None,
    "reasons": [], "error": "boom" if status == "error" else None}]))
"""


def _key(*run_ids):
    entries = [
        RunEntry(
            run_id=r,
            path=Path("/x") / r,
            state="finished",
            manifest={},
            manifest_path=None,
            reason=None,
            queryable=True,
            manifest_mtime_ns=1,
        )
        for r in run_ids
    ]
    return cc.make_key(entries, ["r"])


@pytest.fixture
def jobs_factory(tmp_path):
    script = tmp_path / "standin.py"
    script.write_text(STANDIN)
    root = tmp_path / "results" / ".fabricgym-studio" / "compare"
    made = []

    def make(mode="ok", **kw):
        root.parent.parent.mkdir(parents=True, exist_ok=True)
        (root.parent.parent / "mode").write_text(mode)  # <results root>/mode
        jobs = RenderJobs(root, command=(sys.executable, str(script)), **kw)
        made.append(jobs)
        return jobs

    yield make, root
    for jobs in made:
        jobs.shutdown()


def _wait(jobs, digest, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        job = jobs.get(digest)
        if job and job.state in ("done", "failed"):
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {digest} did not finish: {jobs.get(digest)}")


def test_done_job_is_promoted_and_loadable(jobs_factory):
    make, root = jobs_factory
    jobs = make()
    key = _key("a", "b")
    jobs.submit(key, [Path("/a"), Path("/b")], cacheable=True)
    job = _wait(jobs, key.digest())
    assert job.state == "done" and job.cached
    assert cc.load(root, key) is not None
    assert jobs.result_dir(key.digest()) == root / key.digest()


def test_duplicate_submit_joins(jobs_factory):
    make, _ = jobs_factory
    jobs = make(mode="sleep 0.5")
    key = _key("a", "b")
    first = jobs.submit(key, [Path("/a")], cacheable=True)
    second = jobs.submit(key, [Path("/a")], cacheable=True)
    assert first is second


def test_one_worker_queues_a_second_run_set(jobs_factory):
    make, _ = jobs_factory
    jobs = make(mode="sleep 0.5", workers=1)
    k1, k2 = _key("a", "b"), _key("c", "d")
    jobs.submit(k1, [Path("/a")], cacheable=True)
    second = jobs.submit(k2, [Path("/c")], cacheable=True)
    assert second.state == "waiting"
    _wait(jobs, k1.digest())
    assert _wait(jobs, k2.digest()).state == "done"


def test_crash_is_failed_and_not_cached(jobs_factory):
    make, root = jobs_factory
    jobs = make(mode="crash")
    key = _key("a", "b")
    jobs.submit(key, [Path("/a")], cacheable=True)
    job = _wait(jobs, key.digest())
    assert job.state == "failed" and "exit status 7" in job.failure
    assert cc.load(root, key) is None


def test_sigkill_is_reported_as_likely_out_of_memory(jobs_factory):
    make, root = jobs_factory
    jobs = make(mode="kill")
    key = _key("a", "b")
    jobs.submit(key, [Path("/a")], cacheable=True)
    job = _wait(jobs, key.digest())
    assert job.state == "failed"
    assert "SIGKILL" in job.failure and "ran out of memory" in job.failure


def test_shutdown_kills_a_running_worker(jobs_factory):
    make, _ = jobs_factory
    jobs = make(mode="sleep 30")
    key = _key("a", "b")
    job = jobs.submit(key, [Path("/a")], cacheable=True)
    assert job.state == "running"
    proc = job.proc
    jobs.shutdown()
    assert proc.poll() is not None  # the worker is gone, not left behind
    assert _wait(jobs, key.digest()).state == "failed"


def test_timeout_kills_and_reports(jobs_factory):
    make, root = jobs_factory
    jobs = make(mode="sleep 5", timeout=0.3)
    key = _key("a", "b")
    jobs.submit(key, [Path("/a")], cacheable=True)
    job = _wait(jobs, key.digest())
    assert job.state == "failed" and "timed out" in job.failure
    assert cc.load(root, key) is None


def test_errored_report_is_shown_not_cached(jobs_factory):
    make, root = jobs_factory
    jobs = make(mode="error")
    key = _key("a", "b")
    jobs.submit(key, [Path("/a")], cacheable=True)
    job = _wait(jobs, key.digest())
    assert job.state == "done" and not job.cached
    assert job.outcomes[0].status == "error"
    assert cc.load(root, key) is None
    assert jobs.result_dir(key.digest()).parent.name == cc.STAGING_DIRNAME


@pytest.mark.parametrize("reason", ["live", "drift"])
def test_live_runs_or_drift_are_not_cached(jobs_factory, reason):
    make, root = jobs_factory
    if reason == "live":
        jobs = make()
        cacheable = False
    else:
        jobs = make(still_valid=lambda key: False)
        cacheable = True
    key = _key("a", "b")
    jobs.submit(key, [Path("/a")], cacheable=cacheable)
    job = _wait(jobs, key.digest())
    assert job.state == "done" and not job.cached
    assert cc.load(root, key) is None


def test_startup_clears_staging(jobs_factory):
    make, root = jobs_factory
    (root / cc.STAGING_DIRNAME / "old").mkdir(parents=True)
    make()
    assert not (root / cc.STAGING_DIRNAME / "old").exists()


def test_cached_render_on_disk_is_done_without_a_worker(jobs_factory):
    make, root = jobs_factory
    jobs = make()
    key = _key("a", "b")
    jobs.submit(key, [Path("/a")], cacheable=True)
    _wait(jobs, key.digest())
    fresh = make(mode="crash")  # a worker would fail; the cache must answer instead
    job = fresh.submit(key, [Path("/a")], cacheable=True)
    assert job.state == "done" and job.cached


def test_damaged_cached_render_is_rerendered_not_served(jobs_factory):
    make, root = jobs_factory
    jobs = make()
    key = _key("a", "b")
    jobs.submit(key, [Path("/a")], cacheable=True)
    first = _wait(jobs, key.digest())
    assert first.cached
    (root / key.digest() / "r.html").unlink()
    again = jobs.submit(key, [Path("/a")], cacheable=True)
    assert again is not first
    finished = _wait(jobs, key.digest())
    assert finished is again and finished.state == "done" and finished.cached
    assert cc.load(root, key) is not None
    assert (root / key.digest() / "r.html").is_file()


def test_still_valid_raising_fails_the_job_and_frees_the_slot(jobs_factory):
    make, root = jobs_factory

    def boom(key):
        raise RuntimeError("catalog vanished")

    jobs = make(workers=1, still_valid=boom)
    k1, k2 = _key("a", "b"), _key("c", "d")
    jobs.submit(k1, [Path("/a")], cacheable=True)
    jobs.submit(k2, [Path("/c")], cacheable=False)  # never asks still_valid
    first = _wait(jobs, k1.digest())
    assert first.state == "failed" and "RuntimeError: catalog vanished" in first.failure
    assert cc.load(root, k1) is None
    assert _wait(jobs, k2.digest()).state == "done"
    assert not list((root / cc.STAGING_DIRNAME).glob(f"{k1.digest()}-*"))


def test_worker_that_cannot_start_is_failed_without_raising(tmp_path):
    root = tmp_path / "results" / ".fabricgym-studio" / "compare"
    jobs = RenderJobs(root, command=("/nonexistent/binary",))
    key = _key("a", "b")
    job = jobs.submit(key, [Path("/a")], cacheable=True)
    assert job.state == "failed" and "could not start" in job.failure
    assert not list((root / cc.STAGING_DIRNAME).iterdir())
    assert jobs.result_dir(key.digest()) is None
    jobs.shutdown()


@pytest.mark.parametrize(
    ("mode", "timeout", "state", "at_least"),
    [
        ("sleep 0.3", 10.0, "done", 0.3),
        ("crash", 10.0, "failed", 0.0),
        ("sleep 5", 0.3, "failed", 0.3),
    ],
    ids=["rendered", "failed", "timed-out"],
)
def test_a_job_records_when_it_ended(jobs_factory, mode, timeout, state, at_least):
    """``ended`` is unset while the worker runs and set once it ends, however it ends, so
    a failed render's panel can say how long it took."""
    make, _ = jobs_factory
    jobs = make(mode=mode, timeout=timeout)
    key = _key("a", "b")
    before = time.time()
    submitted = jobs.submit(key, [Path("/a")], cacheable=True)
    # The live Job may end at any moment (the crash worker ends at once), so read it under
    # the lock: its state and ended belong together. Only a sleeping worker is surely
    # still running when it is read.
    running = jobs.snapshot(submitted)
    assert running.state != "running" or running.ended is None
    if mode.startswith("sleep"):
        assert running.state == "running"
    job = _wait(jobs, key.digest())
    after = time.time()
    assert job.state == state
    assert job.started is not None and job.ended is not None
    assert before <= job.started <= job.ended <= after
    assert job.ended - job.started >= at_least


def test_a_worker_that_cannot_start_ends_with_no_start(tmp_path):
    root = tmp_path / "results" / ".fabricgym-studio" / "compare"
    jobs = RenderJobs(root, command=("/nonexistent/binary",))
    job = jobs.submit(_key("a", "b"), [Path("/a")], cacheable=True)
    assert job.state == "failed" and job.started is None and job.ended is not None
    jobs.shutdown()


@pytest.mark.parametrize("shown", [True, False])
def test_the_job_spec_carries_the_keys_show_findings(tmp_path, monkeypatch, shown):
    import dataclasses
    import json

    from fabricgym_studio import render_jobs

    seen = {}

    def capture(cmd, **kwargs):
        seen.update(json.loads(Path(cmd[-1]).read_text()))
        raise OSError("not started")

    monkeypatch.setattr(render_jobs.subprocess, "Popen", capture)
    jobs = RenderJobs(tmp_path / "compare")
    try:
        key = dataclasses.replace(_key("a"), show_findings=shown)
        jobs.submit(key, [Path("/x/a")], cacheable=True)
    finally:
        jobs.shutdown()
    assert seen["show_findings"] is shown


# -- render progress (spec §5.2) ------------------------------------------------

PROGRESS_STANDIN = """
import json, sys, time, pathlib
job = json.loads(pathlib.Path(sys.argv[1]).read_text())
out = pathlib.Path(job["out_dir"])
results = out.parents[3]
content = results / "progress-content"
if content.exists():
    (out / "progress.json").write_text(content.read_text())
(results / f"ready-{out.name}").write_text("")
deadline = time.monotonic() + 60
while not (results / "release").exists():
    if time.monotonic() > deadline:
        sys.exit(3)
    time.sleep(0.01)
(out / "r.html").write_text("<html>ok</html>")
(out / "index.json").write_text(json.dumps([{"id": "r", "title": "R", "status": "rendered",
    "html": "r.html", "verdict": "pass", "reasons": [], "error": None}]))
"""


@pytest.fixture
def progress_jobs(tmp_path):
    """RenderJobs over a stand-in that writes ``<results>/progress-content`` (if any) as its
    progress file, says it is ready, then holds until the test creates ``<results>/release``."""
    script = tmp_path / "progress_standin.py"
    script.write_text(PROGRESS_STANDIN)
    results = tmp_path / "results"
    root = results / ".fabricgym-studio" / "compare"
    results.mkdir()
    made = []

    def make(content=None, **kw):
        if content is not None:
            (results / "progress-content").write_text(content)
        jobs = RenderJobs(root, command=(sys.executable, str(script)), **kw)
        made.append(jobs)
        return jobs

    yield make, results
    (results / "release").write_text("")
    for jobs in made:
        jobs.shutdown()


def _wait_ready(results, job, timeout=30.0):
    marker = results / f"ready-{job.result_dir.name}"
    end = time.monotonic() + timeout
    while not marker.exists():
        assert job.state == "running", f"stand-in ended before it was ready: {job}"
        assert time.monotonic() < end, "stand-in never wrote its ready marker"
        time.sleep(0.01)


def test_a_running_jobs_snapshot_reports_the_steps_the_worker_wrote(progress_jobs):
    from fabricgym_studio.tasks import Steps

    make, results = progress_jobs
    jobs = make('{"done": 2, "total": 8, "title": "Link Utilisation"}')
    key = _key("a", "b")
    job = jobs.submit(key, [Path("/a")], cacheable=True)
    _wait_ready(results, job)
    snap = jobs.snapshot(job)
    assert snap.state == "running"
    assert snap.progress == Steps(done=2, total=8, label="Link Utilisation", unit="Report")
    assert snap.queue_ahead is None
    (results / "release").write_text("")
    done = _wait(jobs, key.digest())
    assert done.state == "done" and jobs.snapshot(done).progress is None


def test_a_running_job_with_no_progress_file_reports_none(progress_jobs):
    make, results = progress_jobs
    jobs = make()  # the stand-in writes no progress file
    job = jobs.submit(_key("a", "b"), [Path("/a")], cacheable=True)
    _wait_ready(results, job)
    snap = jobs.snapshot(job)
    assert snap.state == "running" and snap.progress is None


@pytest.mark.parametrize(
    "content",
    [
        '{"done": 1, "total": 8, "ti',  # partial: a torn write
        "not json",
        "",
        "[1, 8]",
        "null",
        '{"done": "1", "total": 8, "title": "R"}',
        '{"done": 1, "total": "8", "title": "R"}',
        '{"done": 1.0, "total": 8, "title": "R"}',
        '{"done": true, "total": 8, "title": "R"}',
        '{"done": 9, "total": 8, "title": "R"}',
        '{"done": -1, "total": 8, "title": "R"}',
        '{"done": 0, "total": 0, "title": "R"}',
        '{"done": 1, "total": 8, "title": 3}',
        '{"done": 1, "total": 8}',
        b"\xff\xfe\x00garbage".decode("latin-1"),
    ],
)
def test_a_malformed_progress_file_reports_none(progress_jobs, content):
    make, results = progress_jobs
    jobs = make()
    job = jobs.submit(_key("a", "b"), [Path("/a")], cacheable=True)
    _wait_ready(results, job)
    (job.result_dir / "progress.json").write_text(content, encoding="latin-1")
    snap = jobs.snapshot(job)
    assert snap.state == "running" and snap.progress is None


def test_a_waiting_job_reports_its_place_in_the_queue(progress_jobs):
    make, results = progress_jobs
    jobs = make(workers=1)
    k1, k2, k3 = _key("a"), _key("b"), _key("c")
    first = jobs.submit(k1, [Path("/a")], cacheable=True)
    second = jobs.submit(k2, [Path("/b")], cacheable=True)
    third = jobs.submit(k3, [Path("/c")], cacheable=True)
    assert [j.state for j in (first, second, third)] == ["running", "waiting", "waiting"]
    assert jobs.snapshot(first).queue_ahead is None
    assert jobs.snapshot(second).queue_ahead == 1
    assert jobs.snapshot(third).queue_ahead == 2
    assert jobs.snapshot(second).progress is None
    (results / "release").write_text("")
    for k in (k1, k2, k3):
        assert jobs.snapshot(_wait(jobs, k.digest())).queue_ahead is None


def test_running_jobs_on_every_worker_all_count_ahead(progress_jobs):
    make, results = progress_jobs
    jobs = make(workers=2)
    running = [jobs.submit(_key(r), [Path("/x")], cacheable=True) for r in ("a", "b")]
    waiting = jobs.submit(_key("c"), [Path("/c")], cacheable=True)
    assert [j.state for j in running] == ["running", "running"]
    assert jobs.snapshot(waiting).queue_ahead == 2
