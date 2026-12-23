"""The shell every page shares (templates/base.html): the top bar, the theme switch, the
always-present regions, and the scripts each page loads
(docs/designs/design-language.md#shell, docs/designs/ui-refinement.md#shell)."""

from __future__ import annotations

import re

import pytest
from fabricgym.runs import runs_dir
from fabricgym.testing import finished_run

from fabricgym_studio.theme import THEME_COOKIE
from tests.a11y import Node, parse

pytestmark = pytest.mark.unit

PICTOGRAPHS = re.compile("[☀-➿\U0001f000-\U0001faff]")


def _top_bar(page: Node) -> Node:
    (bar,) = [n for n in page.iter() if n.tag == "header" and n.find_all(name="Main")]
    return bar


def _theme_buttons(page: Node) -> dict[str, Node]:
    group = page.find(role="group", name="Theme")
    assert group.attrs["id"] == "theme-toggle"
    buttons = group.find_all(role="button")
    assert [b.name for b in buttons] == ["Light", "Dark"]
    assert [b.attrs["data-theme-choice"] for b in buttons] == ["light", "dark"]
    assert all(b.text == "" for b in buttons)  # icon only: the name is the label
    return {b.name: b for b in buttons}


def test_top_bar_marks_current_page(make_client):
    page = parse(make_client().get("/labs").text)
    nav = page.find(role="navigation", name="Main")
    links = nav.find_all(role="link")
    assert [link.name for link in links] == ["Test Runs", "Methodologies", "Labs", "SQL"]
    (current,) = [link for link in links if link.attrs.get("aria-current") == "page"]
    assert current.name == "Labs" and current.attrs["href"] == "/labs"
    # The brand links home but is not one of the page links.
    in_nav = list(nav.iter())
    (brand,) = [n for n in _top_bar(page).find_all(role="link") if n not in in_nav]
    assert brand.attrs["href"] == "/" and "FabricGym" in brand.text
    assert brand.find(role="img", name="Keysight")


def test_top_bar_marks_nothing_on_a_bare_page(make_client):
    page = parse(make_client().get("/healthz/page").text)
    nav = page.find(role="navigation", name="Main")
    assert not [n for n in nav.iter() if "aria-current" in n.attrs]


def test_theme_switch_names_and_state(make_client):
    client = make_client()
    page = parse(client.get("/healthz/page").text)
    (html,) = page.find_all(tag="html")
    assert html.attrs["data-theme"] == "dark"
    buttons = _theme_buttons(page)
    assert buttons["Dark"].attrs["aria-pressed"] == "true"
    assert buttons["Light"].attrs["aria-pressed"] == "false"

    client.cookies.set(THEME_COOKIE, "light")
    page = parse(client.get("/healthz/page").text)
    (html,) = page.find_all(tag="html")
    assert html.attrs["data-theme"] == "light"
    buttons = _theme_buttons(page)
    assert buttons["Light"].attrs["aria-pressed"] == "true"
    assert buttons["Dark"].attrs["aria-pressed"] == "false"


def test_theme_cookie_is_never_echoed(make_client):
    # Anything but "light" is the default.
    client = make_client()
    client.cookies.set(THEME_COOKIE, '"><script>')
    text = client.get("/healthz/page").text
    (html,) = parse(text).find_all(tag="html")
    assert html.attrs["data-theme"] == "dark" and '"><script>' not in text


def test_no_emoji_in_shell(make_client):
    page = parse(make_client().get("/").text)
    bar = _top_bar(page)
    assert not PICTOGRAPHS.search(bar.text), bar.text
    names = " ".join(n.name for n in bar.iter() if n.role)
    assert not PICTOGRAPHS.search(names), names


def test_plotly_only_where_charts_are(make_client, tmp_path):
    base = runs_dir(tmp_path)
    finished_run(base, "a")
    finished_run(base, "b")
    client = make_client()
    for url in ("/", "/labs", "/sql", "/methodologies", "/healthz/page"):
        assert "plotly.min.js" not in client.get(url).text, url
    for url in ("/run/a", "/run/a/files", "/compare?run=a&run=b"):
        response = client.get(url)
        assert response.status_code == 200, url
        assert "/static/plotly.min.js" in response.text, url


def test_codemirror_only_on_sql(make_client):
    client = make_client()
    sql = client.get("/sql").text
    for asset in ("codemirror.min.css", "codemirror.min.js", "sql.min.js"):
        assert f"/static/vendor/{asset}" in sql, asset
    # app.css carries the dark overrides of CodeMirror's CSS, so it comes after.
    assert sql.index("/static/vendor/codemirror.min.css") < sql.index("/static/app.css?v=")
    for url in ("/", "/labs", "/healthz/page"):
        text = client.get(url).text
        for asset in ("codemirror.min.css", "codemirror.min.js", "sql.min.js"):
            assert f"/static/vendor/{asset}" not in text, (url, asset)


def test_every_page_loads_the_shell_assets(make_client):
    client = make_client()
    for url in ("/", "/labs", "/sql", "/healthz/page"):
        text = client.get(url).text
        for asset in ("/static/vendor/htmx.min.js", "/static/tokens.css?v=", "/static/app.css?v="):
            assert asset in text, (url, asset)
        assert "/static/app.js?v=" in text, url


def test_shell_regions_present(make_client):
    page = parse(make_client().get("/healthz/page").text)
    toasts = page.by_id("toasts")
    live = page.by_id("live")
    assert toasts is not None and toasts.attrs["aria-live"] == "polite"
    assert live is not None and live.attrs["aria-live"] == "polite"
    # Failures announce assertively (design-language.md#accessibility), apart from #live.
    alert = page.by_id("live-alert")
    assert alert is not None and alert.attrs["role"] == "alert"
    assert "visually-hidden" in alert.attrs["class"].split()
    progress = page.by_id("page-progress")
    assert progress is not None and "hidden" in progress.attrs
