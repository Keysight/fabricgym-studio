"""The viewer's "Show findings" choice on the reports panel. The checkbox
(static/app.js) stores it in a cookie, like the theme, so every report the
viewer renders afterwards honours it; findings show by default."""

from __future__ import annotations

from starlette.requests import Request

FINDINGS_COOKIE = "fabricgym-findings"


def findings_shown(request: Request) -> bool:
    return request.cookies.get(FINDINGS_COOKIE) != "hide"
