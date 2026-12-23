"""Feedback plumbing (ui-refinement.md#feedback, design-language.md#progress, #messages):
the toast header, the shell's toast template, page progress line and failure banner, and
the gallery's demonstrations of each. Their timing (busy, the 300 ms page line, polling
being silent) is script, proven in a browser; these hold the markup it relies on."""

from __future__ import annotations

import asyncio
import json

import pytest

from fabricgym_studio.feedback import TOAST_TONES, toast_header
from tests.a11y import Node, parse


@pytest.fixture
def client(make_client):
    return make_client()


# toast_header ---------------------------------------------------------------------


def test_toast_header_is_an_hx_trigger_event():
    header = toast_header("success", "Lab added")
    assert list(header) == ["HX-Trigger"]
    assert json.loads(header["HX-Trigger"]) == {"toast": {"tone": "success", "text": "Lab added"}}


def test_toast_header_is_ascii_for_any_text():
    """A header is Latin-1 on the wire: the text rides as JSON escapes, which htmx decodes."""
    header = toast_header("info", "Moved “lab1” → Workspace…")
    header["HX-Trigger"].encode("ascii")
    assert json.loads(header["HX-Trigger"])["toast"]["text"] == "Moved “lab1” → Workspace…"


def test_toast_header_can_fire_more_events_with_the_toast():
    """Move to Workspace's answer toasts and refreshes the lab page (its "lab-changed")."""
    header = toast_header("success", "Moved x", also=("lab-changed",))
    assert json.loads(header["HX-Trigger"]) == {
        "toast": {"tone": "success", "text": "Moved x"},
        "lab-changed": {},
    }


@pytest.mark.parametrize("tone", ["danger", "neutral", ""])
def test_toast_header_refuses_danger_and_unknown_tones(tone):
    """A failure is never only a toast (design-language.md#messages)."""
    with pytest.raises(ValueError):
        toast_header(tone, "x")


def test_toast_tones():
    assert TOAST_TONES == ("success", "info", "warning")


# The shell ------------------------------------------------------------------------


def _shell(client) -> Node:
    return parse(client.get("/design").text)


def _toasts_in(template: Node) -> list[Node]:
    return [n for n in template.iter() if "toast" in n.attrs.get("class", "").split()]


def test_shell_has_a_toast_for_each_tone_to_clone(client):
    page = _shell(client)
    template = page.by_id("toast-template")
    assert template is not None and template.tag == "template"
    toasts = _toasts_in(template)
    assert [t.attrs["data-tone"] for t in toasts] == list(TOAST_TONES)
    for toast in toasts:
        assert toast.role == "status"
        assert "tabindex" not in toast.attrs  # a toast never takes focus
        icons = [n for n in toast.iter() if n.tag == "svg"]
        assert icons, toast  # the tone's icon, drawn by the server
        assert [n for n in toast.iter() if "data-toast-text" in n.attrs]
        assert toast.find(role="button", name="Dismiss")


def test_shell_toast_region_is_polite(client):
    region = _shell(client).by_id("toasts")
    assert region is not None and region.attrs["aria-live"] == "polite"


def test_shell_has_the_page_progress_line_hidden(client):
    line = _shell(client).by_id("page-progress")
    assert line is not None and line.hidden


FAILURES = {
    "studio-unreachable": "The studio could not be reached.",
    "studio-error": "The studio hit an error.",
}
"""Each failure banner's id and title: no answer (a network error, a timeout), or a server
error on a request with nowhere to show it. The script only picks which to show."""


@pytest.mark.parametrize(("id_", "title"), list(FAILURES.items()))
def test_shell_has_the_failure_banners_hidden_outside_the_content(client, id_, title):
    """Hidden until a request fails with nowhere to show it. They sit outside main.content,
    so the column's stack rule never gives the page's first block a top margin for them."""
    page = _shell(client)
    banner = page.by_id(id_)
    assert banner is not None and banner.hidden
    assert "banner-danger" in banner.attrs["class"]
    assert banner.role == "alert"
    (heading,) = [n for n in banner.iter() if "banner-title" in n.attrs.get("class", "")]
    assert heading.raw_text == title  # raw: .text, like a reader, skips a hidden banner's
    assert banner.find(role="button", name="Reload Page")
    node: Node | None = banner
    while node is not None:
        assert node.tag != "main", "a failure banner is inside main.content"
        node = node.parent


