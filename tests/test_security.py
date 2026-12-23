"""Cross-site request refusal and the sandbox on served run HTML
(the table-function limit is in core's runs-workspace design,
https://keysight.github.io/fabricgym/contributing/design/runs-workspace.html#limitations)"""

import pytest
from fabricgym.runs import runs_dir
from fabricgym.testing import finished_run

pytestmark = pytest.mark.unit

SQL = {"sql": "SELECT 1 AS x"}
EVIL = "http://evil.example"


# -- Host allowlist ------------------------------------------------------------


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8787", "127.0.0.1.evil.example"])
def test_foreign_host_is_400(make_client, host):
    response = make_client().get("/healthz", headers={"host": host})
    assert response.status_code == 400


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "127.0.0.1:8787", "localhost", "LOCALHOST:8787", "[::1]", "[::1]:8787"],
)
def test_loopback_hosts_are_admitted(make_client, host):
    assert make_client().get("/healthz", headers={"host": host}).status_code == 200


def test_the_bind_host_is_admitted(make_client):
    client = make_client(host="dash.example")
    assert client.get("/healthz", headers={"host": "dash.example:8787"}).status_code == 200
    assert client.get("/healthz", headers={"host": "other.example"}).status_code == 400


@pytest.mark.parametrize("bind", ["0.0.0.0", "::"])
@pytest.mark.parametrize(
    "host", ["box.lab.example:8787", "box", "10.0.0.7:8787", "[2001:db8::7]:8787", "evil.example"]
)
def test_a_wildcard_bind_admits_any_host_name(make_client, bind, host):
    assert make_client(host=bind).get("/healthz", headers={"host": host}).status_code == 200


def test_a_wildcard_bind_still_refuses_a_malformed_host(make_client):
    response = make_client(host="0.0.0.0").get("/healthz", headers={"host": "box:http"})
    assert response.status_code == 400


def test_a_wildcard_bind_still_refuses_foreign_origin_queries(make_client):
    client = make_client(host="0.0.0.0")
    response = client.post(
        "/api/query", json=SQL, headers={"host": "box.lab.example:8787", "origin": EVIL}
    )
    assert response.status_code == 403


def test_testserver_is_admitted_only_when_asked_for():
    from fabricgym_studio.security import allowed_hosts

    assert "testserver" not in allowed_hosts("127.0.0.1")
    assert "testserver" in allowed_hosts("127.0.0.1", extra=("testserver",))
    assert {"127.0.0.1", "localhost", "::1"} <= allowed_hosts("127.0.0.1")
    assert "dash.example" in allowed_hosts("dash.example")


# -- Origin and Sec-Fetch-Site on query-running requests -----------------------


def test_foreign_origin_api_query_is_json_403(make_client):
    response = make_client().post("/api/query", json=SQL, headers={"origin": EVIL})
    assert response.status_code == 403
    assert response.headers["content-type"].startswith("application/json")
    assert "detail" in response.json()


def test_foreign_origin_sql_result_form_is_an_html_403(make_client):
    response = make_client().post(
        "/partials/sql-result", data={"sql": "SELECT 1"}, headers={"origin": EVIL}
    )
    assert response.status_code == 403
    assert response.headers["content-type"].startswith("text/html")
    assert "<td>1</td>" not in response.text


@pytest.mark.parametrize("origin", ["null", "http://testserver:9999", "https://testserver"])
def test_opaque_or_other_port_origins_are_refused(make_client, origin):
    response = make_client().post("/api/query", json=SQL, headers={"origin": origin})
    assert response.status_code == 403


def test_csv_get_with_a_foreign_origin_is_refused(make_client):
    response = make_client().get(
        "/api/query.csv", params={"sql": "SELECT 1"}, headers={"origin": EVIL}
    )
    assert response.status_code == 403 and "detail" in response.json()


