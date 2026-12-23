"""The task panel (docs/designs/design-language.md#task-panel, ui-refinement.md#tasks):
``ui.task_panel`` drawn from a ``TaskView``, the progress document ``task_json`` sends
its controller (static/task.js), and the gallery's fake task that proves the two."""

from __future__ import annotations

import html
import json
import re
from types import SimpleNamespace

import pytest
from markupsafe import Markup

from fabricgym_studio.tasks import TRIMMED_LINE, Steps, TaskView, format_duration, task_json
from tests.a11y import Node, ancestors, parse

NOW = 1_762_780_000.0


def view(**overrides) -> TaskView:
    base: dict = {
        "id": "t1",
        "title": "Deploy leaf-spine @ lab1",
        "icon": "triangle-alert",
        "state": "running",
        "started_at": NOW - 42,
        "duration": None,
        "steps": None,
        "activity": None,
        "queue_ahead": None,
        "reason": None,
        "progress_url": "/progress/t1",
        "final_url": None,
        "detail": None,
        "position": None,
        "now": NOW,
    }
    base.update(overrides)
    return TaskView(**base)


@pytest.fixture
def client(make_client):
    return make_client()


@pytest.fixture
def panel(client):
    """``panel(view, **macro_kwargs)`` -> the rendered panel's <section>."""
    env = client.app.state.templates.env

    def panel(v: TaskView, **kwargs) -> Node:
        tmpl = env.from_string('{% import "_ui.html" as ui %}{{ ui.task_panel(v, **kw) }}')
        doc = parse(tmpl.render(v=v, kw=kwargs))
        (section,) = [n for n in doc.iter() if n.tag == "section"]
        return section

    return panel


def _request(client) -> SimpleNamespace:
    return SimpleNamespace(app=client.app)


# The panel ---------------------------------------------------------------------


def test_task_panel_has_a_progressbar(panel):
    indeterminate = panel(view()).find(role="progressbar")
    assert indeterminate.name == "Deploy leaf-spine @ lab1"
    assert "aria-valuenow" not in indeterminate.attrs

    determinate = panel(view(steps=Steps(3, 8, "Link Utilisation"))).find(role="progressbar")
    assert determinate.name == "Deploy leaf-spine @ lab1"
    assert determinate.attrs["aria-valuenow"] == "3"
    assert determinate.attrs["aria-valuemax"] == "8"
    assert determinate.attrs["data-fraction"] == "0.375"
    assert "style" not in determinate.attrs  # the fraction is set from script


def test_task_panel_is_a_region_named_by_its_title(panel):
    section = panel(view())
    assert section.name == "Deploy leaf-spine @ lab1"
    assert section.find(role="heading").text == "Deploy leaf-spine @ lab1"
    assert section.attrs["data-state"] == "running"
    assert section.attrs["data-progress-url"] == "/progress/t1"
    assert section.attrs["data-started-at"] == str(NOW - 42)
    assert section.attrs["data-now"] == str(NOW)


@pytest.mark.parametrize(
    ("state", "reason", "words"),
    [
        ("queued", None, "Queued"),
        ("running", None, "Running"),
        ("finished", None, "Finished"),
        ("failed", "exit 2", "Failed exit 2"),
        ("unfinished", "did not finish while the studio ran", "Did not finish did not finish while the studio ran"),
    ],
)  # fmt: skip
def test_task_panel_states_render_their_badge_and_reason(panel, state, reason, words):
    ended = state in ("finished", "failed", "unfinished")
    section = panel(
        view(
            state=state,
            reason=reason,
            started_at=None if state == "queued" else NOW - 42,
            duration=42.0 if ended else None,
            queue_ahead=2 if state == "queued" else None,
            progress_url=None if ended else "/progress/t1",
        )
    )
    assert section.attrs["data-state"] == state
    (badge_box,) = [n for n in section.iter() if "data-task-badge" in n.attrs]
    assert badge_box.text == words
    if ended:
        assert "data-progress-url" not in section.attrs  # nothing left to poll


def test_running_panel_shows_elapsed_time_from_the_server(panel):
    section = panel(view(started_at=NOW - 185))
    (elapsed,) = [n for n in section.iter() if "data-task-elapsed" in n.attrs]
    assert elapsed.text == "3 min 05 s"


