"""A new lab's type: the cards Add Lab offers, and the core command it runs.

The lab types are the ``shapes`` source of core's ``lab choices``, as the Lab Setup
Guide uses them: each row carries everything its card draws (title, blurb, what it creates, what the
person fills in, the first test). Add Lab runs core's ``lab init --type`` (the description's
``lab_commands.init``) for the chosen row. Every string on a card is core's; the studio holds
no card wording and no platform knowledge.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fabricgym_studio.lab.commands import ArgvError, CommandError, run_text
from fabricgym_studio.lab.guide import GuideFailure, lab_choices, lab_command_argv
from fabricgym_studio.lab.labs import Lab

if TYPE_CHECKING:
    from fabricgym_studio.lab_routes import LabContext

NO_WORKLOAD = "no installed workload tests this shape yet"
SCAFFOLD_TIMEOUT_S = 30.0
WROTE = "\u2713 Wrote"
"""The start of each line core's ``lab init`` prints for a file it wrote."""
CREATES = {("spec",): "a spec", ("spec", "site"): "a spec and a site"}
"""The card's words for a row's ``creates``; any other value marks the row malformed."""
NOT_CREATED = {("spec",): "Its spec was", ("spec", "site"): "Its spec and site were"}
"""The not-run note's words for a row's ``creates``; "Its files were" when it is unknown."""


@dataclass(frozen=True)
class TypeCard:
    value: str
    title: str
    blurb: str
    creates: tuple[str, ...]
    fill_in: tuple[str, ...]
    first_tests: tuple[tuple[str, tuple[str, ...]], ...]
    """Each fitting workload and the plain phrases of what it needs."""
    recommended: bool
    featured: bool
    note: str | None
    """What to tell the person about the type (no installed workload fits it), or None."""

    @property
    def creates_words(self) -> str:
        return CREATES[self.creates]


def _strings(value: Any) -> tuple[str, ...] | None:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return None
    return tuple(value)


def _card(row: Any) -> TypeCard | None:
    if not isinstance(row, dict):
        return None
    creates, fill_in = _strings(row.get("creates")), _strings(row.get("fill_in"))
    tests_raw = row.get("first_tests")
    if creates not in CREATES or fill_in is None or not isinstance(tests_raw, list):
        return None
    tests: list[tuple[str, tuple[str, ...]]] = []
    for t in tests_raw:
        needs = _strings(t.get("needs")) if isinstance(t, dict) else None
        if needs is None or not isinstance(t.get("workload"), str):
            return None
        tests.append((t["workload"], needs))
    value, title, blurb = row.get("value"), row.get("title"), row.get("blurb")
    if not (isinstance(value, str) and isinstance(title, str) and isinstance(blurb, str)):
        return None
    if not (value and title and blurb):
        return None
    return TypeCard(
        value=value,
        title=title,
        blurb=blurb,
        creates=creates,
        fill_in=fill_in,
        first_tests=tuple(tests),
        recommended=row.get("recommended") is True,
        featured=row.get("featured") is True,
        note=None if tests else NO_WORKLOAD,
    )


def type_cards(choices: Mapping[str, Any]) -> list[TypeCard]:
    """The cards of core's ``shapes`` rows, in core's order (rank); a malformed row is skipped."""
    rows = (choices.get("sources") or {}).get("shapes")
    if not isinstance(rows, list):
        return []
    return [c for c in map(_card, rows) if c is not None]


@dataclass(frozen=True)
class ScaffoldOutcome:
    """The lab a new directory became, and what ``lab init`` said: ``notes`` explain what
    did not run (and why), ``failure`` is a failed command's name and output."""

    notes: tuple[str, ...] = ()
    failure: tuple[str, str] | None = None
    ran: int = 0


def _not_created(ctx: LabContext, value: str, prefix: Sequence[str]) -> str:
    """The start of the note for type ``value``'s files not being created, by what its row
    in core's ``lab choices`` creates (read as the Add Lab dialog reads it)."""
    choices = lab_choices(ctx, None, prefix=prefix)
    cards = [] if isinstance(choices, GuideFailure) else type_cards(choices)
    card = next((c for c in cards if c.value == value), None)
    return NOT_CREATED[card.creates] if card is not None else "Its files were"


def init_new_lab(
    ctx: LabContext, lab: Lab, value: str, *, prefix: Sequence[str], may_run: str | None
) -> ScaffoldOutcome:
    """Run core's ``lab init`` for the new ``lab`` as lab type ``value``. ``may_run`` is why
    the user may not run commands (None when they may). Never raises: whatever stops it is a
    note, and the lab stays added."""
    if may_run is not None:
        return ScaffoldOutcome(
            notes=(f"{_not_created(ctx, value, prefix)} not created: {may_run}",)
        )
    try:
        argv = lab_command_argv(ctx.desc, "init", lab, {"type": value})
    except ArgvError as exc:
        reason = exc.args[0] if exc.args else "lab init is not available"
        return ScaffoldOutcome(
            notes=(f"The lab was added, but its files were not created: {reason}",)
        )
    label = " ".join(a for a in argv if not a.startswith("/"))
    try:
        out = run_text(argv, cwd=ctx.workspace, prefix=prefix, timeout_s=SCAFFOLD_TIMEOUT_S)
    except CommandError as exc:
        return ScaffoldOutcome(failure=(label, str(exc.args[0] if exc.args else exc)))
    return ScaffoldOutcome(ran=sum(1 for ln in out.splitlines() if ln.startswith(WROTE)))