@pytest.mark.parametrize(
    "path,kwargs",
    [
        ("/api/query", {"json": SQL}),
        ("/partials/sql-result", {"data": {"sql": "SELECT 1"}}),
    ],
)
def test_cross_site_fetch_metadata_without_origin_is_refused(make_client, path, kwargs):
    response = make_client().post(path, headers={"sec-fetch-site": "cross-site"}, **kwargs)
    assert response.status_code == 403


def test_cross_site_fetch_metadata_on_the_csv_get_is_refused(make_client):
    response = make_client().get(
        "/api/query.csv", params={"sql": "SELECT 1"}, headers={"sec-fetch-site": "cross-site"}
    )
    assert response.status_code == 403


def test_same_origin_requests_still_run(make_client):
    client = make_client()
    same = {"origin": "http://testserver", "sec-fetch-site": "same-origin"}
    assert client.post("/api/query", json=SQL, headers=same).json()["rows"] == [[1]]
    page = client.post("/partials/sql-result", data={"sql": "SELECT 1"}, headers=same)
    assert page.status_code == 200 and "<td>1</td>" in page.text
    csv = client.get("/api/query.csv", params={"sql": "SELECT 1 AS x"}, headers=same)
    assert csv.status_code == 200 and csv.text.splitlines() == ['"x"', "1"]


def test_requests_without_origin_still_run(make_client):
    client = make_client()
    assert client.post("/api/query", json=SQL).json()["rows"] == [[1]]
    assert "<td>1</td>" in client.post("/partials/sql-result", data={"sql": "SELECT 1"}).text
    assert client.get("/api/query.csv", params={"sql": "SELECT 1"}).status_code == 200


def test_page_gets_are_not_origin_checked(make_client):
    # Navigation and htmx GETs other than the CSV run no user SQL.
    assert make_client().get("/healthz", headers={"origin": EVIL}).status_code == 200


# -- Content-Type on /api/query ------------------------------------------------


@pytest.mark.parametrize(
    "content_type", ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data"]
)
def test_non_json_content_type_is_json_415(make_client, content_type):
    response = make_client().post(
        "/api/query", content=b'{"sql": "SELECT 1"}', headers={"content-type": content_type}
    )
    assert response.status_code == 415
    assert response.headers["content-type"].startswith("application/json")
    assert "detail" in response.json()


def test_missing_content_type_is_415(make_client):
    response = make_client().post("/api/query", content=b'{"sql": "SELECT 1"}')
    assert response.status_code == 415


def test_json_with_a_charset_is_accepted(make_client):
    response = make_client().post(
        "/api/query",
        content=b'{"sql": "SELECT 1"}',
        headers={"content-type": "application/json; charset=utf-8"},
    )
    assert response.status_code == 200 and response.json()["rows"] == [[1]]


# -- served run and report files run sandboxed ---------------------------------

SANDBOX = "sandbox allow-scripts"


def test_run_files_are_served_sandboxed(make_client, tmp_path):
    runs = runs_dir(tmp_path)
    run = finished_run(runs, "r")
    (run / "evil.html").write_text("<script>fetch('/api/query')</script>")
    response = make_client().get("/run/r/file/evil.html")
    assert response.status_code == 200
    assert response.headers["content-security-policy"] == SANDBOX
    assert response.headers["x-content-type-options"] == "nosniff"


def test_report_files_are_served_sandboxed(make_client, tmp_path):
    runs = runs_dir(tmp_path)
    finished_run(runs, "r")
    reports = tmp_path / "reports" / "r"
    reports.mkdir(parents=True)
    (reports / "report.html").write_text("<p>report</p>")
    response = make_client().get("/run/r/report/report.html")
    assert response.status_code == 200 and "report" in response.text
    assert response.headers["content-security-policy"] == SANDBOX
    assert response.headers["x-content-type-options"] == "nosniff"


def test_a_missing_run_file_still_404s(make_client, tmp_path):
    finished_run(runs_dir(tmp_path), "r")
    assert make_client().get("/run/r/file/nope.html").status_code == 404