def test_finished_panel_is_a_summary_row(panel):
    section = panel(view(state="finished", duration=42.0, progress_url=None, detail="ok\n"))
    texts = section.text
    assert "Finished" in texts and "42 s" in texts
    bar = section.find(role="progressbar")
    assert bar.attrs["data-fraction"] == "1"
    (detail,) = [n for n in section.iter() if "data-task-detail" in n.attrs]
    assert "hidden" in detail.attrs  # settled: the output is a toggle away
    toggle = section.find(role="button", name="Show Output")
    assert toggle.attrs["aria-expanded"] == "false"


def test_failed_panel_stays_open_with_its_output_and_actions(client, panel):
    env = client.app.state.templates.env
    retry = Markup(
        env.from_string('{% import "_ui.html" as ui %}{{ ui.button("Retry") }}').render()
    )
    section = panel(
        view(
            state="failed",
            reason="exit 2",
            duration=12.0,
            progress_url=None,
            steps=Steps(2, 8, "Latency", unit="Report"),
            detail="line 1\nboom\n",
            position=12,
        ),
        actions=retry,
    )
    assert section.find(role="button", name="Retry")
    (detail,) = [n for n in section.iter() if "data-task-detail" in n.attrs]
    assert "hidden" not in detail.attrs
    assert "boom" in detail.text
    assert section.attrs["data-position"] == "12"
    for name in ("Copy", "Wrap", "Follow", "Hide Output"):
        assert section.find(role="button", name=name)


@pytest.mark.parametrize(
    ("ahead", "line"), [(1, "Queued · 1 render ahead"), (2, "Queued · 2 renders ahead")]
)
def test_queued_reads_renders_ahead(panel, ahead, line):
    section = panel(view(state="queued", started_at=None, queue_ahead=ahead, queue_noun="render"))
    (step,) = [n for n in section.iter() if "data-task-step" in n.attrs]
    assert step.text == line
    bar = section.find(role="progressbar")
    assert bar.attrs["data-mode"] == "queued"
    assert bar.attrs["data-fraction"] == "0"


def test_queue_noun_comes_from_the_view(panel):
    section = panel(view(state="queued", started_at=None, queue_ahead=2))
    (step,) = [n for n in section.iter() if "data-task-step" in n.attrs]
    assert step.text == "Queued · 2 tasks ahead"


def test_live_panel_carries_what_it_shows_when_the_task_is_lost(panel):
    """A panel whose task the studio no longer has ends in place as unfinished: its badge
    and words are drawn here, for task.js to put in place (it builds no markup)."""
    section = panel(view())
    (lost,) = [n for n in section.iter() if n.tag == "template" and "data-task-lost" in n.attrs]
    assert lost.raw_text == "Did not finish the studio no longer has this task"
    (step,) = [n for n in section.iter() if "data-task-step" in n.attrs]
    assert step.attrs["data-reconnecting"] == "Reconnecting…"
    ended = panel(view(state="failed", reason="exit 2", duration=1.0, progress_url=None))
    assert not [n for n in ended.iter() if n.tag == "template"]


def test_a_capped_well_carries_its_cap_and_the_trimmed_line(panel):
    """The well task.js appends to is kept to the server's cap (a lab command's
    MAX_BUFFER): the panel carries the cap and the line a trimmed well starts with, so the
    script hard-codes neither. A panel with no cap carries neither."""
    capped = panel(view(detail="line one\n", position=9, output_cap=4096))
    assert capped.attrs["data-output-cap"] == "4096"
    assert capped.attrs["data-output-trimmed"] == TRIMMED_LINE == "Earlier output was trimmed."
    plain = panel(view(detail="line one\n", position=9))
    assert "data-output-cap" not in plain.attrs and "data-output-trimmed" not in plain.attrs
    no_well = panel(view(output_cap=4096))
    assert "data-output-cap" not in no_well.attrs


def test_copy_has_a_note_for_a_page_that_cannot_copy(panel):
    """Copy without a clipboard to write to says so beside the button, in words the macro
    draws (task.js only shows it)."""
    section = panel(view(detail="line one\n", position=9))
    (note,) = [n for n in section.iter() if "data-task-copy-failed" in n.attrs]
    assert note.raw_text == "Copy isn't available here" and "hidden" in note.attrs


@pytest.mark.parametrize(
    ("steps", "activity", "line"),
    [
        (Steps(2, 8, "Link Utilisation", unit="Report"), None, "Report 3 of 8 · Link Utilisation"),
        (Steps(0, 7, None), None, "Step 1 of 7"),
        (Steps(7, 7, None), None, "Step 7 of 7"),
        (None, "Configuring BGP on leaf2", "Configuring BGP on leaf2"),
        (None, None, "Starting"),
    ],
)  # fmt: skip
def test_step_line_always_says_something(panel, steps, activity, line):
    section = panel(view(steps=steps, activity=activity))
    (step,) = [n for n in section.iter() if "data-task-step" in n.attrs]
    assert step.text == line


