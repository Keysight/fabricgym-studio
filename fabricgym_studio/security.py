"""Refusing cross-site use of the dashboard.

The SQL guard keeps user SQL to the workspace's own tables (no table function,
no file-, dictionary- or network-reading function), but those tables expose
every run in the results tree, so a page on another site must still not be
able to run SQL here and read the answer or send it out. Three checks keep SQL authorship to the local user's own tabs and tools:

- a Host allowlist, which defeats DNS rebinding: a rebound name arrives with
  the attacker's host name in ``Host``. A wildcard bind (``0.0.0.0``) has none:
  it answers to any name, by user decision, so it relies on the other two;
- refusing query-running requests (every POST, and the CSV GET) that a
  browser marks as coming from another origin;
- run-directory HTML served under a sandbox CSP, so it runs in an opaque
  origin and its requests are cross-origin too (see ``run_routes``).
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
WILDCARD_BINDS = frozenset({"0.0.0.0", "::", ""})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# GETs that do real work (run SQL, start a render), so a foreign origin may not trigger them.
QUERY_GETS = frozenset(
    {
        "/api/query.csv",
        "/partials/compare-reports",
        "/partials/run-reports",
        "/partials/labs/counts",
        "/partials/labs/shapes",  # runs lab choices
    }
)
# GETs under a lab that run a command (the out-of-date check, the rebuild preview, the
# guide's lab status, the file editor's lab choices).
QUERY_GET_PATTERNS = (
    re.compile(r"/partials/labs/[^/]+/status"),
    re.compile(r"/partials/labs/[^/]+/preview"),
    re.compile(r"/partials/labs/[^/]+/guide"),
    re.compile(r"/labs/[^/]+/choices"),
)
SANDBOX_HEADERS = {
    "Content-Security-Policy": "sandbox allow-scripts",
    "X-Content-Type-Options": "nosniff",
}
"""Headers for HTML a run wrote: scripts run, but in an opaque origin."""


def _bare(host: str) -> str:
    return host.strip().lower().removeprefix("[").removesuffix("]")


def allowed_hosts(bind_host: str, extra: Iterable[str] = ()) -> frozenset[str] | None:
    """Host names (no port, IPv6 unbracketed, lower case) the app answers to.

    Loopback names, the bind host and ``extra``; None for a wildcard bind,
    which answers to any name: a machine's own idea of its names (``getfqdn``
    can return the bare host name) rarely matches every name, address and
    alias other machines reach it by."""
    if bind_host.strip() in WILDCARD_BINDS:
        return None
    names = set(LOOPBACK) | {_bare(h) for h in extra} | {_bare(bind_host)}
    names.discard("")
    return frozenset(names)


def host_name(netloc: str) -> str | None:
    """The host part of ``host[:port]`` (IPv6 bracketed), or None if malformed."""
    netloc = netloc.strip()
    if netloc.startswith("["):
        end = netloc.find("]")
        port = netloc[end + 1 :] if end > 0 else None
        if port is None or (port and not (port[0] == ":" and port[1:].isdigit())):
            return None
        return netloc[1:end].lower()
    name, _, port = netloc.partition(":")
    if ":" in port or (port and not port.isdigit()):
        return None
    return name.lower()


def _is_same_origin(request: Request) -> bool:
    """True unless the browser says the request came from another origin.

    With an ``Origin``, it must be this request's own scheme and Host (so
    another port or scheme on the same machine is foreign, as is ``null``). Without
    one, ``Sec-Fetch-Site: cross-site`` is foreign; no header at all is curl or
    a script run by the user, and is admitted."""
    origin = request.headers.get("origin")
    if origin is not None:
        parts = urlsplit(origin)
        host = request.headers.get("host", "")
        return parts.scheme == request.url.scheme and parts.netloc.lower() == host.lower()
    return request.headers.get("sec-fetch-site") != "cross-site"


def _refusal(request: Request, detail: str) -> Response:
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": detail}, status_code=403)
    from fabricgym_studio.errors import error_response

    return error_response(request, 403, detail)


def install(app: FastAPI, hosts: frozenset[str] | None) -> None:
    """Add the Host and Origin checks to ``app`` as one HTTP middleware.

    ``hosts`` None admits any well-formed ``Host``."""

    @app.middleware("http")
    async def refuse_cross_site(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        name = host_name(request.headers.get("host", ""))
        if name is None or (hosts is not None and name not in hosts):
            return PlainTextResponse("Invalid host header", status_code=400)
        path = request.url.path
        runs_sql = (
            request.method not in SAFE_METHODS
            or path in QUERY_GETS
            or any(p.fullmatch(path) for p in QUERY_GET_PATTERNS)
        )
        if runs_sql and not _is_same_origin(request):
            return _refusal(request, "cross-origin request refused")
        return await call_next(request)


def is_loopback(host: str) -> bool:
    """True when ``host`` (a bind address or name) can only be reached from this machine.

    ``127.0.0.0/8``, ``::1`` and ``localhost``; a wildcard (``0.0.0.0``, ``::``), any
    other address and any other name is not, since a name may resolve anywhere."""
    name = _bare(host)
    if name == "localhost":
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    # Python 3.12 and 3.13 disagree about ::ffff:127.0.0.1; a mapped address is never
    # taken for loopback here (a dual-stack socket may reach it from elsewhere).
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return False
    return address.is_loopback


# --- who may change things ---
#
# Every gate on a change asks ``access(request)`` for the one permission it needs, never how
# the server was started: today the policy is the bind address (a loopback studio may do
# everything, any other nothing), and logins would replace only the policy. Whether a page
# may send secrets is a separate question, of the channel (``secure_channel``), not of who
# asks: masked values still cross the network in clear text over plain HTTP.

EDIT_FILES = "edit_files"
"""Save a lab or config file or an experiment's record, write or discard its draft, Edit
Anyway."""
RUN_COMMANDS = "run_commands"
"""Commands that write local files or only read the lab: Build, Discover, a scaffold, New
Pipeline, a preview's Accept, an experiment's Create, the validate after its record's Save."""
CHANGE_LAB = "change_lab"
"""Commands that change lab equipment or its record: Deploy, Cleanup, Mark Destroyed, an
experiment's Run (its impairments cut and cap links)."""
MANAGE_LABS = "manage_labs"
"""Change which labs the studio tracks and where files live: Add Lab, Move to Workspace."""
PERMISSIONS = frozenset({EDIT_FILES, RUN_COMMANDS, CHANGE_LAB, MANAGE_LABS})

