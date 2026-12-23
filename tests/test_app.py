import plotly.graph_objects as go
import pytest
from fabricgym.reporting import (
    DARK_QUALITATIVE_PALETTE,
    DARK_SURFACE,
    FABRICGYM_TEMPLATE,
    QUALITATIVE_PALETTE,
)
from fabricgym.runs import QueryError

from fabricgym_studio.render import WEBGL_THRESHOLD, convert_figure, figure_html

pytestmark = pytest.mark.unit


def test_health_and_layout(make_client):
    client = make_client()
    assert client.get("/healthz").json() == {"ok": True}
    page = client.get("/healthz/page").text
    assert "Test Runs" in page and "SQL" in page
    assert "/static/vendor/htmx.min.js" in page


def test_static_assets_are_served_locally(make_client):
    client = make_client()
    assert client.get("/static/vendor/htmx.min.js").status_code == 200
    plotly_js = client.get("/static/plotly.min.js")
    assert plotly_js.status_code == 200 and len(plotly_js.content) > 1_000_000


def test_static_rejects_traversal_and_missing(make_client):
    client = make_client()
    assert client.get("/static/nope.css").status_code == 404
    assert client.get("/static/%2e%2e/app.py").status_code == 404


def test_large_scatter_becomes_webgl_and_small_stays_svg():
    big = go.Scatter(x=list(range(WEBGL_THRESHOLD + 1)), y=list(range(WEBGL_THRESHOLD + 1)))
    small = go.Scatter(x=[1], y=[1])
    bar = go.Bar(x=[1], y=[1])
    converted = convert_figure(go.Figure([big, small, bar]))
    assert [type(t) for t in converted.data] == [go.Scattergl, go.Scatter, go.Bar]
    assert len(converted.data[0].x) == WEBGL_THRESHOLD + 1
    # figure_html builds from the converted figure and emits no CDN script.
    html = figure_html(go.Figure([big]), "dark")
    assert "cdn.plot.ly" not in html


def test_dashboard_figures_are_dark_but_report_figures_stay_light():
    # A report-themed figure (light template) is re-themed dark at the web seam.
    fig = go.Figure([go.Bar(x=[1], y=[1])], layout={"template": FABRICGYM_TEMPLATE})
    html = figure_html(fig, "dark")
    assert f'"paper_bgcolor":"{DARK_SURFACE}"' in html
    assert '"paper_bgcolor":"#ffffff"' not in html
    # ...without mutating the caller's figure, which a static report may still use.
    assert fig.layout.template.layout.paper_bgcolor == FABRICGYM_TEMPLATE.layout.paper_bgcolor


def test_dashboard_steps_pinned_series_colors_to_the_dark_palette():
    # Grouped series carry QUALITATIVE_PALETTE slots; each maps to the same dark slot.
    fig = go.Figure(
        [
            go.Scatter(x=[1], y=[1], line_color=QUALITATIVE_PALETTE[0]),
            go.Bar(x=[1], y=[1], marker_color=QUALITATIVE_PALETTE[2]),
            go.Scatter(x=[1], y=[1], marker_color="#d62728"),
        ]
    )
    html = figure_html(fig, "dark")
    assert DARK_QUALITATIVE_PALETTE[0] in html and DARK_QUALITATIVE_PALETTE[2] in html
    assert QUALITATIVE_PALETTE[0] not in html and QUALITATIVE_PALETTE[2] not in html
    # A fixed-meaning color outside the palette (a percentile marker) is left alone.
    assert "#d62728" in html
    assert fig.data[0].line.color == QUALITATIVE_PALETTE[0]


def test_light_theme_keeps_the_report_look():
    fig = go.Figure([go.Scatter(x=[1], y=[1], line_color=QUALITATIVE_PALETTE[0])])
    html = figure_html(fig, "light")
    assert f'"paper_bgcolor":"{FABRICGYM_TEMPLATE.layout.paper_bgcolor}"' in html
    assert QUALITATIVE_PALETTE[0] in html and DARK_SURFACE not in html


def test_threshold_is_exclusive():
    at = go.Scatter(x=list(range(WEBGL_THRESHOLD)), y=list(range(WEBGL_THRESHOLD)))
    assert type(convert_figure(go.Figure([at])).data[0]) is go.Scatter


def test_query_error_maps_to_its_status(make_client):
    client = make_client()
    app = client.app

    @app.get("/_boom/{kind}")
    def boom(kind: str):
        raise QueryError("query service is closed", kind)  # type: ignore[arg-type]

    for kind, status in (("refused", 400), ("unavailable", 503), ("timeout", 504)):
        response = client.get(f"/_boom/{kind}")
        assert response.status_code == status
        assert "query service is closed" in response.text


def test_every_query_error_kind_has_a_status():
    from typing import get_args

    from fabricgym.runs import QueryErrorKind

    from fabricgym_studio.errors import QUERY_ERROR_STATUS

    assert set(QUERY_ERROR_STATUS) == set(get_args(QueryErrorKind))


def test_closed_service_is_503_not_500(make_client):
    client = make_client()
    client.app.state.service.close()

    @client.app.get("/_probe")
    def probe():
        client.app.state.service.query("select 1")

    assert client.get("/_probe").status_code == 503


@pytest.mark.parametrize("name", ["tokens.css", "app.css", "app.js"])
def test_own_assets_are_linked_with_their_content_hash(make_client, name):
    # A changed file gets a new URL, so a browser can't keep serving a stale copy.
    import hashlib
    import re
    from pathlib import Path

    client = make_client()
    page = client.get("/").text
    body = (Path(__file__).resolve().parents[1] / "fabricgym_studio" / "static" / name).read_bytes()
    digest = hashlib.sha256(body).hexdigest()[:10]
    assert f"/static/{name}?v={digest}" in page
    assert not re.search(rf'"/static/{re.escape(name)}"', page)
    assert client.get(f"/static/{name}?v={digest}").content == body