def test_the_error_banner_says_where_the_log_is(client):
    banner = _shell(client).by_id("studio-error")
    assert banner is not None
    assert "fabricgym-studio status" in banner.raw_text and "log" in banner.raw_text


def test_every_page_has_the_feedback_shell(client):
    for url in ("/", "/labs", "/sql", "/methodologies"):
        page = parse(client.get(url).text)
        for id_ in ("toast-template", *FAILURES, "page-progress", "toasts"):
            assert page.by_id(id_) is not None, (url, id_)


# The gallery ----------------------------------------------------------------------


def _card(page: Node, title: str) -> Node:
    heading = page.find(tag="h2", text=title)
    assert heading.parent is not None
    return heading.parent


def test_gallery_shows_each_toast_tone_and_a_live_demo(client):
    card = _card(_shell(client), "Toasts")
    tones = [t.attrs["data-tone"] for t in _toasts_in(card)]
    assert tones == list(TOAST_TONES)
    for tone in TOAST_TONES:
        button = card.find(role="button", name=f"Show {tone.title()} Toast")
        assert button.attrs["hx-get"] == f"/design/toast?tone={tone}"
        assert button.attrs["hx-swap"] == "none"


def test_gallery_page_progress_demo(client):
    card = _card(_shell(client), "Page Progress")
    slow = card.find(role="button", name="Send Slow Request")
    assert slow.attrs["hx-get"] == "/design/slow?ms=1500"
    fast = card.find(role="button", name="Send Fast Request")
    assert fast.attrs["hx-get"] == "/design/slow?ms=100"
    (polled,) = [n for n in card.iter() if "hx-trigger" in n.attrs]
    assert polled.attrs["hx-trigger"].startswith("every ")
    assert polled.attrs["hx-get"].startswith("/design/slow?ms=")
    assert polled.attrs["hx-swap"] == "none"


def test_gallery_failure_banner_specimens_and_trigger(client):
    card = _card(_shell(client), "Failure Banner")
    specimens = [n for n in card.iter() if "banner-danger" in n.attrs.get("class", "")]
    titles = [
        t.text for n in specimens for t in n.iter() if "banner-title" in t.attrs.get("class", "")
    ]
    assert titles == list(FAILURES.values())
    for specimen in specimens:
        assert specimen.role is None  # a specimen, not an alert on every gallery load
        assert "id" not in specimen.attrs
    fail = card.find(role="button", name="Fail a Background Request")
    assert fail.attrs["hx-get"] == "/design/unavailable" and fail.attrs["hx-swap"] == "none"


# The gallery's routes ---------------------------------------------------------------


def test_design_toast_route_answers_with_the_header(client):
    response = client.get("/design/toast", params={"tone": "warning"})
    assert response.status_code == 204
    assert json.loads(response.headers["HX-Trigger"])["toast"]["tone"] == "warning"
    assert client.get("/design/toast", params={"tone": "danger"}).status_code == 422


def test_design_slow_route_sleeps_at_most_three_seconds(client, monkeypatch):
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    assert client.get("/design/slow", params={"ms": 1500}).status_code == 204
    assert client.get("/design/slow", params={"ms": 10**9}).status_code == 204
    assert client.get("/design/slow", params={"ms": -5}).status_code == 204
    assert slept == [1.5, 3.0, 0.0]


def test_design_unavailable_route_is_a_5xx(client):
    assert client.get("/design/unavailable").status_code == 503


# The stylesheet -----------------------------------------------------------------------


def test_busy_reaches_a_forms_submit_button():
    """htmx marks a form-issued request on the form, not its button (package A carry-over)."""
    from tests.test_design_tokens import STATIC

    css = (STATIC / "app.css").read_text()
    for sel in ("form.htmx-request [type=submit]", "form.htmx-request .btn[type=submit]"):
        assert sel in css, sel