NOT_LOOPBACK = (
    "This studio is read-only: it is bound to a non-loopback address, and with no logins "
    "anyone who can reach it could write files and run commands on lab equipment"
)
"""Why the bind policy grants nothing: there are no logins to say who may change things."""


@dataclass(frozen=True)
class Access:
    """What one request may change: the permissions it has, and why it lacks the others."""

    granted: frozenset[str]
    reason: str | None = None
    """Why a permission not granted is not, in words a page shows (a tip, a banner, a 403)."""

    def __post_init__(self) -> None:
        unknown = self.granted - PERMISSIONS
        if unknown:
            raise ValueError(f"unknown permissions: {sorted(unknown)}")

    def can(self, permission: str) -> bool:
        if permission not in PERMISSIONS:
            raise ValueError(f"unknown permission: {permission!r}")
        return permission in self.granted

    def why_not(self, permission: str) -> str | None:
        """None when ``permission`` is granted, else why it is not."""
        return None if self.can(permission) else (self.reason or "Not permitted")

    @property
    def everything(self) -> bool:
        """Whether every permission is granted (no read-only note to show)."""
        return self.granted == PERMISSIONS


AccessPolicy = Callable[[Request], Access]


def bind_policy(request: Request) -> Access:
    """The policy until there are logins: everything on a loopback bind, nothing otherwise."""
    if is_loopback(request.app.state.bind_host):
        return Access(PERMISSIONS)
    return Access(frozenset(), NOT_LOOPBACK)


def access(request: Request) -> Access:
    """What ``request`` may change, by the app's policy (``create_app(access_policy=)``)."""
    policy: AccessPolicy = getattr(request.app.state, "access_policy", None) or bind_policy
    return policy(request)


def secure_channel(request: Request) -> bool:
    """Whether a page may carry secret values: only to this machine, today (a loopback bind).
    TLS would make another channel secure; a login would not."""
    return is_loopback(request.app.state.bind_host)