def test_a_running_bar_is_never_full():
    from fabricgym_studio.tasks import bar_for

    assert bar_for(view(steps=Steps(8, 8, None))).fraction < 1
    assert bar_for(view(state="finished", duration=1.0, steps=Steps(8, 8, None))).fraction == 1


def test_a_task_that_never_started_ends_with_an_empty_track():
    """A task that ended while still queued (lost, or left unfinished by a restart) did no
    work: its stopped bar is an empty track, never a full one."""
    from fabricgym_studio.tasks import bar_for

    never = bar_for(view(state="unfinished", reason="gone", started_at=None))
    assert (never.mode, never.fraction) == ("stopped", 0)
    ran = bar_for(view(state="unfinished", reason="gone", duration=5.0))
    assert (ran.mode, ran.fraction) == ("stopped", 1)


@pytest.mark.parametrize(
    ("seconds", "words"),
    [(0, "0 s"), (42.9, "42 s"), (60, "1 min 00 s"), (185, "3 min 05 s"),
     (3600, "1 h 00 min"), (4320, "1 h 12 min")],
)  # fmt: skip
def test_durations_read_as_people_say_them(seconds, words):
    assert format_duration(seconds) == words


# The progress document ---------------------------------------------------------


def test_task_json_carries_badge_html_and_server_now(client):
    doc = task_json(
        view(state="failed", reason="exit 2", duration=3.0, detail="x\n", position=40),
        _request(client),
    )
    json.dumps(doc)  # a JSON document
    assert doc["now"] == NOW
    assert doc["state"] == "failed"
    assert doc["done"] is True
    badge = parse(doc["badge_html"])
    assert " ".join(badge.text.split()) == "Failed exit 2"
    assert doc["output"] == {"text": "x\n", "next": 40, "trimmed": False}
    assert set(doc) >= {
        "state", "steps", "activity", "queue_ahead", "reason", "started_at", "duration",
        "now", "badge_html", "output", "done",
    }  # fmt: skip


def test_task_json_of_a_running_task(client):
    doc = task_json(view(steps=Steps(3, 8, "Drops")), _request(client))
    assert doc["done"] is False
    assert doc["output"] is None
    assert doc["steps"] == {"done": 3, "total": 8, "label": "Drops", "unit": "Step"}
    assert doc["display"]["step_line"] == "Step 4 of 8 · Drops"
    assert doc["display"]["bar"] == {"mode": "determinate", "fraction": 0.375, "value": 3, "max": 8}
    assert "Running" in parse(doc["badge_html"]).text


# The gallery's fake task ---------------------------------------------------------


def _fake(client, start, at, after=0, steps=1):
    response = client.get(
        "/design/fake-task", params={"start": start, "now": at, "after": after, "steps": steps}
    )
    assert response.status_code == 200
    return response.json()


def test_fake_task_progresses_and_finishes(client):
    t0 = NOW
    docs, after = [], 0
    for at in (t0, t0 + 5, t0 + 12.4, t0 + 25):
        doc = _fake(client, t0, at, after)
        docs.append(doc)
        after = doc["output"]["next"]
    done = [d["steps"]["done"] for d in docs]
    assert done == sorted(done) and done[0] == 0 and done[-1] == 8
    nexts = [d["output"]["next"] for d in docs]
    assert nexts[1] > nexts[0] and nexts[2] > nexts[1] and nexts[3] > nexts[2]
    assert [d["done"] for d in docs] == [False, False, False, True]
    assert docs[-1]["state"] == "finished" and docs[-1]["duration"] == 20
    assert docs[1]["state"] == "running" and docs[1]["started_at"] == t0
    # Each poll returns only what follows the position it sent: no repeats, no gap.
    whole = _fake(client, t0, t0 + 25)["output"]["text"]
    assert "".join(d["output"]["text"] for d in docs) == whole
    assert docs[-1]["display"]["bar"]["fraction"] == 1


def test_fake_task_without_steps_is_indeterminate(client):
    doc = _fake(client, NOW, NOW + 3, steps=0)
    assert doc["steps"] is None
    assert doc["display"]["bar"]["mode"] == "indeterminate"
    last = [line.strip() for line in doc["output"]["text"].splitlines() if line.strip()][-1]
    assert doc["activity"] == last == doc["display"]["step_line"]


def test_fake_task_can_vanish(client):
    response = client.get("/design/fake-task", params={"start": NOW, "now": NOW + 3, "gone": 1})
    assert response.status_code == 404


