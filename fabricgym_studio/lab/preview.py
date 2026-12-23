"""Rebuild preview: a bound file on disk against the file Build would write, held in memory
.

The preview runs the description's ``preview`` command (the bound kind's, which prints the
rebuilt file instead of writing it) as a short captured command, outside the command runner
and its one-command-per-lab lock: it writes nothing. Accept carries ``fingerprint`` of both
texts shown; the server takes the preview again and runs Build only if the fingerprint still
matches, so it never saves something other than what was shown.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fabricgym_studio.lab.actions import ActionError, prepare
from fabricgym_studio.lab.commands import CommandError, run_text
from fabricgym_studio.lab.description import Description
from fabricgym_studio.lab.labs import Lab
from fabricgym_studio.lab.pipelines import LabFile, LabView, Pipeline

PREVIEW_CHANGED = "The bound file, spec or site changed since this preview; this is the new one."
NO_CHANGES = "No changes: a rebuild writes this file as it is."
GOING_STALE = "Saving makes these deployed files out of date:"
ADOPTED_WARNING = (
    "This file holds L3 data from fabric adopt that the rebuild drops. "
    "Run fabric adopt --apply afterwards to restore it."
)
ADOPTED_BUTTON = "Drop adopted L3 and save"
ADOPTED_REFUSED = (
    "this bound file is adopted: saving drops its L3 data, so Accept needs the acknowledgement"
)
PRINTED_NOTHING = "the preview printed nothing"

PREVIEWABLE = frozenset({"stale", "adopted"})
"""The out-of-date check's statuses whose bound file is offered a Preview."""
PREVIEW_TIMEOUT_S = 30.0
"""How long the preview command may take: the out-of-date check's ``COUNT_TIMEOUT_S``."""


def fingerprint(disk: str, rebuilt: str) -> str:
    """What Accept posts to name the two texts it showed: the SHA-256 of both, the first's
    length first, so no split of the same characters between them names the same pair."""
    return hashlib.sha256(f"{len(disk)}\0{disk}{rebuilt}".encode()).hexdigest()


@dataclass(frozen=True)
class Preview:
    pipeline: Pipeline
    disk: str
    rebuilt: str
    fingerprint: str
    status: str | None
    """The out-of-date check's status for the bound file; None when the check gave none."""
    reason: str | None
    going_stale: tuple[str, ...]
    """The deployed files linked to the bound file, not destroyed, that saving makes stale."""


def take_preview(
    form: Mapping[str, str],
    lab: Lab,
    desc: Description,
    files: list[LabFile],
    view: LabView,
    *,
    cwd: Path,
    prefix: Sequence[str],
    row: Mapping[str, Any] | None = None,
) -> Preview:
    """The preview of the pipeline ``form`` names (``fabric``, ``site``): its bound file read
    from disk and the description's ``preview`` command's stdout. ``row`` is the bound file's
    out-of-date check row, for the status shown above the diff.

    Raises ``ActionError`` (or ``ArgvError``) when the form names no pipeline with a bound
    file, ``OSError`` when the bound file cannot be read, and ``CommandError`` when the
    command fails, times out or prints nothing.
    """
    prepared = prepare("preview", form, lab, desc, files, view)
    p = prepared.pipeline
    if p is None or p.bound is None:  # prepare refuses these already
        raise ActionError("this lab has no bound file to preview")
    try:
        disk = p.bound.path.read_bytes().decode("utf-8")  # faithfully: no newline translation
    except UnicodeDecodeError as exc:
        raise OSError(f"cannot read {p.bound.rel}: {exc}") from exc
    except OSError as exc:
        raise OSError(f"cannot read {p.bound.rel}: {exc.strerror or exc}") from exc
    rebuilt = run_text(prepared.argv, cwd=cwd, prefix=prefix, timeout_s=PREVIEW_TIMEOUT_S)
    if not rebuilt:
        raise CommandError(PRINTED_NOTHING)
    status = row.get("status") if row is not None else None
    reason = row.get("reason") if row is not None else None
    return Preview(
        pipeline=p,
        disk=disk,
        rebuilt=rebuilt,
        fingerprint=fingerprint(disk, rebuilt),
        status=status if isinstance(status, str) else None,
        reason=reason if isinstance(reason, str) and reason else None,
        going_stale=tuple(d.file.rel for d in p.deployed if not d.destroyed),
    )
