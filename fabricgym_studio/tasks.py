"""A task's view model, for the task panel (docs/designs/design-language.md#task-panel,
ui-refinement.md#tasks): one ``TaskView`` per task, whatever runs it, drawn by
``ui.task_panel`` (templates/_ui.html) and sent to its controller (static/task.js) as the
progress document ``task_json``.

Every word and number the panel shows is worked out here, once: the step line, the bar,
the elapsed time and when it ended. The macro reads them through the ``task_display``
global; the progress document carries the same values, so the controller only puts them
in place. It ticks the elapsed time itself, with the same wording (``formatDuration``).
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

TaskState = Literal["queued", "running", "finished", "failed", "unfinished"]
ENDED: frozenset[str] = frozenset({"finished", "failed", "unfinished"})
BarMode = Literal["queued", "indeterminate", "determinate", "stopped"]

NAMESPACE_CHANGED_REASON = "plugin namespace changed"
"""The reason a ``fabricgym`` command's panel shows when it exited with the code the
installation description publishes for a plugin namespace change, instead of "exit N"."""
NAMESPACE_CHANGED_NOTE = (
    "Studio does not accept the change. If you expect it, run "
    "fabricgym plugins accept <package> in a terminal (the package is named in the "
    "output above), then run this again. If the output above names a file "
    "instead, fix that file."
)

TRIMMED_LINE = "Earlier output was trimmed."
"""The line an output well starts with once its earliest output has been dropped: the
server's (a poll whose position was dropped, a reload past the run buffer) and task.js's
(a live well kept to ``output_cap``), which reads it from the panel (``task_trimmed_line``)."""


@dataclass(frozen=True)
class Steps:
    """Real steps a task reports: ``done`` of ``total`` finished, ``label`` the one under
    way. ``unit`` names a step in the step line ("Report 3 of 8"), so a bar that counts
    reports says so."""

    done: int
    total: int
    label: str | None
    unit: str = "Step"


@dataclass(frozen=True)
class TaskView:
    """One task as the panel draws it. Times are server epoch seconds; ``now`` is the
    server's clock when the view was made, so the page can correct for its own.

    ``detail`` is output text (already capped) and ``position`` the absolute position just
    after it in the task's output, so a poll asks for what follows. ``None`` detail: the
    task has no output well. ``trimmed``: earlier output was dropped before ``detail``.
    ``queue_noun`` names what waits in the queue ("2 renders ahead"). ``output_cap``: the
    most the live well keeps, in UTF-16 code units, bounded by the server's byte buffer (a
    lab command's run buffer, which holds no more characters than bytes), task.js dropping
    its earliest output past it, so a tab left open shows no more than a reload; ``None``, a
    well that does not grow. ``started``: the task is known to have run though its start
    time is not (a lab command read back from its log after a restart), so its ended bar
    is drawn as a live ended one's."""

    id: str
    title: str
    icon: str
    state: TaskState
    started_at: float | None
    duration: float | None
    steps: Steps | None
    activity: str | None
    queue_ahead: int | None
    reason: str | None
    progress_url: str | None
    final_url: str | None
    detail: str | None
    position: int | None
    now: float
    trimmed: bool = False
    queue_noun: str = "task"
    output_cap: int | None = None
    started: bool = False

    @property
    def done(self) -> bool:
        return self.state in ENDED


@dataclass(frozen=True)
class Bar:
    """The bar: ``mode`` (``queued``: an empty track; ``indeterminate``: a travelling
    segment; ``determinate``: a fraction; ``stopped``: an ended task with no steps, the
    track in its tone), the ``fraction`` filled, and the progressbar's value and maximum
    (none when there is no true fraction)."""

    mode: BarMode
    fraction: float
    value: int | None
    max: int | None


@dataclass(frozen=True)
class TaskDisplay:
    step_line: str
    bar: Bar
    elapsed: str
    when: str


