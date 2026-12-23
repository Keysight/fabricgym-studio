"""Each page loads in a real browser, does its one job, and raises no script error.

The unit tests read the HTML the server sends; these run the page's scripts (static/*.js,
htmx, CodeMirror, the editor bundle) against it, so a page whose wiring breaks fails here.
"""

from __future__ import annotations

import re
from urllib.parse import quote

import pytest
from fabricgym.runs import runs_dir
from fabricgym.testing import finished_run
from playwright.sync_api import Page, expect

from fabricgym_studio.lab.description import load_description
from tests.lab.test_lab_page import FAKE, PIPELINE, new_lab, rel

pytestmark = pytest.mark.browser


def test_runs_page(page: Page, page_errors: list[str], live_server, tmp_path):
    finished_run(runs_dir(tmp_path), "smoke-run")
    page.goto(live_server() + "/")
    # The table is htmx's: it loads after the page, from /partials/runs.
    runs = page.locator("#runs")
    expect(runs.get_by_role("link", name="smoke-run", exact=True)).to_be_visible()
    assert page_errors == []


def test_sql_page_runs_a_query(page: Page, page_errors: list[str], live_server):
    page.goto(live_server() + "/sql")
    # CodeMirror replaces the textarea (static/app.js); its text is what the form posts.
    editor = page.locator(".CodeMirror")
    expect(editor).to_be_visible()
    editor.click()
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.type("SELECT 1")
    page.get_by_role("button", name="Run", exact=True).click()
    expect(page.locator("#result").get_by_role("cell", name="1", exact=True)).to_be_visible()
    assert page_errors == []


def test_lab_page_opens_the_editor(page: Page, page_errors: list[str], live_server, workspace):
    desc = load_description(workspace)
    lab_id, _ = new_lab(workspace, desc, PIPELINE)
    path = rel(desc, "site", site="s1")
    page.goto(live_server(lab_command=FAKE) + f"/labs/{lab_id}")
    file_href = f"/labs/{lab_id}/file?path={quote(path, safe='/')}"
    page.locator(f'a[href="{file_href}"]').first.click()
    expect(page).to_have_url(re.compile(re.escape(file_href) + "$"))
    # The editor bundle mounts Monaco in #file-editor (static/lab.js).
    expect(page.locator("#file-editor .monaco-editor")).to_be_visible()
    assert page_errors == []
