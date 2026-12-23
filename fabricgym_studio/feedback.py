"""Toasts fired by a response header (ui-refinement.md#feedback): the route that did the
work words its confirmation, and static/app.js draws it from the shell's toast template.

A toast confirms an action whose result is not otherwise visible. It is never the only
sign of a failure (design-language.md#messages), so there is no danger tone."""

from __future__ import annotations

import json
from collections.abc import Sequence

TOAST_TONES = ("success", "info", "warning")
"""The tones a toast takes, in the order the shell's template draws them."""


def toast_header(tone: str, text: str, *, also: Sequence[str] = ()) -> dict[str, str]:
    """The ``HX-Trigger`` header that shows one toast: merge it into a response's headers.
    ``also`` names more events the same answer fires on its element, each bubbling to the
    body (a lab's "lab-changed", which refreshes its page in place). The JSON is ASCII
    (non-ASCII text rides as escapes), so it survives any header."""
    if tone not in TOAST_TONES:
        raise ValueError(f"a toast is {', '.join(TOAST_TONES)}, not {tone!r}")
    events: dict[str, object] = {"toast": {"tone": tone, "text": text}}
    events.update({name: {} for name in also})
    return {"HX-Trigger": json.dumps(events)}