def test_fake_task_can_fail(client):
    doc = _fake(client, NOW, NOW + 3)
    params = {"start": NOW, "now": NOW + 9, "fail": 4, "after": doc["output"]["next"]}
    failed = client.get("/design/fake-task", params=params).json()
    assert failed["state"] == "failed" and failed["reason"] == "exit 2"
    assert failed["done"] is True and failed["duration"] == 4
    whole = client.get("/design/fake-task", params={**params, "after": 0}).json()
    assert whole["output"]["text"].rstrip().endswith("line 20 of Throughput")  # output stops at 4 s


def test_fake_task_final_panel_is_the_summary(client):
    response = client.get("/design/fake-task/panel", params={"start": NOW, "now": NOW + 30})
    section = next(n for n in parse(response.text).iter() if n.tag == "section")
    assert section.attrs["data-state"] == "finished"
    assert "data-progress-url" not in section.attrs
    assert "20 s" in section.text


def test_fake_task_final_panel_keeps_its_failure(client):
    """The final swap's URL carries ``fail``, so a failed fake ends failed, not finished."""
    params = {"start": NOW, "now": NOW + 30, "fail": 4}
    response = client.get("/design/fake-task/panel", params=params)
    section = next(n for n in parse(response.text).iter() if n.tag == "section")
    assert section.attrs["data-state"] == "failed"
    assert "exit 2" in section.text


def test_fake_task_takes_a_cap_for_its_well(client):
    """``cap`` sizes the fake's well in characters, so the gallery can show a well trimmed
    in seconds: the cap rides on every URL the panel polls or swaps from, and a draw from
    position 0 past the cap starts with the trimmed line, as a lab command's reload does."""
    page = parse(client.get("/design", params={"cap": 2000}).text)
    live = [n for n in page.iter() if n.tag == "section" and "data-progress-url" in n.attrs]
    assert live and all(n.attrs["data-output-cap"] == "2000" for n in live)
    assert all("cap=2000" in n.attrs["data-progress-url"] for n in live)
    assert all("cap=2000" in n.attrs["data-final-url"] for n in live)
    response = client.get(
        "/design/fake-task/panel", params={"start": NOW, "now": NOW + 15, "cap": 2000}
    )
    well = html.unescape(
        re.search(r"<pre[^>]*data-task-output[^>]*>(.*?)</pre>", response.text, re.S)[1]
    )
    assert well.startswith(TRIMMED_LINE + "\n") and len(well) == 2000
    uncapped = parse(client.get("/design").text)
    assert not [n for n in uncapped.iter() if "data-output-cap" in n.attrs]


# The gallery and the shell -------------------------------------------------------


def test_gallery_shows_every_task_panel_state(client):
    page = parse(client.get("/design").text)
    heading = page.find(tag="h2", text="Task Panel")
    card = heading.parent
    assert card is not None
    states = [n.attrs["data-state"] for n in card.iter() if n.tag == "section"]
    for state in ("queued", "running", "finished", "failed", "unfinished"):
        assert state in states, states
    lines = {n.text for n in card.iter() if "data-task-step" in n.attrs}
    assert "Queued · 2 renders ahead" in lines
    assert "Report 3 of 8 · Link Utilisation" in lines
    live = [n for n in card.iter() if n.tag == "section" and "data-progress-url" in n.attrs]
    assert {n.attrs["data-progress-url"].split("?")[0] for n in live} == {"/design/fake-task"}
    assert card.find(role="button", name="Retry")


def test_task_js_is_linked_deferred_with_a_hashed_url(client):
    page = parse(client.get("/design").text)
    (script,) = [
        n for n in page.iter() if n.tag == "script" and "task.js" in n.attrs.get("src", "")
    ]
    assert "defer" in script.attrs
    assert "?v=" in script.attrs["src"]


def test_the_output_wraps_in_the_browser_by_default(panel):
    # Commands print unwrapped (lab/commands.py NO_WRAP_COLUMNS), so the well wraps them at
    # whatever width the window has; Wrap starts pressed and turns it off.
    tree = panel(view(detail="a long line"))
    (out,) = [n for n in tree.iter() if "data-task-output" in n.attrs]
    well = next(a for a in ancestors(out) if "well" in a.attrs.get("class", "").split())
    assert "well-wrap" in well.attrs["class"].split()
    (wrap,) = [n for n in tree.iter() if "data-task-wrap" in n.attrs]
    assert wrap.attrs["aria-pressed"] == "true"
