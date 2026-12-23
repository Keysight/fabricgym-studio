"""The file page: the editor, drafts beside the file, and Save gated on the schema."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from fabricgym_studio.lab.drafts import draft_path, file_sha, write_draft
from fabricgym_studio.lab_routes import lab_context
from tests.a11y import parse
from tests.lab import test_lab_page as page_tests
from tests.lab.conftest import FIXTURES
from tests.lab.test_lab_page import FAKE, PIPELINE, new_lab, rel

# the lab page's fixture, registered here under its own name (workspace is conftest's)
desc = page_tests.desc

SITE_OK = "site: s1\n"
SITE_BAD = "site: s1\nssh_host: [1]\n"
CREDENTIALS = "credentials:\n  c1:\n    method: password\n    username: u\n    password: hunter2\n"


def files_of(_client, workspace, desc, files=None, name="lab1"):
    """A lab holding ``files`` (default: one pipeline, with a valid site); returns
    (lab id, the fabric directory)."""
    lab_id, root = new_lab(
        workspace, desc, files or {**PIPELINE, "site:site=s1": SITE_OK}, name=name
    )
    return lab_id, root / desc.lab_dir_subdir


def url(lab_id: str, path: str, route: str = "file") -> str:
    return f"/labs/{lab_id}/{route}?path={quote(path, safe='/')}"


def data_of(page: str) -> dict:
    """The JSON block the page hands the editor."""
    m = re.search(r'<script type="application/json" id="file-data">(.*?)</script>', page, re.S)
    assert m, "no file-data block"
    return json.loads(m.group(1))


@pytest.fixture
def client(make_client, workspace):
    return make_client(lab_command=FAKE)


def site_rel(desc) -> str:
    return rel(desc, "site", site="s1")


def test_authored_file_opens_editable(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    path = site_rel(desc)
    response = client.get(url(lab_id, path))
    assert response.status_code == 200
    data = data_of(response.text)
    assert data["readOnly"] is False
    assert data["text"] == SITE_OK
    assert data["baseSha"] == file_sha(fabric / path)
    assert data["draft"] is None
    assert data["schema"]["properties"]["site"]  # the site schema
    doc = parse(response.text)
    save = doc.find(role="button", name="Save")
    # Off until the text differs, but focusable: aria-disabled, never disabled.
    assert save.attrs["id"] == "file-save" and save.attrs.get("aria-disabled") == "true"
    assert "disabled" not in save.attrs
    title = doc.find(role="heading", name=path)
    assert title.tag == "h1"
    assert title.parent.find_all(text="Site")  # the file, its kind beside it
    crumbs = doc.find(role="navigation", name="Breadcrumb")
    assert [a.name for a in crumbs.find_all(role="link")] == ["Labs", "lab1"]
    # The conflict notice waits hidden, and its Overwrite is the danger variant.
    conflict = doc.by_id("file-conflict")
    assert "hidden" in conflict.attrs and conflict.role == "status"
    assert conflict.find(role="button", name="Overwrite").attrs["id"] == "conflict-overwrite"
    assert conflict.find(role="button", name="Reload").attrs["id"] == "conflict-reload"
    # Linked with its content hash, so a browser holding an older bundle fetches the new one.
    for name in ("editor.js", "editor.css"):
        body = (FIXTURES.parents[2] / "fabricgym_studio/static/vendor/editor" / name).read_bytes()
        digest = hashlib.sha256(body).hexdigest()[:10]
        assert f"/static/vendor/editor/{name}?v={digest}" in response.text
        assert f'"/static/vendor/editor/{name}"' not in response.text


def test_generated_file_opens_read_only(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc)
    path = rel(desc, "bound-topology", fabric="clos", site="s1")
    response = client.get(url(lab_id, path))
    assert response.status_code == 200
    data = data_of(response.text)
    assert data["readOnly"] is True
    doc = parse(response.text)
    assert doc.find_all(role="button", name="Save") == []
    assert "generated" in doc.by_id("file-read-only").text
    assert doc.by_id("file-read-only").role == "status"  # a banner
    # the server refuses too, whatever the page offers
    form = {"path": path, "text": "x: 1\n"}
    assert client.post(f"/labs/{lab_id}/draft", data=form).status_code == 403
    assert client.post(f"/labs/{lab_id}/save", data={**form, "base_sha": ""}).status_code == 403


def test_draft_banner_when_draft_exists(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    path = site_rel(desc)
    assert "draft-banner" not in client.get(url(lab_id, path)).text
    write_draft(fabric / path, "site: s2\n")
    response = client.get(url(lab_id, path))
    banner = parse(response.text).by_id("draft-banner")
    assert banner.role == "status"
    assert "A draft from an earlier edit sits beside this file" in banner.text
    assert banner.find(role="button", name="Restore").attrs["id"] == "draft-restore"
    assert banner.find(role="button", name="Discard").attrs["id"] == "draft-discard"
    data = data_of(response.text)
    assert data["draft"] == "site: s2\n"
    assert data["text"] == SITE_OK  # the editor opens on the file; Restore loads the draft


def test_draft_post_writes_beside_file(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    path = site_rel(desc)
    response = client.post(f"/labs/{lab_id}/draft", data={"path": path, "text": "site: s9\n"})
    assert response.status_code == 200
    assert draft_path(fabric / path).read_text() == "site: s9\n"
    assert (fabric / path).read_text() == SITE_OK
    # text equal to the file is no draft at all
    response = client.post(f"/labs/{lab_id}/draft", data={"path": path, "text": SITE_OK})
    assert response.status_code == 200
    assert not draft_path(fabric / path).exists()
    # discard removes a draft
    client.post(f"/labs/{lab_id}/draft", data={"path": path, "text": "site: s9\n"})
    assert draft_path(fabric / path).exists()
    assert client.post(f"/labs/{lab_id}/draft/discard", data={"path": path}).status_code == 200
    assert not draft_path(fabric / path).exists()


def test_save_invalid_is_422_and_file_untouched(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    path = site_rel(desc)
    sha = file_sha(fabric / path)
    response = client.post(
        f"/labs/{lab_id}/save", data={"path": path, "text": SITE_BAD, "base_sha": sha}
    )
    assert response.status_code == 422
    issues = response.json()["issues"]
    assert issues and issues[0]["message"] and issues[0]["line"] == 2
    assert (fabric / path).read_text() == SITE_OK


def test_validate_returns_issues(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc)
    path = site_rel(desc)
    bad = client.post(f"/labs/{lab_id}/validate", data={"path": path, "text": SITE_BAD})
    assert bad.status_code == 200 and bad.json()["issues"][0]["line"] == 2
    good = client.post(f"/labs/{lab_id}/validate", data={"path": path, "text": SITE_OK})
    assert good.json() == {"issues": []}


def test_save_conflict_is_409_with_disk_text(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    path = site_rel(desc)
    sha = file_sha(fabric / path)
    (fabric / path).write_text("site: s1\nssh_host: elsewhere\n")  # edited by hand meanwhile
    form = {"path": path, "text": "site: s7\n", "base_sha": sha}
    response = client.post(f"/labs/{lab_id}/save", data=form)
    assert response.status_code == 409
    body = response.json()
    assert body["disk_text"] == "site: s1\nssh_host: elsewhere\n"
    assert body["sha"] == file_sha(fabric / path)
    assert (fabric / path).read_text() == body["disk_text"]
    # Overwrite re-posts with the sha the 409 gave
    again = client.post(f"/labs/{lab_id}/save", data={**form, "base_sha": body["sha"]})
    assert again.status_code == 200
    assert (fabric / path).read_text() == "site: s7\n"


def test_save_valid_writes_and_removes_draft(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    path = site_rel(desc)
    new = "site: s1\nssh_host: example.test\n"
    client.post(f"/labs/{lab_id}/draft", data={"path": path, "text": new})
    assert draft_path(fabric / path).exists()
    sha = file_sha(fabric / path)
    response = client.post(
        f"/labs/{lab_id}/save", data={"path": path, "text": new, "base_sha": sha}
    )
    assert response.status_code == 200
    assert (fabric / path).read_text() == new
    assert not draft_path(fabric / path).exists()
    assert response.json()["sha"] == file_sha(fabric / path)


def test_secrets_passed_to_editor(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc)
    path = rel(desc, "credentials", name="c1")
    data = data_of(client.get(url(lab_id, path)).text)
    assert data["secrets"] == ["credentials/*/password", "credentials/*/passphrase"]
    other = data_of(client.get(url(lab_id, site_rel(desc))).text)
    assert other["secrets"] == []


def test_masking_is_not_access_control_note(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc, {**PIPELINE, "credentials:name=c1": CREDENTIALS})
    page = client.get(url(lab_id, rel(desc, "credentials", name="c1"))).text
    assert "hidden on screen only" in page


def test_shipped_note_on_workspace_shipped_file(client, workspace, desc):
    shipped = "fabric/profiles/sonic-leaf.yaml"
    assert shipped in desc.shipped
    target = workspace / shipped
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("name: sonic-leaf\n")
    (workspace / "fabric/profiles/mine.yaml").write_text("name: mine\n")
    (workspace_lab_id,) = (lab.id for lab in client_labs(client) if lab.is_workspace)
    page = client.get(url(workspace_lab_id, "profiles/sonic-leaf.yaml"))
    assert page.status_code == 200
    assert "Setup shipped this file" in page.text
    assert "keeps your modified copy" in page.text
    mine = client.get(url(workspace_lab_id, "profiles/mine.yaml"))
    assert "Setup shipped this file" not in mine.text


def client_labs(client):
    ctx = lab_context(SimpleNamespace(app=client.app))
    return ctx.labs


def test_path_outside_lab_is_404(client, workspace, desc, tmp_path):
    lab_id, _ = files_of(client, workspace, desc)
    secret = tmp_path / "outside.yaml"
    secret.write_text("a: 1\n")
    for path in ("../../outside.yaml", str(secret), "/etc/hosts", "../../../outside.yaml", ""):
        assert client.get(url(lab_id, path)).status_code == 404, path
        form = {"path": path, "text": "a: 2\n", "base_sha": file_sha(secret)}
        for route in ("draft", "validate", "save", "draft/discard"):
            assert client.post(f"/labs/{lab_id}/{route}", data=form).status_code in (403, 404)
    assert secret.read_text() == "a: 1\n"
    assert not draft_path(secret).exists()
    assert client.get(url("nosuchlab", site_rel(desc))).status_code == 404
    assert client.get(url(lab_id, "specs/nosuch.yaml")).status_code == 404


def test_other_labs_file_is_404_under_this_lab(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc)
    _, other_fabric = files_of(client, workspace, desc, name="lab2")
    escape = "../../lab2/" + desc.lab_dir_subdir + "/" + site_rel(desc)
    assert client.get(url(lab_id, escape)).status_code == 404
    assert client.get(url(lab_id, str(other_fabric / site_rel(desc)))).status_code == 404


def test_symlink_out_of_lab_is_not_read_or_written(client, workspace, desc, tmp_path):
    lab_id, fabric = files_of(client, workspace, desc)
    outside = tmp_path / "elsewhere.yaml"
    outside.write_text("site: s1\n")
    link = fabric / "profiles" / "link.yaml"
    link.parent.mkdir(exist_ok=True)
    link.symlink_to(outside)
    assert client.get(url(lab_id, "profiles/link.yaml")).status_code == 404
    form = {"path": "profiles/link.yaml", "text": "site: s2\n", "base_sha": file_sha(outside)}
    assert client.post(f"/labs/{lab_id}/save", data=form).status_code in (403, 404)
    assert client.post(f"/labs/{lab_id}/draft", data=form).status_code in (403, 404)
    assert outside.read_text() == "site: s1\n"
    assert not draft_path(outside).exists()


def test_installation_file_editable(client, workspace, desc):
    labs = workspace / "config" / "labs.yaml"
    labs.write_text("lab_dirs: []\n")
    response = client.get(url("installation", "config/labs.yaml"))
    assert response.status_code == 200
    data = data_of(response.text)
    assert data["readOnly"] is False
    assert data["baseSha"] == file_sha(labs)
    assert data["schema"] is not None
    form = {"path": "config/labs.yaml", "text": "lab_dirs: [1]\n", "base_sha": data["baseSha"]}
    assert client.post("/labs/installation/save", data=form).status_code == 422
    assert labs.read_text() == "lab_dirs: []\n"
    form["text"] = "lab_dirs: []\n# kept\n"
    assert client.post("/labs/installation/save", data=form).status_code == 200
    assert labs.read_text() == "lab_dirs: []\n# kept\n"


def test_installation_file_not_created_yet_opens_empty(client, workspace, desc):
    local = workspace / "config" / "fabricgym.local.yaml"
    assert not local.exists()
    response = client.get(url("installation", "config/fabricgym.local.yaml"))
    assert response.status_code == 200
    data = data_of(response.text)
    assert data["text"] == "" and data["baseSha"] == "" and data["readOnly"] is False
    form = {"path": "config/fabricgym.local.yaml", "text": "{}\n", "base_sha": ""}
    assert client.post("/labs/installation/save", data=form).status_code == 200
    assert local.read_text() == "{}\n"


def test_non_loopback_bind_is_read_only_and_writes_refused(make_client, workspace, desc):
    client = make_client(host="0.0.0.0", lab_command=FAKE)
    lab_id, fabric = files_of(client, workspace, desc)
    path = site_rel(desc)
    response = client.get(url(lab_id, path))
    assert data_of(response.text)["readOnly"] is True
    assert parse(response.text).find_all(role="button", name="Save") == []
    sha = file_sha(fabric / path)
    for route in ("draft", "validate", "save", "draft/discard"):
        form = {"path": path, "text": "site: s2\n", "base_sha": sha}
        assert client.post(f"/labs/{lab_id}/{route}", data=form).status_code == 403, route
    assert (fabric / path).read_text() == SITE_OK
    assert not draft_path(fabric / path).exists()


def test_config_template_is_plain_text_without_yaml_checks(client, workspace, desc):
    template = rel(desc, "config-template", name="r1")
    lab_id, fabric = files_of(
        client, workspace, desc, {"config-template:name=r1": "hostname {{ x }}\n"}
    )
    data = data_of(client.get(url(lab_id, template)).text)
    assert data["schema"] is None
    text = "router bgp {{ asn }}: [not yaml\n"
    form = {"path": template, "text": text, "base_sha": data["baseSha"]}
    assert client.post(f"/labs/{lab_id}/validate", data=form).json() == {"issues": []}
    assert client.post(f"/labs/{lab_id}/save", data=form).status_code == 200
    assert (fabric / template).read_text() == text


def test_binary_file_goes_to_the_file_viewer(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    blob = fabric / "specs" / "blob.bin"
    blob.write_bytes(b"\x00\x01\x02\xff" * 10)
    response = client.get(url(lab_id, "specs/blob.bin"))
    assert response.status_code == 200
    assert 'id="file-data"' not in response.text
    assert "not shown inline" in response.text


def plugin_hook(path: Path, **kw):
    def hook(site_path, block):
        return {
            "format": 1,
            "files": [
                {
                    "path": str(path),
                    "kind": "good-notes",
                    "label": "Notes",
                    "origin": kw.get("origin", "authored"),
                    "schema": {"type": "object", "required": ["note"]},
                }
            ],
            "block_schema": {"type": "object", "properties": {"knob": {"type": "integer"}}},
        }

    return hook


def hooked(monkeypatch, hook):
    monkeypatch.setattr(
        "fabricgym_studio.lab_page_routes.discover_hooks", lambda: ({"good": hook}, [])
    )


def test_site_schema_merges_plugin_block_schemas(make_client, workspace, desc, monkeypatch):
    lab_id, fabric = files_of(
        None, workspace, desc, {**PIPELINE, "site:site=s1": "site: s1\nplugins:\n  good: {}\n"}
    )
    notes = fabric / "plugin-notes.yaml"
    notes.write_text("note: hi\n")
    hooked(monkeypatch, plugin_hook(notes))
    client = make_client(lab_command=FAKE)
    data = data_of(client.get(url(lab_id, site_rel(desc))).text)
    assert data["schema"]["properties"]["plugins"]["properties"]["good"]["properties"]["knob"]
    bad = "site: s1\nplugins:\n  good:\n    knob: many\n"
    form = {"path": site_rel(desc), "text": bad}
    assert client.post(f"/labs/{lab_id}/validate", data=form).json()["issues"]


def test_plugin_file_inside_lab_edits_with_its_own_schema(
    make_client, workspace, desc, monkeypatch
):
    lab_id, fabric = files_of(
        None, workspace, desc, {**PIPELINE, "site:site=s1": "site: s1\nplugins:\n  good: {}\n"}
    )
    notes = fabric / "plugin-notes.yaml"
    notes.write_text("note: hi\n")
    hooked(monkeypatch, plugin_hook(notes))
    client = make_client(lab_command=FAKE)
    page = client.get(url(lab_id, "plugin-notes.yaml"))
    data = data_of(page.text)
    assert data["readOnly"] is False and data["schema"]["required"] == ["note"]
    sha = file_sha(notes)
    bad = {"path": "plugin-notes.yaml", "text": "other: 1\n", "base_sha": sha}
    assert client.post(f"/labs/{lab_id}/save", data=bad).status_code == 422
    good = {**bad, "text": "note: bye\n"}
    assert client.post(f"/labs/{lab_id}/save", data=good).status_code == 200
    assert notes.read_text() == "note: bye\n"


def test_plugin_file_outside_lab_is_read_only(make_client, workspace, desc, monkeypatch, tmp_path):
    lab_id, _ = files_of(
        None, workspace, desc, {**PIPELINE, "site:site=s1": "site: s1\nplugins:\n  good: {}\n"}
    )
    notes = tmp_path / "elsewhere" / "plugin-notes.yaml"
    notes.parent.mkdir()
    notes.write_text("note: hi\n")
    hooked(monkeypatch, plugin_hook(notes))
    client = make_client(lab_command=FAKE)
    page = client.get(url(lab_id, str(notes)))
    assert page.status_code == 200 and data_of(page.text)["readOnly"] is True
    form = {"path": str(notes), "text": "note: x\n", "base_sha": file_sha(notes)}
    assert client.post(f"/labs/{lab_id}/save", data=form).status_code == 403
    assert client.post(f"/labs/{lab_id}/draft", data=form).status_code == 403
    assert notes.read_text() == "note: hi\n"
    assert not draft_path(notes).exists()


def test_editor_value_is_escaped(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    path = site_rel(desc)
    evil = "site: s1\n# </script><script>alert(1)</script>\n"
    (fabric / path).write_text(evil)
    page = client.get(url(lab_id, path)).text
    assert "<script>alert(1)" not in page
    assert data_of(page)["text"] == evil


# --- fixes from review ------------------------------------------------------------------------


def test_installation_id_serves_only_installation_files(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    site = fabric / site_rel(desc)
    ws_site = workspace / desc.lab_dir_subdir / site_rel(desc)
    ws_site.parent.mkdir(parents=True, exist_ok=True)
    ws_site.write_text(SITE_OK)
    for target in (site, ws_site):
        rel_path = os.path.relpath(target, workspace)
        form = {"path": rel_path, "text": SITE_BAD, "base_sha": file_sha(target)}
        assert client.get(url("installation", rel_path)).status_code == 404, rel_path
        for route in ("draft", "validate", "save", "draft/discard"):
            status = client.post(f"/labs/installation/{route}", data=form).status_code
            assert status == 404, (rel_path, route)
        assert target.read_text() == SITE_OK
        assert not draft_path(target).exists()


def test_conflict_disk_text_hides_secret_values(client, workspace, desc):
    lab_id, fabric = files_of(
        client, workspace, desc, {**PIPELINE, "credentials:name=c1": CREDENTIALS}
    )
    path = rel(desc, "credentials", name="c1")
    sha = file_sha(fabric / path)
    (fabric / path).write_text(CREDENTIALS.replace("username: u", "username: other"))
    form = {"path": path, "text": CREDENTIALS, "base_sha": sha}
    body = client.post(f"/labs/{lab_id}/save", data=form).json()
    assert "hunter2" not in body["disk_text"]
    assert "username: other" in body["disk_text"]  # only the secret is cut
    assert len(body["disk_text"]) == len(CREDENTIALS.replace("username: u", "username: other"))
    # a file that does not parse cannot be masked, so it is not shown
    (fabric / path).write_text("credentials: [hunter2\n")
    sha = file_sha(fabric / path)
    body = client.post(f"/labs/{lab_id}/save", data={**form, "base_sha": ""}).json()
    assert "hunter2" not in body["disk_text"] and sha == body["sha"]


def test_issue_messages_do_not_quote_secret_values(client, workspace, desc):
    lab_id, fabric = files_of(
        client, workspace, desc, {**PIPELINE, "credentials:name=c1": CREDENTIALS}
    )
    path = rel(desc, "credentials", name="c1")
    bad = "credentials:\n  c1:\n    method: password\n    username: u\n    password: 98765\n"
    checked = client.post(f"/labs/{lab_id}/validate", data={"path": path, "text": bad})
    assert checked.json()["issues"] and "98765" not in checked.text
    saved = client.post(
        f"/labs/{lab_id}/save",
        data={"path": path, "text": bad, "base_sha": file_sha(fabric / path)},
    )
    assert saved.status_code == 422 and "98765" not in saved.text
    # a value that is not a secret keeps the full message
    other = client.post(
        f"/labs/{lab_id}/validate",
        data={"path": site_rel(desc), "text": "site: s1\nssh_host: [12345]\n"},
    )
    assert "12345" in other.text


def test_draft_files_and_viewer_files_are_never_written(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    path = site_rel(desc)
    client.post(f"/labs/{lab_id}/draft", data={"path": path, "text": "site: s9\n"})
    draft_rel = f"sites/.{Path(path).name}.studio-draft"
    assert (fabric / draft_rel).exists()
    form = {"path": draft_rel, "text": "site: s5\n", "base_sha": file_sha(fabric / draft_rel)}
    for route in ("draft", "save", "draft/discard", "validate"):
        assert client.post(f"/labs/{lab_id}/{route}", data=form).status_code in (403, 404), route
    assert (fabric / draft_rel).read_text() == "site: s9\n"
    assert sorted(p.name for p in (fabric / "sites").iterdir() if "studio-draft" in p.name) == [
        Path(draft_rel).name
    ]
    assert (fabric / path).read_text() == SITE_OK


def test_file_with_a_schema_that_is_not_yaml_or_json_is_not_edited(make_client, workspace, desc):
    from tests.lab.conftest import install_description

    def give_template_a_schema(raw):
        for kind in raw["kinds"]:
            if kind["kind"] == "config-template":
                kind["schema"] = "fabric/schemas/site.json"

    install_description(workspace, give_template_a_schema)
    client = make_client(lab_command=FAKE)
    template = rel(desc, "config-template", name="r1")
    lab_id, fabric = files_of(client, workspace, desc, {"config-template:name=r1": "hostname x\n"})
    page = client.get(url(lab_id, template))
    assert page.status_code == 200 and 'id="file-data"' not in page.text
    form = {"path": template, "text": "other\n", "base_sha": file_sha(fabric / template)}
    assert client.post(f"/labs/{lab_id}/save", data=form).status_code == 403
    assert (fabric / template).read_text() == "hostname x\n"


def test_hooks_run_once_for_an_edit_burst(make_client, workspace, desc, monkeypatch):
    lab_id, fabric = files_of(
        None, workspace, desc, {**PIPELINE, "site:site=s1": "site: s1\nplugins:\n  good: {}\n"}
    )
    notes = fabric / "plugin-notes.yaml"
    notes.write_text("note: hi\n")
    calls = []
    inner = plugin_hook(notes)

    def counting(site_path, block):
        calls.append(site_path)
        return inner(site_path, block)

    hooked(monkeypatch, counting)
    client = make_client(lab_command=FAKE)
    path = site_rel(desc)
    text = "site: s1\nplugins:\n  good: {}\n# x\n"
    client.get(url(lab_id, path))
    client.post(f"/labs/{lab_id}/draft", data={"path": path, "text": text})
    client.post(f"/labs/{lab_id}/validate", data={"path": path, "text": text})
    assert len(calls) == 1
    (fabric / path).write_text(text + "# changed on disk\n")  # a changed site file asks again
    client.get(url(lab_id, path))
    assert len(calls) == 2


def test_secret_files_are_refused_off_loopback(make_client, workspace, desc):
    client = make_client(host="0.0.0.0", lab_command=FAKE)
    lab_id, _ = files_of(client, workspace, desc, {**PIPELINE, "credentials:name=c1": CREDENTIALS})
    path = rel(desc, "credentials", name="c1")
    for route in ("file", "raw"):
        response = client.get(url(lab_id, path, route))
        assert response.status_code == 403, route
        assert "hunter2" not in response.text, route
        assert "clear text" in response.text, route
    # a file without secret fields is still served
    assert client.get(url(lab_id, site_rel(desc))).status_code == 200
    assert client.get(url(lab_id, site_rel(desc), "raw")).status_code == 200


def test_secret_files_are_served_on_loopback(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc, {**PIPELINE, "credentials:name=c1": CREDENTIALS})
    path = rel(desc, "credentials", name="c1")
    assert client.get(url(lab_id, path)).status_code == 200
    assert client.get(url(lab_id, path, "raw")).text == CREDENTIALS


# -- checking and saving (ui-refinement.md#other-waits) ---------------------------------


def _icon(node) -> str | None:
    """The sprite name of the first icon under ``node``, if any."""
    use = next((n for n in node.iter() if n.tag == "use"), None)
    return use.attrs["href"].rsplit("#", 1)[1] if use is not None else None


def test_the_file_status_is_filled_from_server_drawn_statuses(client, workspace, desc):
    """static/lab.js clones one of these into #file-status and sets its words; it builds no
    component markup. The status line is the live region, so the clones are not."""
    lab_id, _fabric = files_of(client, workspace, desc)
    doc = parse(client.get(url(lab_id, site_rel(desc))).text)
    status = doc.by_id("file-status")
    assert status.role == "status" and status.text == ""
    kinds = doc.by_id("file-status-kinds")
    assert kinds is not None and kinds.tag == "template"
    shown = {n.attrs["data-status"]: n for n in kinds.iter() if "data-status" in n.attrs}
    assert set(shown) == {"busy", "neutral", "success", "warning", "danger"}
    assert all("role" not in n.attrs for n in shown.values())
    assert all(n.raw_text == "" for n in shown.values())  # the words are the script's
    assert _icon(shown["busy"]) == "loader-circle"  # Checking…, Saving…: a spinner
    assert _icon(shown["success"]) == "circle-check"  # Saved, with a check
    assert _icon(shown["danger"]) == "circle-x"
    assert _icon(shown["neutral"]) is None


def test_a_read_only_file_has_no_status_to_fill(client, workspace, desc):
    lab_id, _fabric = files_of(client, workspace, desc)
    bound = rel(desc, "bound-topology", fabric="clos", site="s1")
    doc = parse(client.get(url(lab_id, bound)).text)
    assert doc.by_id("file-status") is None and doc.by_id("file-status-kinds") is None


def test_lab_js_save_goes_busy_and_saved_clears_after_two_seconds():
    from fabricgym_studio import lab_routes

    js = (Path(lab_routes.__file__).parent / "static" / "lab.js").read_text()
    block = js[js.index("// The file page") :]
    assert "file-status-kinds" in block
    assert 'setAttribute("aria-busy", "true")' in block and '"is-busy"' in block
    assert "SAVED_MS = 2000" in block
    assert "innerHTML" not in block


# -- the page's layout (ui-refinement.md#file-page) -----------------------------------


def _cls(node) -> list[str]:
    return node.attrs.get("class", "").split()


def test_the_header_carries_the_name_its_kind_and_save_right_of_its_status(client, workspace, desc):
    lab_id, _fabric = files_of(client, workspace, desc)
    path = site_rel(desc)
    doc = parse(client.get(url(lab_id, path)).text)
    title = doc.find(role="heading", name=path)
    header = title.parent.parent
    assert header.tag == "header"
    row = title.parent
    kind = next(n for n in row.iter() if "tag" in _cls(n))
    assert kind.text == "Site"
    save = header.find(role="button", name="Save")
    status = header.by_id("file-status")
    assert status is not None and status.role == "status"
    host = save.parent  # Save's tip (its shortcut) sits beside it in a tip host
    assert "tip-host" in _cls(host)
    actions = host.parent
    assert status.parent is actions and actions.parent is row  # one group, after the tag
    kids = [n for n in actions.children if not isinstance(n, str) and n.tag != "template"]
    assert kids.index(status) < kids.index(host)  # the status to Save's left
    assert "btn-primary" in _cls(save)
    # The header is the one block that stays in view over the editor.
    sticky = header.parent
    assert sticky.tag == "div" and sticky.attrs.get("data-file-head") == ""


def test_a_read_only_header_has_no_save(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc)
    bound = rel(desc, "bound-topology", fabric="clos", site="s1")
    doc = parse(client.get(url(lab_id, bound)).text)
    header = doc.find(role="heading", name=bound).parent.parent
    assert header.find_all(role="button") == []


def test_the_notes_are_banners(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc, {**PIPELINE, "credentials:name=c1": CREDENTIALS})
    doc = parse(client.get(url(lab_id, rel(desc, "credentials", name="c1"))).text)
    mask = doc.by_id("mask-note")
    assert mask.role == "status" and "banner" in _cls(mask)
    assert "hidden on screen only" in mask.text
    # A caution (copying or searching the text still reveals the values): the warning tone.
    assert "banner-warning" in _cls(mask)
    bound = rel(desc, "bound-topology", fabric="clos", site="s1")
    read_only = parse(client.get(url(lab_id, bound)).text).by_id("file-read-only")
    assert "banner" in _cls(read_only) and read_only.role == "status"


def test_the_shipped_note_is_a_banner(client, workspace, desc):
    target = workspace / "fabric/profiles/sonic-leaf.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("name: sonic-leaf\n")
    (workspace_lab_id,) = (lab.id for lab in client_labs(client) if lab.is_workspace)
    doc = parse(client.get(url(workspace_lab_id, "profiles/sonic-leaf.yaml")).text)
    note = doc.by_id("shipped-note")
    assert note.role == "status" and "banner-info" in _cls(note)  # a fact, not a caution
    # A sentence, its command in code rather than between literal backticks.
    assert note.text.startswith("Setup shipped this file;")
    assert "`" not in note.text
    assert [c.text for c in note.find_all(tag="code")] == ["fabricgym setup"]


def test_the_conflict_banner_overwrites_in_danger_and_shows_the_disk_text_folded(
    client, workspace, desc
):
    lab_id, _ = files_of(client, workspace, desc)
    doc = parse(client.get(url(lab_id, site_rel(desc))).text)
    conflict = doc.by_id("file-conflict")
    assert "banner" in _cls(conflict) and "hidden" in conflict.attrs
    (actions,) = [n for n in conflict.iter() if "banner-actions" in _cls(n)]
    overwrite = actions.find(role="button", name="Overwrite")
    reload_ = actions.find(role="button", name="Reload")
    assert "btn-danger" in _cls(overwrite) and "btn-danger" not in _cls(reload_)
    disk = doc.by_id("conflict-disk")
    assert any(a.tag == "details" for a in _ancestors(disk))


def _ancestors(node):
    while node.parent is not None:
        node = node.parent
        yield node


def test_schema_problems_are_a_card_of_buttons_the_script_fills(client, workspace, desc):
    """lab.js clones the server-drawn item once per problem and sets its words; a problem
    with a line is a quiet button that jumps there."""
    lab_id, _ = files_of(client, workspace, desc)
    doc = parse(client.get(url(lab_id, site_rel(desc))).text)
    card = doc.by_id("file-issues")
    # Always drawn, above the editor, so its coming and going never moves the editor.
    assert card.tag == "section" and "card" in _cls(card) and "hidden" not in card.attrs
    assert card.find(role="heading", name="Schema Problems")
    (none,) = [n for n in card.iter() if "data-issue-none" in n.attrs]
    assert none.text == "Checking…"
    flat = list(doc.iter())
    assert flat.index(card) < flat.index(doc.by_id("file-editor"))
    (items,) = [n for n in card.iter() if n.tag == "ul"]
    assert items.attrs.get("data-issue-list") == "" and items.find_all(tag="li") == []
    proto = doc.by_id("file-issue-kinds")
    assert proto.tag == "template"
    (jump,) = [n for n in proto.iter() if "data-issue-jump" in n.attrs]
    assert jump.tag == "button" and "btn-quiet" in _cls(jump) and jump.parent.tag == "li"
    assert [n for n in proto.iter() if "data-issue-message" in n.attrs]
    (plain,) = [n for n in proto.iter() if "data-issue-text" in n.attrs]
    assert plain.tag == "li"


def test_the_editor_says_how_to_ask_for_suggestions(client, workspace, desc):
    """Typing brings suggestions up; an empty line needs Ctrl+Space, which the page says."""
    lab_id, _ = files_of(client, workspace, desc)
    doc = parse(client.get(url(lab_id, site_rel(desc))).text)
    hint = doc.by_id("editor-hint")
    assert hint is not None and "Ctrl+Space" in hint.text
    flat = list(doc.iter())
    assert flat.index(hint) < flat.index(doc.by_id("file-editor"))


def test_lab_js_shows_new_problems_after_a_pause_in_typing():
    """A half-typed line fails the schema for a moment: while typing, problems wait for a
    pause; problems going away, and the answers to Save or to opening the page, do not."""
    from fabricgym_studio import lab_routes

    block = (Path(lab_routes.__file__).parent / "static" / "lab.js").read_text()
    block = block[block.index("// The file page") :]
    assert "const ISSUES_WAIT_MS = 1200;" in block
    assert "if (wait && issues.length)" in block
    assert "await check(text, mine, true);" in block  # the typing path waits
    assert "check(data.text, ++seq);" in block  # opening the page does not
    assert 'issueNone.textContent = "No schema problems.";' in block
    assert "issueCard.hidden" not in block


def test_lab_js_jumps_to_an_issue_and_passes_the_theme():
    from fabricgym_studio import lab_routes

    static = Path(lab_routes.__file__).parent / "static"
    block = (static / "lab.js").read_text()
    block = block[block.index("// The file page") :]
    assert "file-issue-kinds" in block and "createElement" not in block
    assert "editor.revealLine(" in block and 'closest("[data-issue-jump]")' in block
    assert "theme: document.documentElement.dataset.theme" in block
    app = (static / "app.js").read_text()
    assert "window.LabEditor" in app and ".setTheme(next)" in app


def test_the_editor_bundle_offers_a_theme_and_reveal_line():
    """entry.js reads the theme's colours from the page's tokens at run time: no colour
    literal in our source. The vendored bundle is rebuilt from it (VERSIONS.md hashes)."""
    root = Path(__file__).parents[2]
    entry = (root / "scripts/editor-bundle/entry.js").read_text()
    for name in ("--surface-raised", "--text", "--text-muted", "--border", "--selection"):
        assert f'"{name}"' in entry, name
    assert "defineTheme" in entry and "getComputedStyle" in entry
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", entry)
    built = (root / "fabricgym_studio/static/vendor/editor/editor.js").read_text()
    for api in ("setTheme", "revealLine", "--surface-raised"):
        assert api in built, api


def test_save_stays_focusable_while_it_is_off():
    """After a keyboard Save, Save is off again; were it ``disabled`` the focus would drop to
    the page. So lab.js turns it off with aria-disabled and ignores its activation then,
    and the stylesheet draws aria-disabled as disabled (a busy control's aria-disabled,
    app.js's, keeps its busy look)."""
    from fabricgym_studio import lab_routes
    from tests.test_design_tokens import _rules

    static = Path(lab_routes.__file__).parent / "static"
    block = (static / "lab.js").read_text()
    block = block[block.index("// The file page") :]
    assert "save.disabled" not in block
    assert 'save.setAttribute("aria-disabled", "true")' in block
    (handler,) = [ln for ln in block.splitlines() if 'save.addEventListener("click"' in ln]
    assert "if (saveOff()) return;" in handler  # Enter and Space click it too
    css = (static / "app.css").read_text()
    off = '.btn[aria-disabled="true"]:not([data-busy])'
    (rule,) = [(sels, d) for sels, d in _rules(css) if ".btn:disabled" in sels]
    sels, disabled = rule
    assert off in sels
    assert disabled.get("opacity") == "var(--opacity-disabled)"
    # No hover or press look on an aria-disabled button either.
    looks = [s for sels, _ in _rules(css) for s in sels if ":not(:disabled" in s]
    assert looks and all('[aria-disabled="true"]' in s for s in looks), looks


# -- after F2 ------------------------------------------------------------------------


def _file_block() -> str:
    from fabricgym_studio import lab_routes

    js = (Path(lab_routes.__file__).parent / "static" / "lab.js").read_text()
    return js[js.index("// The file page") :]


def _css() -> str:
    from fabricgym_studio import lab_routes

    return (Path(lab_routes.__file__).parent / "static" / "app.css").read_text()


@pytest.mark.parametrize(
    ("agent", "words"),
    [
        ("Mozilla/5.0 (X11; Linux x86_64)", "Ctrl+S"),
        ("Mozilla/5.0 (Macintosh; Intel Mac OS X)", "Cmd+S"),
    ],
)
def test_saves_tip_names_its_shortcut_in_the_platforms_words(client, workspace, desc, agent, words):
    """M1 (R-F2-5): Cmd or Ctrl+S saves from anywhere on the page, and Save's tip says so."""
    lab_id, _ = files_of(client, workspace, desc)
    page = client.get(url(lab_id, site_rel(desc)), headers={"User-Agent": agent}).text
    doc = parse(page)
    save = doc.find(role="button", name="Save")
    tip = doc.by_id(save.attrs["aria-describedby"])
    assert tip.role == "tooltip" and tip.text == f"Save · {words}"
    assert save.attrs.get("aria-keyshortcuts") == "Control+S Meta+S"


def test_lab_js_saves_on_cmd_or_ctrl_s_and_escape_leaves_the_editor():
    """M1 (R-F2-5): a capture-phase keydown on the document, so the editor never sees the
    keys first; the browser's own Save dialog is always held back, and Save's off state still
    rules. Escape leaves the editor for Save only when Monaco did not take it (a suggest or
    find widget open): Monaco stops an Escape it acts on, so the document hears it on the way
    up only when nothing in the editor wanted it."""
    block = _file_block()
    assert 'document.addEventListener("keydown", onSaveKey, true)' in block
    (save_key,) = re.findall(r"const onSaveKey = \(e\) => \{.*?\n  \};", block, re.S)
    assert "e.preventDefault();" in save_key and "saveOff()" in save_key
    assert "doSave(baseSha)" in save_key
    # By the key's place as well as its character, so a layout without a Latin S saves too.
    assert 'e.code === "KeyS"' in save_key
    (escape,) = re.findall(r"const onEscape = \(e\) => \{.*?\n  \};", block, re.S)
    assert "save.focus()" in escape
    assert 'document.addEventListener("keydown", onEscape);' in block  # the bubble phase
    assert ".suggest-widget.visible" in block and ".find-widget.visible" in block


def test_problems_are_checked_once_on_load_and_counted_in_words():
    """S14: an unchanged file that fails its schema shows its problems on load (a check
    only: no draft is written), and the count agrees in number. A read-only file is not
    checked: the load check comes after the read-only early return."""
    block = _file_block()
    assert "problem(s)" not in block
    assert '`${n} ${n === 1 ? "problem" : "problems"}: Save is off until fixed`' in block
    load_check = re.search(r"^  check\(data\.text, \+\+seq\);$", block, re.M)
    read_only_return = re.search(r"^  if \(data\.readOnly \|\| !save\) return;$", block, re.M)
    assert load_check and read_only_return
    assert read_only_return.start() < load_check.start()
    (check,) = re.findall(
        r"async function check\(text, mine, wait = false\) \{.*?\n  \}", block, re.S
    )
    assert 'post("validate"' in check and 'post("draft"' not in check


def test_focus_goes_to_the_editor_after_reload_overwrite_restore_and_discard():
    """S15: each of the four takes its banner away; the focus goes to the editor, not the
    page (Reload's goes across the reload)."""
    block = _file_block()

    def handler(action: str) -> str:
        opens = f'$("{action}").addEventListener("click"'
        start = block.index(opens)
        end = block.find("addEventListener(", start + len(opens))
        return block[start : end if end != -1 else None]

    for action in ("draft-restore", "draft-discard"):
        assert "focusEditor();" in handler(action), action
    # Overwrite focuses the editor only once its save has taken the conflict banner away.
    assert "if (conflict.hidden) focusEditor();" in handler("conflict-overwrite")
    # Reload hands the focus across the reload under the file's path ...
    assert "sessionStorage.setItem(FOCUS_KEY, data.path);" in handler("conflict-reload")
    # ... and the reloaded page reads that key once, for this file, and focuses the editor.
    (reader,) = re.findall(
        r"if \(sessionStorage\.getItem\(FOCUS_KEY\) === data\.path\) \{(.*?)\n    \}", block, re.S
    )
    assert "sessionStorage.removeItem(FOCUS_KEY);" in reader and "focusEditor();" in reader


def test_an_edit_drops_an_older_checks_answer():
    """Task 1's review: an edit bumps ``seq`` at once, so a check still running for older
    text can neither turn Save on nor clear "Checking…" for the newer text."""
    block = _file_block()
    (on_change,) = re.findall(r"function onChange\(text\) \{.*?\n  \}", block, re.S)
    assert "seq += 1;" in on_change


def test_problem_rows_share_one_structure(client, workspace, desc):
    """S16: a row with a line and one without are the same row: the message in the same
    place, the line a leading monospace token in the link colour on the rows that jump."""
    lab_id, _ = files_of(client, workspace, desc)
    doc = parse(client.get(url(lab_id, site_rel(desc))).text)
    proto = doc.by_id("file-issue-kinds")
    rows = [n for n in proto.iter() if n.tag == "li"]
    assert len(rows) == 2 and all("file-issue" in _cls(li) for li in rows)
    jump_row, text_row = rows
    (jump,) = [n for n in jump_row.iter() if "data-issue-jump" in n.attrs]
    assert jump.tag == "button" and {"btn-quiet", "btn-sm", "btn-wrap"} <= set(_cls(jump))
    (at,) = [n for n in jump.iter() if "data-issue-at" in n.attrs]
    assert "file-issue-at" in _cls(at)
    assert [n for n in jump.iter() if "data-issue-message" in n.attrs]
    assert "data-issue-text" in text_row.attrs
    assert [n for n in text_row.iter() if "data-issue-message" in n.attrs]
    assert not [n for n in text_row.iter() if n.tag == "button"]
    css = _css()
    assert ".file-issue-at { font-family: var(--font-mono); color: var(--link);" in css
    # One fixed-height box that scrolls: problems coming and going never move the editor.
    assert re.search(
        r"\.file-issue-box \{[^}]*height: var\(--size-issues\);[^}]*overflow: auto;", css
    )
    tokens = (Path(__file__).parents[2] / "fabricgym_studio/static/tokens.css").read_text()
    assert re.search(r"--size-issues: 6rem;", tokens)
    # The text row takes the jump row's box: its height, its inset and its edge.
    (text_rule,) = re.findall(r"\.file-issue-list > li\[data-issue-text\] \{([^}]*)\}", css)
    for decl in (
        "min-height: var(--control-sm)",
        "padding: var(--space-1) var(--space-2)",
        "border: var(--hairline) solid transparent",
    ):
        assert decl in text_rule, decl
    block = _file_block()
    assert "Line ${i.line}" in block and "Line ${i.line}:" not in block


def test_the_conflict_offers_reload_before_overwrite_at_the_top(client, workspace, desc):
    """P8: the way out first, the danger action last, as the dialogs order them; the actions
    stay at the banner's top when its fold opens."""
    lab_id, _ = files_of(client, workspace, desc)
    doc = parse(client.get(url(lab_id, site_rel(desc))).text)
    (actions,) = [n for n in doc.by_id("file-conflict").iter() if "banner-actions" in _cls(n)]
    assert [b.name for b in actions.find_all(role="button")] == ["Reload", "Overwrite"]
    assert re.search(r"\.banner-actions \{[^}]*align-self: start;", _css())


def _notes(doc) -> list:
    """The banners shown before the editor (the conflict and draft banners aside)."""
    return [
        n
        for n in doc.iter()
        if "banner" in _cls(n)
        and "hidden" not in n.attrs
        and n.attrs.get("id") not in ("draft-banner", "file-conflict")
    ]


def test_a_generated_file_says_so_in_the_info_tone_and_what_to_do(client, workspace, desc):
    """P12: read-only is routine here, so it is quiet: info, and it says what to do."""
    lab_id, _ = files_of(client, workspace, desc)
    bound = rel(desc, "bound-topology", fabric="clos", site="s1")
    doc = parse(client.get(url(lab_id, bound)).text)
    (note,) = _notes(doc)
    assert note.attrs["id"] == "file-read-only" and "banner-info" in _cls(note)
    assert note.text.startswith("This file is generated, so it is read-only")
    assert "Edit the files it is built from, then build it again." in note.text


def test_a_shipped_read_only_file_has_one_note(make_client, workspace, desc):
    """P12: the shipped fact joins the read-only note in one banner; it does not stack."""
    client = make_client(host="0.0.0.0", lab_command=FAKE)
    target = workspace / "fabric/profiles/sonic-leaf.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("name: sonic-leaf\n")
    (workspace_lab_id,) = (lab.id for lab in client_labs(client) if lab.is_workspace)
    doc = parse(client.get(url(workspace_lab_id, "profiles/sonic-leaf.yaml")).text)
    (note,) = _notes(doc)
    assert note.attrs["id"] == "file-read-only"
    assert "non-loopback" in note.text and "Setup shipped this file;" in note.text
    # bound off loopback is a caution, not routine: it keeps the warning tone
    assert "banner-warning" in _cls(note)
    assert doc.by_id("shipped-note") is None


@pytest.mark.parametrize(
    ("kind", "parts", "writer", "next_step"),
    [
        ("bound-topology", {"fabric": "clos", "site": "s1"}, "Build",
         "Edit the files it is built from, then build it again."),
        ("deployed-topology", {"fabric": "clos", "site": "s1"}, "Deploy",
         "It records a deploy: clean up and deploy again to change it. For a deploy Cleanup "
         "cannot remove, use Mark Destroyed on the lab page."),
        ("site-discovered", {"site": "s1"}, "Discover",
         "It records what Discover found: run Discover again to change it."),
    ],
)  # fmt: skip
def test_a_generated_files_note_names_the_command_that_writes_it(
    client, workspace, desc, kind, parts, writer, next_step
):
    lab_id, _ = files_of(client, workspace, desc)
    doc = parse(client.get(url(lab_id, rel(desc, kind, **parts))).text)
    (note,) = _notes(doc)
    text = " ".join(note.text.split())
    assert text.startswith(
        f"This file is generated, so it is read-only: {writer} writes it, and would overwrite "
        "an edit"
    )
    assert next_step in text


# --- Edit Anyway: the override for a generated file ---


def _deployed_rel(desc):
    return rel(desc, "deployed-topology", fabric="clos", site="s1")


def _edit_anyway(doc):
    return [n for n in doc.find_all(role="link") if n.text.strip() == "Edit Anyway"]


def test_a_generated_file_offers_edit_anyway(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc)
    path = _deployed_rel(desc)
    (link,) = _edit_anyway(parse(client.get(url(lab_id, path)).text))
    assert link.attrs["href"] == url(lab_id, path) + "&override=1"
    # Never for a file that is written by hand: it is editable already.
    assert not _edit_anyway(parse(client.get(url(lab_id, site_rel(desc))).text))


def test_edit_anyway_is_not_offered_off_loopback(make_client, workspace, desc):
    client = make_client(host="0.0.0.0", lab_command=FAKE)
    lab_id, _ = files_of(client, workspace, desc)
    path = _deployed_rel(desc)
    assert not _edit_anyway(parse(client.get(url(lab_id, path)).text))
    # Asking for it anyway draws the read-only page.
    assert data_of(client.get(url(lab_id, path) + "&override=1").text)["readOnly"] is True


def test_the_override_page_is_editable_and_warns_what_an_edit_can_break(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc)
    path = _deployed_rel(desc)
    html_ = client.get(url(lab_id, path) + "&override=1").text
    doc = parse(html_)
    data = data_of(html_)
    assert data["readOnly"] is False and data["override"] is True
    assert doc.by_id("file-read-only") is None
    warning = doc.by_id("file-override")
    assert "banner-warning" in _cls(warning)
    text = " ".join(warning.text.split())
    assert "Cleanup reads it" in text and "Mark Destroyed" in text
    (back,) = [n for n in warning.find_all(role="link") if n.text.strip() == "Stop Editing"]
    assert back.attrs["href"] == url(lab_id, path)
    assert doc.by_id("file-save") is not None


def test_a_save_writes_a_generated_file_only_with_the_override(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    path = _deployed_rel(desc)
    old = (fabric / path).read_text()
    new = old.replace("state: deployed", "state: destroyed")
    form = {"path": path, "text": new, "base_sha": file_sha(fabric / path)}
    assert client.post(f"/labs/{lab_id}/save", data=form).status_code == 403
    assert (fabric / path).read_text() == old
    response = client.post(f"/labs/{lab_id}/save", data={**form, "override": "1"})
    assert response.status_code == 200, response.text
    assert (fabric / path).read_text() == new
    # A draft goes beside it as for any edit, and only with the override too.
    assert client.post(f"/labs/{lab_id}/draft", data={"path": path, "text": old}).status_code == 403
    assert (
        client.post(
            f"/labs/{lab_id}/draft", data={"path": path, "text": old, "override": "1"}
        ).status_code
        == 200
    )


def test_the_override_writes_no_file_that_is_not_generated(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    other = fabric / "notes.txt"
    other.write_text("x\n")
    form = {"path": "notes.txt", "text": "y\n", "base_sha": file_sha(other), "override": "1"}
    assert client.post(f"/labs/{lab_id}/save", data=form).status_code == 403
    assert other.read_text() == "x\n"


def test_the_override_is_refused_off_loopback(make_client, workspace, desc):
    client = make_client(host="0.0.0.0", lab_command=FAKE)
    lab_id, fabric = files_of(client, workspace, desc)
    path = _deployed_rel(desc)
    form = {"path": path, "text": "x: 1\n", "base_sha": file_sha(fabric / path), "override": "1"}
    assert client.post(f"/labs/{lab_id}/save", data=form).status_code == 403


def test_the_editor_sends_the_override_with_every_write():
    lab_js = (Path(__file__).parents[2] / "fabricgym_studio/static/lab.js").read_text()
    assert "data.override" in lab_js


# --- a draft beside a read-only file, and leaving Edit Anyway with unsaved changes ---


def _with_draft(client, workspace, desc):
    lab_id, fabric = files_of(client, workspace, desc)
    path = _deployed_rel(desc)
    write_draft(fabric / path, "state: destroyed\n")
    return lab_id, fabric, path


def test_a_read_only_file_with_a_draft_shows_it_with_discard_only(client, workspace, desc):
    lab_id, _, path = _with_draft(client, workspace, desc)
    doc = parse(client.get(url(lab_id, path)).text)
    banner = doc.by_id("draft-banner")
    assert banner is not None and "hidden" not in banner.attrs
    assert (
        doc.by_id("draft-discard") is not None
        and "disabled" not in doc.by_id("draft-discard").attrs
    )
    assert doc.by_id("draft-restore") is None
    assert doc.by_id("file-read-only") is not None  # still the read-only page


def test_discarding_a_generated_files_draft_needs_no_override(client, workspace, desc):
    lab_id, fabric, path = _with_draft(client, workspace, desc)
    response = client.post(f"/labs/{lab_id}/draft/discard", data={"path": path})
    assert response.status_code == 200
    assert not draft_path(fabric / path).exists()
    # The file itself is untouched, and still not writable without the override.
    form = {"path": path, "text": "x: 1\n", "base_sha": file_sha(fabric / path)}
    assert client.post(f"/labs/{lab_id}/save", data=form).status_code == 403


def test_off_loopback_the_drafts_discard_is_off_and_refused(make_client, workspace, desc):
    client = make_client(host="0.0.0.0", lab_command=FAKE)
    lab_id, fabric, path = _with_draft(client, workspace, desc)
    doc = parse(client.get(url(lab_id, path)).text)
    assert "disabled" in doc.by_id("draft-discard").attrs
    assert client.post(f"/labs/{lab_id}/draft/discard", data={"path": path}).status_code == 403
    assert draft_path(fabric / path).exists()


def test_stop_editing_asks_to_save_or_discard_unsaved_changes(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc)
    path = _deployed_rel(desc)
    doc = parse(client.get(url(lab_id, path) + "&override=1").text)
    stop = doc.by_id("override-stop")
    assert stop.attrs["href"] == url(lab_id, path)
    dialog = doc.by_id("stop-editing")
    assert dialog.tag == "dialog"
    names = [b.text.strip() for b in dialog.find_all(role="button")]
    assert names == ["Keep Editing", "Discard Changes", "Save and Stop"]
    assert dialog.by_id("stop-save") is not None and dialog.by_id("stop-discard") is not None
    lab_js = (Path(__file__).parents[2] / "fabricgym_studio/static/lab.js").read_text()
    assert "stop-editing" in lab_js and "override-stop" in lab_js


# --- pickers: the kind's choice paths and core's lab choices ---

CHOICES = json.loads((FIXTURES / "guide" / "choices.json").read_text())
SITE_WITH_STORE = "site: s1\nwhere: physical  # the platform\ncredentials: lab-store\n"


def _answer_choices(monkeypatch, choices) -> None:
    """The fake answers ``lab choices`` with ``choices`` (text as given, else as JSON)."""
    text = choices if isinstance(choices, str) else json.dumps(choices)
    monkeypatch.setenv("FAKE_MODE", "json")
    monkeypatch.setenv("FAKE_STDOUT_BY", json.dumps({"choices": text}))
    monkeypatch.setenv("FAKE_OTHERWISE", "exit")


def _choices_of(client, lab_id: str, path: str) -> dict:
    """The page's data, then what its choices URL answers."""
    data = data_of(client.get(url(lab_id, path)).text)
    assert data["choicesUrl"] == url(lab_id, path, "choices")
    response = client.get(data["choicesUrl"])
    assert response.status_code == 200
    body: dict = response.json()
    return body


def test_a_credential_stores_method_is_a_choice(client, workspace, desc, monkeypatch):
    """Core lists a store entry's `method` as a choice (credential-methods): its editor draws
    a picker there, with each kind's words."""
    _answer_choices(monkeypatch, CHOICES)
    lab_id, _ = files_of(client, workspace, desc)
    creds = rel(desc, "credentials", name="c1")
    choices = _choices_of(client, lab_id, creds)["choices"]
    paths = {(p["path"], p["source"]) for p in choices["paths"]}
    assert ("credentials/*/method", "credential-methods") in paths
    words = {v["value"]: v["description"] for v in choices["values"]["credential-methods"]}
    assert words["ssh_key"] == "Username + private-key-file SSH credential."
    assert set(words) == {"password", "ssh_key", "ssh_agent", "gnmi_mtls"}


def test_file_page_carries_choice_paths_and_values(client, workspace, desc, monkeypatch):
    without_platforms = {**CHOICES, "sources": dict(CHOICES["sources"])}
    del without_platforms["sources"]["platforms"]  # a source core does not answer
    _answer_choices(monkeypatch, without_platforms)
    lab_id, fabric = files_of(client, workspace, desc)
    choices = _choices_of(client, lab_id, site_rel(desc))["choices"]
    paths = {(p["path"], p["source"]) for p in choices["paths"]}
    assert ("credentials", "files:credentials") in paths
    assert ("inventory/chassis/kind", "chassis-kinds") in paths
    assert ("inventory/credentials", "entries:credentials") in paths
    assert ("where", "platforms") not in paths  # an unknown source draws no picker
    assert choices["values"]["chassis-kinds"] == [
        {"value": "keysight-aresone", "description": "fabricgym.ixos", "origin": "shipped"}
    ]
    assert set(choices["values"]) == {"chassis-kinds", "files:credentials"}
    assert choices["create"] == ["files:credentials"]  # the credentials kind's scaffold
    # A file whose kind has no choices (a binding) loads none; the page also passes ``at``.
    binding = rel(desc, "binding", name="b1")
    (fabric / binding).parent.mkdir(parents=True, exist_ok=True)
    (fabric / binding).write_text("file_kind: binding\n")
    assert "choicesUrl" not in data_of(client.get(url(lab_id, binding)).text)
    at = data_of(client.get(url(lab_id, site_rel(desc)) + "&at=inventory/chassis").text)
    assert at["at"] == "inventory/chassis"


def test_entries_for_the_files_own_store(client, workspace, desc, monkeypatch):
    login = {"value": "admin", "description": "password", "origin": "lab"}
    other = {"value": "root", "description": "key", "origin": "workspace"}
    _answer_choices(
        monkeypatch, {**CHOICES, "entries": {"credentials": {"lab-store": [login], "x": [other]}}}
    )
    lab_id, _ = files_of(client, workspace, desc, {**PIPELINE, "site:site=s1": SITE_WITH_STORE})
    choices = _choices_of(client, lab_id, site_rel(desc))["choices"]
    assert choices["entries"] == {"credentials": [login]}
    # A site naming no store (or a store with no entries) has none to offer.
    lab2, _ = files_of(client, workspace, desc, {**PIPELINE, "site:site=s1": SITE_OK}, "lab2")
    assert _choices_of(client, lab2, site_rel(desc))["choices"]["entries"] == {"credentials": []}


def test_choices_omitted_on_failure(client, workspace, desc, monkeypatch):
    _answer_choices(monkeypatch, "Traceback (most recent call last):\n  boom\n")
    lab_id, _ = files_of(client, workspace, desc)
    body = _choices_of(client, lab_id, site_rel(desc))
    assert "choices" not in body
    assert "lab choices" in body["failure"]["command"]


def test_read_only_file_has_no_create(client, workspace, desc, monkeypatch):
    _answer_choices(monkeypatch, CHOICES)
    lab_id, _ = files_of(client, workspace, desc)
    path = rel(desc, "bound-topology", fabric="clos", site="s1")
    assert data_of(client.get(url(lab_id, path)).text)["readOnly"] is True
    choices = _choices_of(client, lab_id, path)["choices"]
    # Generated files still show their chips; their menus offer no Create new.
    assert [p["path"] for p in choices["paths"]] == ["credentials"]
    assert choices["create"] == []
    assert choices["readOnly"] is True
    # Edit Anyway's page makes the menus live again, with Create new.
    override = client.get(url(lab_id, path, "choices") + "&override=1").json()["choices"]
    assert override["readOnly"] is False and override["create"] == ["files:credentials"]


def test_no_create_without_run_commands(make_client, workspace, desc, monkeypatch):
    _answer_choices(monkeypatch, CHOICES)
    client = make_client(host="0.0.0.0", lab_command=FAKE)
    lab_id, _ = files_of(client, workspace, desc)
    choices = _choices_of(client, lab_id, site_rel(desc))["choices"]
    assert choices["create"] == [] and choices["readOnly"] is True


def test_choices_route_404s_like_the_page(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc)
    assert client.get(url(lab_id, "../../etc/passwd", "choices")).status_code == 404
    assert client.get(url("nolab", "sites/s1.yaml", "choices")).status_code == 404


def test_lab_js_hands_the_choices_to_the_editor():
    lab_js = (Path(__file__).parents[2] / "fabricgym_studio/static/lab.js").read_text()
    assert "data.choicesUrl" in lab_js and "setChoices" in lab_js and "onCreate" in lab_js
    assert "revealPath" in lab_js and "data.at" in lab_js


def test_choices_refuse_a_foreign_origin(client, workspace, desc):
    lab_id, _ = files_of(client, workspace, desc)
    foreign = {"Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site"}
    response = client.get(url(lab_id, site_rel(desc), "choices"), headers=foreign)
    assert response.status_code == 403 and "cross-origin" in response.text


# --- fix round 1: secret fields get no picker; the choices route keeps the secrets refusal ---


def _credentials_with_choices(workspace):
    """The fixture description, with choice paths on the credentials kind: one beside its
    secrets, one at a secret, one under a secret's field, one matching a secret through ``*``."""
    from fabricgym_studio.lab.description import load_description
    from tests.lab.conftest import install_description

    def mutate(raw):
        kind = next(k for k in raw["kinds"] if k["kind"] == "credentials")
        kind["choices"] = [
            {"path": "credentials/*/method", "source": "nos"},
            {"path": "credentials/*/password", "source": "nos"},
            {"path": "credentials/c1/password/x", "source": "nos"},
            {"path": "*/c1/passphrase", "source": "nos"},
        ]

    install_description(workspace, mutate)
    return load_description(workspace)


def test_no_picker_on_a_secret_field(client, workspace, monkeypatch):
    desc = _credentials_with_choices(workspace)
    _answer_choices(monkeypatch, CHOICES)
    lab_id, _ = files_of(client, workspace, desc, {**PIPELINE, "credentials:name=c1": CREDENTIALS})
    choices = _choices_of(client, lab_id, rel(desc, "credentials", name="c1"))["choices"]
    assert [p["path"] for p in choices["paths"]] == ["credentials/*/method"]


def test_choices_route_refuses_a_secret_file_off_loopback(make_client, workspace, monkeypatch):
    desc = _credentials_with_choices(workspace)
    _answer_choices(monkeypatch, CHOICES)
    client = make_client(host="0.0.0.0", lab_command=FAKE)
    lab_id, _ = files_of(client, workspace, desc, {**PIPELINE, "credentials:name=c1": CREDENTIALS})
    response = client.get(url(lab_id, rel(desc, "credentials", name="c1"), "choices"))
    assert response.status_code == 403
    assert "non-loopback" in response.text


def test_the_editor_offers_no_words_from_the_file():
    """Monaco's word-based suggestions listed the modeline's words ("yaml", "schema", "json")
    among the schema's: the editor is created with them off."""
    entry = (Path(__file__).parents[2] / "scripts/editor-bundle/entry.js").read_text()
    assert 'wordBasedSuggestions: "off"' in entry
    bundle = (
        Path(__file__).parents[2] / "fabricgym_studio/static/vendor/editor/editor.js"
    ).read_text()
    assert 'wordBasedSuggestions:"off"' in bundle  # the built bundle, not only the source
