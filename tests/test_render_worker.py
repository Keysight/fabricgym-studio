import json
import signal
import subprocess
import sys
import time
from pathlib import Path

from fabricgym.runs import runs_dir
from fabricgym.testing import finished_run

from fabricgym_studio import compare_cache as cc
from fabricgym_studio import render_worker
from tests.conftest import STAND_IN_ID, patch_manifest

# A sweep's metrics block: the shape the stand-in report needs to render rather than refuse.
SWEEP_METRICS = {
    "type": "sweep",
    "sweep_results": [
        {
            "message_size_mb": size,
            "repetitions": 3,
            "jct_mean": jct[1],
            "jct_samples": jct,
            "effective_bandwidth_gbps": bandwidth,
            "bandwidth_utilization_pct": bandwidth,
        }
        for size, jct, bandwidth in (
            (256, [1.05, 1.09, 1.15], 45.5),
            (1024, [3.40, 3.50, 3.60], 72.0),
        )
    ],
    "fct_samples": [12.0, 12.5, 13.1],
}


def sweep_run(results_root: Path, run_id: str) -> Path:
    """A finished run whose manifest carries a sweep, so the stand-in report renders it."""
    run_dir = finished_run(runs_dir(results_root), run_id)
    patch_manifest(results_root, run_id, metrics=SWEEP_METRICS)
    return run_dir


def test_render_all_renders_or_refuses_every_report(tmp_path, stand_in_report):
    run = sweep_run(tmp_path / "runs", "a")
    out = tmp_path / "out"
    out.mkdir()
    outcomes = render_worker.render_all([run], out)
    by_id = {o.id: o for o in outcomes}
    assert STAND_IN_ID in by_id
    sweep = by_id[STAND_IN_ID]
    assert sweep.status == "rendered" and sweep.verdict in (
        "pass",
        "fail",
        "unevaluable",
        "no_criteria",
    )
    assert (out / sweep.html).is_file()
    assert cc.read_index(out) == outcomes


def test_a_two_run_set_renders_or_refuses_every_report_and_none_errors(tmp_path, stand_in_report):
    base = tmp_path / "runs"
    first = sweep_run(base, "a")
    second = sweep_run(base, "b")
    out = tmp_path / "out"
    out.mkdir()
    outcomes = render_worker.render_all([first, second], out)
    assert outcomes and {o.status for o in outcomes} <= {"rendered", "refused"}
    assert not render_worker.has_errors(outcomes)
    for o in outcomes:
        if o.status == "rendered":
            assert (out / o.html).is_file()
        else:
            assert o.reasons
    assert cc.read_index(out) == outcomes


def test_the_job_spec_carries_show_findings_to_generate(tmp_path, monkeypatch):
    seen = []
    real = render_worker.generate

    def spy(*args, **kwargs):
        seen.append(kwargs["show_findings"])
        return real(*args, **kwargs)

    monkeypatch.setattr(render_worker, "generate", spy)
    run = sweep_run(tmp_path / "runs", "a")
    spec = tmp_path / "job.json"
    out = tmp_path / "out"
    out.mkdir()
    spec.write_text(
        json.dumps({"run_dirs": [str(run)], "out_dir": str(out), "show_findings": False})
    )
    assert render_worker.main([str(spec)]) == 0
    assert seen and not any(seen)


def test_a_refusal_records_its_reasons(tmp_path, stand_in_report):
    run = finished_run(runs_dir(tmp_path), "nometrics")  # no sweep: the stand-in is refused
    out = tmp_path / "out"
    out.mkdir()
    sweep = {o.id: o for o in render_worker.render_all([run], out)}[STAND_IN_ID]
    assert sweep.status == "refused"
    assert any("message_size_mb" in r for r in sweep.reasons), sweep.reasons


def test_a_report_that_raises_is_an_error_and_others_still_render(
    tmp_path, monkeypatch, stand_in_report
):
    run = sweep_run(tmp_path / "runs", "a")
    real = render_worker.generate

    def flaky(report, runs, **kw):
        if report.id == "fabricgym.workload_diagnostics":
            raise RuntimeError("boom")
        return real(report, runs, **kw)

    monkeypatch.setattr(render_worker, "generate", flaky)
    out = tmp_path / "out"
    out.mkdir()
    by_id = {o.id: o for o in render_worker.render_all([run], out)}
    assert by_id["fabricgym.workload_diagnostics"].status == "error"
    assert "boom" in by_id["fabricgym.workload_diagnostics"].error
    assert by_id[STAND_IN_ID].status == "rendered"
    assert render_worker.has_errors(list(by_id.values()))


