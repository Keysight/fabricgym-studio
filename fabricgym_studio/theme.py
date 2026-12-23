"""The viewer's light/dark choice. The header toggle (static/app.js) stores it
in a cookie, so the server paints the first frame and every chart in the
chosen theme; dark is the default."""

from __future__ import annotations

from typing import Literal

from starlette.requests import Request

Theme = Literal["dark", "light"]

THEME_COOKIE = "fabricgym-theme"
DEFAULT_THEME: Theme = "dark"


def theme_of(request: Request) -> Theme:
    return "light" if request.cookies.get(THEME_COOKIE) == "light" else DEFAULT_THEME


def theme_context(request: Request) -> dict[str, str]:
    """Jinja context processor: every page knows the theme it is painted in."""
    return {"theme": theme_of(request)}
