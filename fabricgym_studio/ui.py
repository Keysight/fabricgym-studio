"""What the component macros (templates/_ui.html) draw for a raw state: the one place a
state's badge words, tone and motion are spelled (docs/designs/design-language.md#status).

Templates get ``badge_for``, ``tone_icon`` and ``ui_id`` as globals, and ``kind_title`` and
``home_short`` as filters, with ``tasks.format_duration`` as ``duration`` (``app.py``).
"""

from __future__ import annotations

import itertools
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from fabricgym_studio.lab.description import kind_words

Tone = Literal["success", "warning", "danger", "info", "neutral"]


@dataclass(frozen=True)
class Badge:
    """A status badge: its tone, its words, and whether its dot pulses or spins."""

    tone: Tone
    label: str
    motion: Literal["pulse", "spin"] | None = None


BADGES: dict[tuple[str, str], Badge | None] = {
    ("lab", "ok"): Badge("success", "Up to date"),  # no pipeline out of date (Labs list)
    ("lab", "missing"): Badge("danger", "Directory missing"),  # lab.problem_kind, the rest too
    ("lab", "incomplete"): Badge("warning", "Subdirectory missing"),
    ("lab", "duplicate"): Badge("warning", "Listed twice"),
    ("run", "live"): Badge("success", "Live", "pulse"),
    ("run", "finished"): Badge("neutral", "Finished"),
    ("run", "incomplete"): Badge("warning", "Incomplete"),
    ("pipeline", "current"): None,  # quiet is the default
    ("pipeline", "stale"): Badge("warning", "Out of date"),
    ("pipeline", "error"): Badge("danger", "Check failed"),
    ("pipeline", "spec-missing"): Badge("warning", "Spec missing"),  # known without the check
    ("pipeline", "unchecked"): Badge("neutral", "Not checked"),  # the lab's check failed
    ("pipeline", "pending"): Badge("neutral", "Checking", "spin"),
    ("task", "queued"): Badge("neutral", "Queued"),
    ("task", "waiting"): Badge("neutral", "Queued"),
    ("task", "running"): Badge("info", "Running", "spin"),
    ("task", "finished"): Badge("success", "Finished"),
    ("task", "failed"): Badge("danger", "Failed"),
    ("task", "unfinished"): Badge("warning", "Did not finish"),
    ("step", "done"): Badge("success", "Done"),  # a Lab Setup Guide step (core's lab status)
    ("step", "next"): Badge("info", "Next"),
    ("step", "blocked"): Badge("neutral", "Blocked"),
    ("step", "not-needed"): Badge("neutral", "Not needed"),
    ("need", "present"): None,  # a needed file or setting: quiet when it is there
    ("need", "missing"): Badge("warning", "Missing"),
    ("need", "broken"): Badge("danger", "Broken"),
    ("verdict", "pass"): Badge("success", "Pass"),
    ("verdict", "fail"): Badge("danger", "Fail"),
}
"""(kind, raw state) -> its badge; ``None`` draws no badge. Kinds: ``run``, ``pipeline``,
``lab`` (the Labs list's out-of-date count and a lab's problem), ``task`` (commands and renders),
``step`` and ``need`` (the Lab Setup Guide's steps and needed files) and ``verdict``."""

TONE_ICONS: dict[str, str] = {
    "success": "circle-check",
    "warning": "circle-alert",
    "danger": "circle-x",
    "info": "info",
}
"""Tone -> its Lucide icon, for banners and inline status. Neutral has none."""


def badge_for(kind: str, state: str | None) -> Badge | None:
    """The badge for ``state`` of a ``kind``. A pair the mapping does not know is drawn
    neutral with its text unchanged, so a new state is never hidden; no state, no badge."""
    if not state:
        return None
    key = (kind, state)
    if key in BADGES:
        return BADGES[key]
    return Badge("neutral", state)


def tone_icon(tone: str) -> str | None:
    return TONE_ICONS.get(tone)


_ids = itertools.count(1)


def ui_id(prefix: str = "ui") -> str:
    """A fresh element id. Process-wide, so unique on any page."""
    return f"{prefix}-{next(_ids)}"


def kind_title(kind: str, title: bool = False) -> str:
    """A file kind as words, cased for where it sits (R-F2-10). As a value (a Kind cell, a
    file's tag) in sentence case (design-language.md#status): fabric-spec is "Fabric
    spec". With ``title``, as a label (Create's rows, ui-refinement.md#lab-page) in Title
    Case: "Fabric Spec". The one spelling for every place a kind is shown."""
    words = kind_words(kind)
    if title:
        return " ".join(w[:1].upper() + w[1:] for w in words)
    joined = " ".join(words)
    return joined[:1].upper() + joined[1:]


def home_short(path: str | os.PathLike[str]) -> str:
    """``path`` for display, the server's own home directory written as ~ (ui-refinement.md
    #labs-list draws "~/labs/lab1"); a path outside it, or no home to tell, is unchanged."""
    p = Path(path)
    try:
        home = Path.home()
    except RuntimeError:
        return str(p)
    for h in dict.fromkeys((home, home.resolve())):
        # a home at the filesystem root would put every path under ~
        if h == Path(h.anchor):
            continue
        if p.is_relative_to(h):
            rest = p.relative_to(h).as_posix()
            return "~" if rest == "." else f"~/{rest}"
    return str(p)
