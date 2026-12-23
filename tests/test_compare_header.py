"""The compare page's header: what the runs are, not just their ids."""

import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from fabricgym.methodologies import (
    EXPERIMENT_TAG,
    METHODOLOGY_TAG,
    Methodology,
    MethodologyRegistry,
    Next,
    group_experiments,
)
from fabricgym.reporting import Slot
from pydantic import BaseModel

from fabricgym_studio.compare_header import compare_header

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("utc")]


def _zone(monkeypatch, name: str) -> None:
    monkeypatch.setenv("TZ", name)
    time.tzset()


@dataclass
class _Entry:
    run_id: str
    manifest: dict
    state: str = "finished"


def _entry(run_id: str, start: str, **tags: str) -> _Entry:
    return _Entry(run_id, {"run_id": run_id, "tags": tags, "timing": {"start_time": start}})


def _slot(manifest):
    tags = manifest["tags"]
    if tags.get("kind") == "base":
        return Slot("base", "Baseline", "combine", (0,))
    if tags.get("kind") == "step":
        return Slot(f"step-{tags['step']}", f"Step {tags['step']} W", "pick", (1,))
    return None


class _Params(BaseModel):
    pass


SWEEP: Methodology = Methodology(
    id="demo.sweep",
    title="Demo sweep",
    params=_Params,
    key=lambda p, t: "k",
    run_key=lambda m: m["tags"].get("rig"),
    slot=_slot,
    label=lambda m: f"rig {m['tags']['rig']}",
    plan=lambda p, f, d: Next((), complete=True),
    report="demo.report",
)


_M = {METHODOLOGY_TAG: "demo.sweep", EXPERIMENT_TAG: "e1"}


def group_runs(methodologies, entries):
    """The experiments among ``entries``; there are no records under this root."""
    registry = MethodologyRegistry()
    for m in methodologies:
        registry.register(m)
    return group_experiments(registry, entries, Path("no-such-results-root"))


def _sweep() -> list[_Entry]:
    return [
        _entry("20261001-010000", "2026-10-01T01:00:00+00:00", rig="a", kind="base", **_M),
        _entry("20261001-020000", "2026-10-01T02:00:00+00:00", rig="a", kind="base", **_M),
        _entry(
            "20261002-030000", "2026-10-02T03:00:00+00:00", rig="a", kind="step", step="300", **_M
        ),
    ]


def test_runs_of_one_group_are_named_by_their_slots():
    entries = _sweep()
    header = compare_header(entries, group_runs([SWEEP], entries))
    assert header.count == 3
    assert header.experiment is not None and header.experiment.methodology.id == "demo.sweep"
    assert [c.label for c in header.chips] == ["Baseline", "Baseline", "Step 300 W"]


def test_each_chip_keeps_its_run_id_and_start_time():
    entries = _sweep()
    header = compare_header(entries, group_runs([SWEEP], entries))
    assert [c.run_id for c in header.chips] == [e.run_id for e in entries]
    assert [c.when for c in header.chips] == ["10-01 01:00", "10-01 02:00", "10-02 03:00"]


def test_the_span_covers_the_first_to_the_last_start():
    entries = _sweep()
    assert compare_header(entries, []).span == "2026-10-01 – 2026-10-02"
    same_day = entries[:2]
    assert compare_header(same_day, []).span == "2026-10-01 01:00 – 02:00"


def test_runs_outside_one_group_name_no_experiment():
    entries = [*_sweep(), _entry("other", "2026-10-03T00:00:00+00:00", rig="b", kind="base", **_M)]
    header = compare_header(entries, group_runs([SWEEP], entries))
    assert header.experiment is None


def test_without_a_group_runs_are_named_by_the_tags_that_differ():
    entries = [
        _entry("r1", "2026-10-01T01:00:00+00:00", workload="nccl", **{"sweep.size": "1M"}),
        _entry("r2", "2026-10-01T02:00:00+00:00", workload="nccl", **{"sweep.size": "4M"}),
    ]
    header = compare_header(entries, [])
    assert header.experiment is None
    assert [c.label for c in header.chips] == ["size=1M", "size=4M"]


def test_a_differing_descriptive_name_is_the_label_on_its_own():
    """The runs table already shows it as the run's name; the other tags
    that differ are usually what it was composed from."""
    entries = [
        _entry("r1", "2026-10-01T01:00:00+00:00", descriptive_name="clos_nccl_1mb", size="1M"),
        _entry("r2", "2026-10-01T02:00:00+00:00", descriptive_name="clos_nccl_4mb", size="4M"),
    ]
    assert [c.label for c in compare_header(entries, []).chips] == [
        "clos_nccl_1mb",
        "clos_nccl_4mb",
    ]


def test_runs_whose_tags_all_agree_fall_back_to_the_workload():
    entries = [
        _entry("r1", "2026-10-01T01:00:00+00:00", workload="nccl"),
        _entry("r2", "2026-10-01T02:00:00+00:00", workload="nccl"),
    ]
    assert [c.label for c in compare_header(entries, []).chips] == ["nccl", "nccl"]


def test_a_run_with_no_manifest_still_gets_a_chip():
    entries = [_Entry("broken", None), _entry("r2", "2026-10-01T02:00:00+00:00")]  # type: ignore[arg-type]
    header = compare_header(entries, [])
    assert [c.run_id for c in header.chips] == ["broken", "r2"]
    assert header.chips[0].when == ""


def test_times_read_in_the_hosts_zone_like_the_run_ids(monkeypatch):
    """Run ids are stamped in the host's local time while manifests record UTC;
    a chip reading 02:35 beside a run id of 19-35 the evening before misleads."""
    _zone(monkeypatch, "America/Los_Angeles")
    entries = [
        _entry("2026-10-12T19-35-07", "2026-10-13T02:35:07+00:00"),
        _entry("2026-10-12T19-40-57", "2026-10-13T02:40:57+00:00"),
    ]
    header = compare_header(entries, [])
    assert [c.when for c in header.chips] == ["10-12 19:35", "10-12 19:40"]
    assert header.span == "2026-10-12 19:35 – 19:40"


def test_a_time_without_a_zone_is_shown_as_recorded(monkeypatch):
    _zone(monkeypatch, "America/Los_Angeles")
    header = compare_header([_entry("r1", "2026-10-01T01:00:00")], [])
    assert header.chips[0].when == "10-01 01:00"
