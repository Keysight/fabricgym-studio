"""Fixtures for the browser smoke tests: the app on a real port, and the page's script errors.

The app is served by uvicorn in a thread of the test process, so a fixture's patches (the
``workspace`` fixture's ``installation.current``, say) hold for the requests the browser makes.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from playwright.sync_api import ConsoleMessage, Error, Page

from tests.conftest import build_app

START_TIMEOUT_S = 15


@pytest.fixture
def live_server(tmp_path: Path) -> Iterator[Callable[..., str]]:
    """``live_server(**app_kwargs)`` -> the base URL (``http://127.0.0.1:<port>``) of the app
    ``make_client`` would build over ``tmp_path`` with ``app_kwargs``, served by uvicorn on a
    free loopback port until the test ends."""
    servers: list[tuple[uvicorn.Server, threading.Thread]] = []

    def serve(**app_kwargs: Any) -> str:
        app = build_app(tmp_path, **app_kwargs)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        servers.append((server, thread))
        deadline = time.monotonic() + START_TIMEOUT_S
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("the studio did not start serving")
            time.sleep(0.05)
        return f"http://127.0.0.1:{port}"

    yield serve
    for server, thread in servers:
        server.should_exit = True
        thread.join(timeout=START_TIMEOUT_S)


@pytest.fixture
def page_errors(page: Page) -> list[str]:
    """Every ``console.error`` message and uncaught exception (``pageerror``) on ``page``, in
    the order they happened: a test ends by asserting this is empty."""
    errors: list[str] = []

    def on_console(message: ConsoleMessage) -> None:
        if message.type == "error":
            where = message.location
            errors.append(
                f"console.error at {where.get('url')}:{where.get('lineNumber')}: {message.text}"
            )

    def on_pageerror(error: Error) -> None:
        errors.append(f"pageerror: {error.name}: {error.message}\n{error.stack}")

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    return errors
