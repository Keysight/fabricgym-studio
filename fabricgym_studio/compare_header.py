"""What the compare page says the chosen runs are, above its tabs.

Run ids are timestamps, and a row of them tells a reader nothing about which
run is which. So the header counts the runs, names the experiment when
every one of them belongs to the same one, and gives each run a chip labelled
by what sets it apart: its slot in that experiment, else the tags whose values
differ across the chosen runs (its descriptive name alone, when that is
one of them), else its workload.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from fabricgym.methodologies import Experiment

_MAX_TAGS = 3
"""Differing tags shown on a chip; more than a few stops being a label."""


class _EntryLike(Protocol):
    run_id: str
    manifest: dict | None


@dataclass(frozen=True)
class RunChip:
    run_id: str
    label: str
    when: str  # "MM-DD HH:MM" from the run's start, "" when it has none


@dataclass(frozen=True)
class CompareHeader:
    count: int
    span: str  # first to last start, "" when no run records one
    experiment: Experiment | None  # the one experiment holding every run, if any
    chips: list[RunChip]


def compare_header(
    entries: Sequence[_EntryLike], experiments: Sequence[Experiment]
) -> CompareHeader:
    """The header for ``entries`` (in request order), given every experiment."""
    ids = [e.run_id for e in entries]
    experiment = _one_experiment(ids, experiments)
    slot_labels = _slot_labels(experiment) if experiment else {}
    tags = {e.run_id: _tags(e.manifest) for e in entries}
    differing = _differing_keys(list(tags.values()))
    starts = {e.run_id: _start(e.manifest) for e in entries}
    chips = [
        RunChip(
            run_id,
            slot_labels.get(run_id) or _tag_label(tags[run_id], differing) or run_id,
            _short(starts[run_id]),
        )
        for run_id in ids
    ]
    return CompareHeader(len(ids), _span([s for s in starts.values() if s]), experiment, chips)


def _one_experiment(ids: Sequence[str], experiments: Sequence[Experiment]) -> Experiment | None:
    wanted = set(ids)
    holding = [e for e in experiments if wanted <= {m.run_id for m in e.members}]
    return holding[0] if len(holding) == 1 else None


def _slot_labels(experiment: Experiment) -> dict[str, str]:
    return {
        member.run_id: filled.slot.label
        for filled in experiment.slots
        for member in (*filled.candidates, *filled.others)
    }


def _tags(manifest: Mapping[str, Any] | None) -> dict[str, str]:
    raw = (manifest or {}).get("tags") or {}
    return {str(k): str(v) for k, v in raw.items()}


def _differing_keys(all_tags: Sequence[Mapping[str, str]]) -> list[str]:
    keys = sorted({k for tags in all_tags for k in tags})
    return [k for k in keys if len({tags.get(k) for tags in all_tags}) > 1]


def _tag_label(tags: Mapping[str, str], differing: Sequence[str]) -> str:
    if "descriptive_name" in differing and tags.get("descriptive_name"):
        return tags["descriptive_name"]
    shown = [f"{k.rsplit('.', 1)[-1]}={tags[k]}" for k in differing if k in tags][:_MAX_TAGS]
    return " · ".join(shown) or tags.get("workload", "")


def _start(manifest: Mapping[str, Any] | None) -> str:
    """The run's start as ISO 8601 in the host's own zone, the clock its run id
    is stamped with (manifests record UTC); a zoneless time is kept as recorded."""
    manifest = manifest or {}
    timing = manifest.get("timing") or {}
    iso = str(timing.get("start_time") or manifest.get("timestamp") or "")
    try:
        when = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    return when.astimezone().isoformat() if when.tzinfo else iso


def _short(iso: str) -> str:
    return f"{iso[5:10]} {iso[11:16]}" if len(iso) >= 16 else ""


def _span(starts: Sequence[str]) -> str:
    if not starts:
        return ""
    first, last = min(starts), max(starts)
    if first[:10] == last[:10]:
        return f"{first[:10]} {first[11:16]} – {last[11:16]}"
    return f"{first[:10]} – {last[:10]}"
