"""Error responses.

The JSON API (``/api/...``) answers ``{"detail": ...}``. Pages answer an HTML
page with the status, and htmx partials (``/partials/...``) an HTML card that
htmx swaps into place. Error text is autoescaped like every other value."""

from __future__ import annotations

from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

from fabricgym.runs import QueryError, QueryErrorKind
from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

QUERY_ERROR_STATUS: dict[QueryErrorKind, int] = {"refused": 400, "timeout": 504, "unavailable": 503}
"""The HTTP status a failed query answers with, by its kind."""


def _title(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return f"Error {status}"


def error_response(
    request: Request,
    status: int,
    detail: str,
    headers: Mapping[str, str] | None = None,
    *,
    in_place: bool = False,
) -> Response:
    """``detail`` with ``status``, shaped for the path: JSON, a card or a page. ``in_place``
    asks for the card on any path: for a form posted by htmx whose answer is swapped in
    where it was posted, while the same form posted plainly gets the page."""
    path = request.url.path
    context: dict[str, Any]
    if path.startswith("/api/"):
        return JSONResponse({"detail": detail}, status_code=status, headers=dict(headers or {}))
    if in_place or path.startswith("/partials/"):
        name, context = "_error_card.html", {"title": _title(status), "detail": detail}
    elif status == 404:
        name, context = "not_found.html", {"active": None, "detail": detail}
    else:
        name = "error.html"
        context = {"active": None, "status": status, "title": _title(status), "detail": detail}
    response: HTMLResponse = request.app.state.templates.TemplateResponse(
        request, name, context, status_code=status, headers=dict(headers or {})
    )
    return response


def query_error_handler(request: Request, exc: Exception) -> Response:
    """A QueryService failure answers its kind's status (400/503/504), never a 500."""
    assert isinstance(exc, QueryError)
    return error_response(request, QUERY_ERROR_STATUS[exc.kind], str(exc))


def http_error_handler(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, StarletteHTTPException)
    detail = str(exc.detail)
    if exc.status_code == 404 and exc.detail == "Not Found":
        detail = request.url.path
    if request.url.path.startswith("/api/"):
        return JSONResponse(
            {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
        )
    return error_response(request, exc.status_code, detail, exc.headers)


def validation_error_handler(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, RequestValidationError)
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": jsonable_encoder(exc.errors())}, status_code=422)
    problems = "; ".join(
        f"{'.'.join(str(p) for p in e.get('loc', ()))}: {e.get('msg', '')}" for e in exc.errors()
    )
    return error_response(request, 422, problems)