def format_duration(seconds: float) -> str:
    """A duration as people say it (design-language.md#words): "42 s", "3 min 05 s",
    "1 h 12 min". Whole seconds, rounded down, so a ticking clock never runs ahead.
    static/task.js's ``formatDuration`` is the same rule."""
    s = max(0, math.floor(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s // 3600} h {s % 3600 // 60:02d} min"


def format_query_time(seconds: float) -> str:
    """How long a query took, for the SQL result's footer (RD5): whole milliseconds under
    1 s ("420 ms", never "1000 ms"), then ``format_duration``'s words ("2 s", "3 min 05 s")."""
    if seconds < 1:
        return f"{min(round(seconds * 1000), 999)} ms"
    return format_duration(seconds)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def step_line(view: TaskView) -> str:
    """What is happening now, in words; never empty while the task waits or runs. With real
    steps, the one under way and its name; else the task's last line; queued, its place."""
    if view.state == "queued":
        if view.queue_ahead:
            return f"Queued · {_plural(view.queue_ahead, view.queue_noun)} ahead"
        return "Queued"
    if view.steps is not None and view.steps.total > 0:
        s = view.steps
        current = min(s.done + 1, s.total)
        line = f"{s.unit} {current} of {s.total}"
        return f"{line} · {s.label}" if s.label else line
    if view.activity:
        return view.activity
    return "" if view.done else "Starting"


def bar_for(view: TaskView) -> Bar:
    """A bar that never goes backward and is full only once the task has finished: a
    running task's fraction is the steps finished, so it is short of full until the last
    one ends and the state with it."""
    steps = view.steps if view.steps is not None and view.steps.total > 0 else None
    if view.state == "queued":
        return Bar("queued", 0, None, None)
    if view.state == "finished":
        total = steps.total if steps else 1
        return Bar("determinate", 1, total, total)
    if steps is None:
        if view.done:
            # A task that ended before it started (lost while queued) did no work.
            ran = view.started_at is not None or view.started
            return Bar("stopped", 1 if ran else 0, None, None)
        return Bar("indeterminate", 0, None, None)
    done = max(0, min(steps.done, steps.total))
    if view.state == "running" and done >= steps.total:
        done = steps.total - 1  # the last step has finished but the task has not
    return Bar("determinate", done / steps.total, done, steps.total)


def elapsed_seconds(view: TaskView) -> float | None:
    if view.done:
        return view.duration
    if view.started_at is None:
        return None
    return view.now - view.started_at


def _when(view: TaskView) -> str:
    """When an ended task ended, in the studio's zone, which says itself ("at 09:31 CET")."""
    if not view.done or view.started_at is None or view.duration is None:
        return ""
    ended = datetime.fromtimestamp(view.started_at + view.duration).astimezone()
    return ended.strftime("at %H:%M %Z")


def task_display(view: TaskView) -> TaskDisplay:
    seconds = elapsed_seconds(view)
    return TaskDisplay(
        step_line=step_line(view),
        bar=bar_for(view),
        elapsed="" if seconds is None else format_duration(seconds),
        when=_when(view),
    )


_BADGE = '{% import "_ui.html" as ui %}{{ ui.status_badge("task", state, reason=reason) }}'


def task_json(view: TaskView, request: Any) -> dict:
    """The progress document a poll returns (``request.app`` is the studio): the view's
    fields, the badge drawn by ``ui.status_badge`` so the state's words, tone and spinner
    stay in one place, and ``display``, the step line, bar and ending as the panel shows
    them. ``output`` is what follows the position the poll sent, or none for a task with
    no output; ``done`` says to stop polling.

    A progress route answers with an error status, which task.js reads as follows: 404,
    the studio no longer has the task, which ends in place as lost; 409, the task was
    replaced by a newer one (a lab's next command, the document's ``run`` naming the
    current one), and the panel is redrawn from its final URL. 410 is not sent; task.js
    treats it as 404. Any other failure is a missed poll, tried again later. A render's
    document names no run: a render is its digest (what is rendered), so nothing replaces
    one and its route never answers 409."""
    env = request.app.state.templates.env
    badge_html = env.from_string(_BADGE).render(state=view.state, reason=view.reason)
    display = task_display(view)
    output = None
    if view.detail is not None:
        output = {"text": view.detail, "next": view.position, "trimmed": view.trimmed}
    return {
        "state": view.state,
        "steps": dataclasses.asdict(view.steps) if view.steps is not None else None,
        "activity": view.activity,
        "queue_ahead": view.queue_ahead,
        "reason": view.reason,
        "started_at": view.started_at,
        "duration": view.duration,
        "now": view.now,
        "badge_html": badge_html.strip(),
        "output": output,
        "done": view.done,
        "display": {
            "step_line": display.step_line,
            "bar": dataclasses.asdict(display.bar),
            "when": display.when,
        },
    }
