"""Render every registered report over one ordered run set.

Run as ``python -m fabricgym_studio.render_worker <job.json>`` by
``RenderJobs``: a render holds all its runs' frames (7 GB for ten large
runs), so it runs in a process that exits, and one the system kills leaves
the server running. Writes ``index.json`` last; a missing index means the
worker did not finish.

Before each report it writes ``progress.json`` (``PROGRESS_FILE``): the reports
finished, the total, and the title of the one starting, which ``RenderJobs`` reads
for the task panel. It removes the record once the index is written, so a finished
render's directory, cached or not, holds only its results.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from fabricgym.reporting import ReportRefused, StoredRun, generate, load_report, report_ids

from fabricgym_studio.compare_cache import ReportOutcome, write_index

PROGRESS_FILE = "progress.json"


def _stem(report_id: str) -> str:
    return report_id.replace(".", "-")


def write_progress(out_dir: Path, done: int, total: int, title: str) -> None:
    """Replace the progress record atomically, so a reader sees the old one or the new one.

    Best effort: the record only feeds the task panel, and a reader treats a missing or
    stale one as "no steps", so a record that cannot be written never fails the render."""
    tmp = out_dir / f"{PROGRESS_FILE}.tmp"
    try:
        tmp.write_text(json.dumps({"done": done, "total": total, "title": title}))
        os.replace(tmp, out_dir / PROGRESS_FILE)
    except OSError:
        pass


def render_all(
    run_dirs: Sequence[Path], out_dir: Path, *, show_findings: bool = True
) -> list[ReportOutcome]:
    # One Run per directory, shared by every report: loaders cache their
    # frames, and `dedupe_topology_names` is idempotent across reports.
    runs = [StoredRun.from_dir(Path(d)) for d in run_dirs]
    outcomes: list[ReportOutcome] = []
    ids = report_ids()
    for done, report_id in enumerate(ids):
        report = load_report(report_id)
        write_progress(out_dir, done, len(ids), report.title)
        try:
            result = generate(
                report,
                runs,
                output_dir=out_dir,
                filename_stem=_stem(report_id),
                show_findings=show_findings,
            )
        except ReportRefused as refused:
            outcomes.append(
                ReportOutcome(
                    report_id, report.title, "refused", None, None, tuple(refused.refusals), None
                )
            )
        except Exception as exc:  # noqa: BLE001 - one report's failure must not lose the others
            outcomes.append(
                ReportOutcome(
                    report_id, report.title, "error", None, None, (), f"{type(exc).__name__}: {exc}"
                )
            )
        else:
            outcomes.append(
                ReportOutcome(
                    report_id,
                    report.title,
                    "rendered",
                    result.html_path.name,
                    result.verdict,
                    (),
                    None,
                )
            )
    write_index(out_dir, outcomes)
    (out_dir / PROGRESS_FILE).unlink(missing_ok=True)
    return outcomes


def has_errors(outcomes: Sequence[ReportOutcome]) -> bool:
    return any(o.status == "error" for o in outcomes)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python -m fabricgym_studio.render_worker <job.json>", file=sys.stderr)
        return 2
    job = json.loads(Path(args[0]).read_text())
    render_all(
        [Path(d) for d in job["run_dirs"]],
        Path(job["out_dir"]),
        show_findings=job.get("show_findings", True),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