def _job(tmp_path, run_dirs):
    out = tmp_path / "out"
    out.mkdir()
    job = tmp_path / "job.json"
    job.write_text(json.dumps({"run_dirs": [str(d) for d in run_dirs], "out_dir": str(out)}))
    return job, out


def test_worker_module_runs_as_a_subprocess(tmp_path):
    job, out = _job(tmp_path, [sweep_run(tmp_path / "runs", "a")])
    done = subprocess.run(
        [sys.executable, "-m", "fabricgym_studio.render_worker", str(job)],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr
    assert cc.read_index(out) is not None


STALLING_WORKER = """
import sys, time
from pathlib import Path
from fabricgym_studio import render_worker

def stall(report, runs, **kw):
    Path(sys.argv[2]).write_text("rendering")
    time.sleep(120)

render_worker.generate = stall
sys.exit(render_worker.main([sys.argv[1]]))
"""


def test_a_killed_worker_leaves_no_index(tmp_path):
    job, out = _job(tmp_path, [sweep_run(tmp_path / "runs", "a")])
    started = tmp_path / "started"
    # The worker stalls inside its first report, so the kill lands mid-render
    # however fast the machine renders.
    proc = subprocess.Popen([sys.executable, "-c", STALLING_WORKER, str(job), str(started)])
    try:
        deadline = time.monotonic() + 120
        while not started.exists():
            assert proc.poll() is None, "worker exited before it started rendering"
            assert time.monotonic() < deadline, "worker never started rendering"
            time.sleep(0.05)
        proc.send_signal(signal.SIGKILL)
        assert proc.wait(timeout=30) == -signal.SIGKILL
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert cc.read_index(out) is None


def test_render_all_writes_progress_before_each_report(tmp_path, monkeypatch):
    from fabricgym.reporting import load_report, report_ids

    run = sweep_run(tmp_path / "runs", "a")
    out = tmp_path / "out"
    out.mkdir()
    real = render_worker.generate
    seen = []

    def spy(report, runs, **kw):
        seen.append((report.title, json.loads((out / "progress.json").read_text())))
        assert not (out / "progress.json.tmp").exists()
        return real(report, runs, **kw)

    monkeypatch.setattr(render_worker, "generate", spy)
    render_worker.render_all([run], out)
    ids = report_ids()
    n = len(ids)
    assert n >= 2
    assert [p for _, p in seen] == [
        {"done": i, "total": n, "title": load_report(r).title} for i, r in enumerate(ids)
    ]
    assert all(title == p["title"] for title, p in seen)
    # The record is the worker's while it runs; the finished directory has none.
    assert not (out / "progress.json").exists()
    assert not (out / "progress.json.tmp").exists()


def test_a_progress_record_that_cannot_be_written_does_not_fail_the_render(tmp_path):
    run = sweep_run(tmp_path / "runs", "a")
    out = tmp_path / "out"
    out.mkdir()
    (out / "progress.json.tmp").mkdir()  # every write of the record raises IsADirectoryError
    outcomes = render_worker.render_all([run], out)
    assert outcomes and not render_worker.has_errors(outcomes)
    assert cc.read_index(out) is not None and not (out / "progress.json").exists()


def test_two_applicable_reports_both_render(tmp_path, monkeypatch):
    from types import SimpleNamespace

    reports = {i: SimpleNamespace(id=i, title=f"{i} title") for i in ("x.a", "x.b")}

    def fake_generate(report, runs, *, output_dir, filename_stem, show_findings):
        html = Path(output_dir) / f"{filename_stem}.html"
        html.write_text("<html></html>")
        return SimpleNamespace(html_path=html, verdict="pass")

    monkeypatch.setattr(render_worker, "report_ids", lambda: list(reports))
    monkeypatch.setattr(render_worker, "load_report", lambda report_id: reports[report_id])
    monkeypatch.setattr(render_worker, "generate", fake_generate)
    out = tmp_path / "out"
    out.mkdir()
    outcomes = render_worker.render_all([sweep_run(tmp_path / "runs", "a")], out)
    assert [(o.id, o.status) for o in outcomes] == [("x.a", "rendered"), ("x.b", "rendered")]
    assert cc.read_index(out) == outcomes
