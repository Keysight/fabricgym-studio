"""Data problems on page routes render HTML with their status, never bare text
or raw JSON. The JSON API keeps JSON."""

import pytest
from fabricgym.runs import QueryError, runs_dir
from fabricgym.testing import finished_run
from starlette.exceptions import HTTPException

from tests.a11y import ancestors, parse

pytestmark = pytest.mark.unit


def _is_page(response) -> bool:
    return response.headers["content-type"].startswith("text/html") and (
        "<!doctype html>" in response.text
    )


def _is_fragment(response) -> bool:
    return response.headers["content-type"].startswith("text/html") and (
        "<!doctype html>" not in response.text
    )


# -- (a) the Timeseries tab over an unreadable timeseries.parquet ---------------


@pytest.mark.parametrize("params", [{}, {"metric": "m"}])
def test_unreadable_timeseries_is_an_error_card_in_a_200_tab(make_client, tmp_path, params):
    run = finished_run(runs_dir(tmp_path), "r")
    (run / "timeseries.parquet").write_bytes(b"PAR1garbagePAR1")
    response = make_client().get("/run/r/timeseries", params=params)
    assert response.status_code == 200 and _is_page(response)
    (alert,) = parse(response.text).find(tag="main").find_all(role="alert")
    assert alert.text.startswith("Timeseries could not be read")
    assert alert.find_all(tag="pre")  # the failure, verbatim, in a well


# -- (b) QueryError on page routes ---------------------------------------------


def test_query_error_on_a_page_is_an_html_page_with_its_status(make_client):
    client = make_client()
    client.app.state.service.close()
    for path in ("/", "/sql"):
        response = client.get(path)
        assert response.status_code == 503 and _is_page(response), path
        page = parse(response.text)
        (h1,) = page.find_all(tag="h1")
        (alert,) = page.find(tag="main").find_all(role="alert")
        assert alert.text.startswith(f"503 {h1.text}")
        assert "query service is closed" in alert.find(tag="pre").text


def test_query_error_on_a_partial_is_an_html_fragment(make_client):
    client = make_client()
    client.app.state.service.close()
    response = client.get("/partials/runs")
    assert response.status_code == 503 and _is_fragment(response)
    (alert,) = parse(response.text).find_all(role="alert")
    assert "query service is closed" in alert.text


def test_query_error_on_the_api_stays_json(make_client):
    client = make_client()

    @client.app.get("/api/_boom")
    def boom():
        raise QueryError("boom <b>", "refused")

    response = client.get("/api/_boom")
    assert response.status_code == 400 and response.json() == {"detail": "boom <b>"}


def test_query_error_text_is_escaped_on_pages(make_client):
    client = make_client()

    @client.app.get("/_boom")
    def boom():
        raise QueryError("boom <b>x</b>", "refused")

    response = client.get("/_boom")
    assert response.status_code == 400 and _is_page(response)
    assert "boom &lt;b&gt;x&lt;/b&gt;" in response.text and "<b>x</b>" not in response.text


# -- (c) HTTPException on page routes ------------------------------------------


def test_compare_of_bare_runs_is_not_an_error(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "a")
    finished_run(runs_dir(tmp_path), "b")
    response = make_client().get("/compare/auto?runs=a,b", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/compare/reports?runs=a,b"


def test_page_4xx_is_html_and_api_4xx_stays_json(make_client):
    client = make_client()
    page = client.get("/compare/gpu?runs=a")
    assert page.status_code == 400 and _is_page(page)
    assert "pick two or more runs" in page.text
    api = client.post("/api/query", json={"sql": "INSERT INTO t VALUES (1)"})
    assert api.status_code == 400 and "detail" in api.json()


def test_partial_404_is_a_fragment(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r")
    response = make_client().get("/partials/panel/nope?runs=r")
    assert response.status_code == 404 and _is_fragment(response)
    assert "nope" in response.text


def test_bad_query_parameter_on_a_partial_is_an_html_422(make_client):
    response = make_client().get("/partials/runs?page=abc")
    assert response.status_code == 422 and _is_fragment(response)


def test_htmx_swaps_error_fragments_into_place(make_client):
    # By default htmx drops 4xx/5xx bodies, so an error card would never show.
    page = make_client().get("/healthz/page").text
    assert 'name="htmx-config"' in page and "[45].." in page


# -- (d) out-of-range pages ----------------------------------------------------


@pytest.mark.parametrize("page", [-1, -1000, 99, 2**40])
def test_runs_page_number_is_clamped(make_client, tmp_path, page):
    finished_run(runs_dir(tmp_path), "r")
    response = make_client().get(f"/partials/runs?page={page}")
    assert response.status_code == 200
    assert "Page 1 of 1" in response.text and 'href="/run/r"' in response.text


@pytest.mark.parametrize("page", [-1, 99])
def test_sql_result_page_number_is_clamped(make_client, page):
    response = make_client().post(
        "/partials/sql-result", data={"sql": "SELECT 1 AS x", "page": str(page)}
    )
    assert response.status_code == 200 and "Page 1 of 1" in response.text


# -- (e) the error pages' shape (ui-refinement.md#results, "Errors") -----------


def _error_page(make_client, case):
    client = make_client()
    if case == "closed":
        client.app.state.service.close()
        return client.get("/")

    @client.app.get("/_broken")
    def broken():
        raise HTTPException(500, "it broke")

    return client.get(
        {"404": "/no/such/page", "400": "/compare/gpu?runs=a", "500": "/_broken"}[case]
    )


@pytest.mark.parametrize(
    ("case", "status"), [("404", 404), ("400", 400), ("500", 500), ("closed", 503)]
)
def test_an_error_page_is_a_header_and_one_banner_with_the_way_back(make_client, case, status):
    response = _error_page(make_client, case)
    assert response.status_code == status and _is_page(response)
    main = parse(response.text).find(tag="main")
    (header,) = [n for n in main.find_all(tag="header") if n.find_all(tag="h1")]
    assert "page-header" in header.attrs["class"].split()
    (banner,) = [n for n in main.iter() if "banner" in n.attrs.get("class", "").split()]
    assert "banner-danger" in banner.attrs["class"].split() and banner.role == "alert"
    (back,) = main.find_all(role="link", name="Back to Test Runs")
    assert back.attrs["href"] == "/" and "btn" in back.attrs["class"].split()
    assert banner in ancestors(back)
    loose = [
        p
        for p in main.find_all(tag="p")
        if banner not in ancestors(p) and header not in ancestors(p)
    ]
    assert not loose, [p.text for p in loose]
    if case == "500":  # error.html: the status and its phrase, then the detail in a well
        assert header.find(tag="h1").text == "Internal Server Error"
        (title,) = [n for n in banner.iter() if "banner-title" in n.attrs.get("class", "").split()]
        assert title.text == "500 Internal Server Error"
        (well,) = banner.find_all(tag="pre")
        assert well.text == "it broke"
