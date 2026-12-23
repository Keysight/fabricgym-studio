"""The read/write allow-list: authored files in listed labs, installation files, plugin files."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from fabricgym_studio.lab.access import (
    AccessError,
    readable,
    resolve_readable,
    resolve_writable,
    writable,
)
from fabricgym_studio.lab.description import Description
from fabricgym_studio.lab.drafts import draft_path
from fabricgym_studio.lab.plugins import PluginFile
from tests.lab.conftest import make_lab
from tests.lab.test_pipelines import lab_of


def rel_path(desc: Description, kind: str, **parts: str) -> str:
    return desc.kind(kind).patterns[0].format(**parts)


def setup(tmp_path: Path, desc: Description):  # type: ignore[no-untyped-def]
    workspace = tmp_path / "ws"
    workspace.mkdir()
    root = make_lab(
        workspace,
        desc,
        "lab1",
        {"site:site=s1": "name: s1\n", "bound-topology:fabric=clos,site=s1": "x: 1\n"},
    )
    return workspace, lab_of(root, desc)


def plugin_file(path: Path, **kw: object) -> PluginFile:
    base: dict[str, object] = {
        "path": path,
        "kind": "k",
        "label": "l",
        "origin": "authored",
        "schema": None,
        "plugin": "p",
        "site": path,
        "inside_lab": True,
    }
    base.update(kw)
    return PluginFile(**base)  # type: ignore[arg-type]


def test_authored_kind_writable_and_draft_follows(tmp_path: Path, description: Description) -> None:
    ws, lab = setup(tmp_path, description)
    site = lab.fabric_dir / rel_path(description, "site", site="s1")
    assert writable(site, [lab], ws, description, [])
    assert writable(draft_path(site), [lab], ws, description, [])
    new = lab.fabric_dir / rel_path(description, "site", site="new")
    assert writable(new, [lab], ws, description, [])  # a new file
    assert readable(site, [lab], ws, description, [])


def test_generated_kind_not_writable(tmp_path: Path, description: Description) -> None:
    ws, lab = setup(tmp_path, description)
    bound = lab.fabric_dir / rel_path(description, "bound-topology", fabric="clos", site="s1")
    assert not writable(bound, [lab], ws, description, [])
    assert not writable(draft_path(bound), [lab], ws, description, [])
    assert readable(bound, [lab], ws, description, [])


def test_unclassified_and_unlisted_not_writable(tmp_path: Path, description: Description) -> None:
    ws, lab = setup(tmp_path, description)
    assert not writable(lab.fabric_dir / "notes.txt", [lab], ws, description, [])
    outside = tmp_path / "other" / "x.yaml"
    assert not writable(outside, [lab], ws, description, [])
    assert not readable(outside, [lab], ws, description, [])
    assert not writable(lab.fabric_dir / "../../etc/x", [lab], ws, description, [])


def test_writable_refuses_symlink_escape(tmp_path: Path, description: Description) -> None:
    ws, lab = setup(tmp_path, description)
    secret = tmp_path / "outside" / "creds.yaml"
    secret.parent.mkdir()
    secret.write_text("password: x\n")
    link = lab.fabric_dir / rel_path(description, "credentials", name="creds")
    link.symlink_to(secret)
    assert not writable(link, [lab], ws, description, [])
    assert not readable(link, [lab], ws, description, [])
    assert not writable(draft_path(link), [lab], ws, description, [])
    # a link to a directory outside the lab
    sites = lab.fabric_dir / "sites"
    moved = tmp_path / "moved_sites"
    sites.rename(moved)
    sites.symlink_to(moved)
    assert not writable(sites / "s1.yaml", [lab], ws, description, [])


def test_draft_that_is_a_link_out_is_refused(tmp_path: Path, description: Description) -> None:
    ws, lab = setup(tmp_path, description)
    site = lab.fabric_dir / rel_path(description, "site", site="s1")
    target = tmp_path / "elsewhere.txt"
    target.write_text("")
    draft_path(site).symlink_to(target)
    assert not writable(draft_path(site), [lab], ws, description, [])


def test_installation_files_writable(tmp_path: Path, description: Description) -> None:
    ws, lab = setup(tmp_path, description)
    for f in description.installation_files:
        assert writable(ws / f.path, [lab], ws, description, []), f.id
        assert writable(draft_path(ws / f.path), [lab], ws, description, []), f.id
        assert readable(ws / f.path, [lab], ws, description, []), f.id
    assert not writable(ws / "elsewhere.yaml", [lab], ws, description, [])


def test_installation_file_symlinked_out_refused(tmp_path: Path, description: Description) -> None:
    ws, lab = setup(tmp_path, description)
    first = description.installation_files[0]
    target = tmp_path / "away.yaml"
    target.write_text("")
    (ws / first.path).parent.mkdir(parents=True, exist_ok=True)
    (ws / first.path).symlink_to(target)
    assert not writable(ws / first.path, [lab], ws, description, [])


def test_plugin_file_outside_lab_read_only(tmp_path: Path, description: Description) -> None:
    ws, lab = setup(tmp_path, description)
    inside = lab.fabric_dir / "extra" / "p.yaml"
    outside = tmp_path / "away" / "p.yaml"
    pf_in = plugin_file(inside)
    pf_out = plugin_file(outside, inside_lab=False)
    pf_gen = plugin_file(lab.fabric_dir / "extra" / "g.yaml", origin="generated")
    pfs = [pf_in, pf_out, pf_gen]
    assert writable(inside, [lab], ws, description, pfs)
    assert writable(draft_path(inside), [lab], ws, description, pfs)
    assert not writable(outside, [lab], ws, description, pfs)
    assert readable(outside, [lab], ws, description, pfs)
    assert not writable(pf_gen.path, [lab], ws, description, pfs)
    assert readable(pf_gen.path, [lab], ws, description, pfs)
    assert not writable(inside, [lab], ws, description, [])  # unlisted


def test_dotdot_over_a_symlinked_directory_is_refused(
    tmp_path: Path, description: Description
) -> None:
    ws, lab = setup(tmp_path, description)
    outside = tmp_path / "outside"
    (outside / "dir").mkdir(parents=True)
    (outside / "sites").mkdir()
    (outside / "sites" / "s1.yaml").write_text("name: s1\n")
    (lab.fabric_dir / "link").symlink_to(outside / "dir")
    raw = lab.fabric_dir / "link" / ".." / "sites" / "s1.yaml"  # the kernel lands in outside/
    assert not writable(raw, [lab], ws, description, [])
    assert not writable(draft_path(raw), [lab], ws, description, [])
    assert not readable(raw, [lab], ws, description, [])


def test_resolve_returns_the_real_path_or_raises(tmp_path: Path, description: Description) -> None:
    ws, lab = setup(tmp_path, description)
    site = lab.fabric_dir / rel_path(description, "site", site="s1")
    raw = lab.fabric_dir / "sites" / ".." / "sites" / "s1.yaml"
    assert resolve_writable(raw, [lab], ws, description, []) == site.resolve()
    assert resolve_readable(raw, [lab], ws, description, []) == site.resolve()
    bound = lab.fabric_dir / rel_path(description, "bound-topology", fabric="clos", site="s1")
    with pytest.raises(AccessError):
        resolve_writable(bound, [lab], ws, description, [])
    with pytest.raises(AccessError):
        resolve_readable(tmp_path / "other.yaml", [lab], ws, description, [])


def test_symlink_to_a_generated_file_is_not_writable(
    tmp_path: Path, description: Description
) -> None:
    ws, lab = setup(tmp_path, description)
    bound = lab.fabric_dir / rel_path(description, "bound-topology", fabric="clos", site="s1")
    link = lab.fabric_dir / rel_path(description, "site", site="s9")
    link.symlink_to(bound)  # authored by name, generated in fact
    assert not writable(link, [lab], ws, description, [])
    assert readable(link, [lab], ws, description, [])


def test_alias_of_an_installation_file_is_judged_by_its_real_path(
    tmp_path: Path, description: Description
) -> None:
    ws, lab = setup(tmp_path, description)
    first = ws / description.installation_files[0].path
    first.parent.mkdir(parents=True, exist_ok=True)
    first.write_text("")
    alias = ws / "alias.yaml"
    alias.symlink_to(first)
    assert writable(alias, [lab], ws, description, [])
    other = ws / "other.yaml"
    other.write_text("")
    (ws / "alias2.yaml").symlink_to(other)
    assert not writable(ws / "alias2.yaml", [lab], ws, description, [])


def test_alias_of_a_plugin_file_is_judged_by_its_real_path(
    tmp_path: Path, description: Description
) -> None:
    ws, lab = setup(tmp_path, description)
    real = lab.fabric_dir / "extra" / "p.yaml"
    real.parent.mkdir()
    real.write_text("")
    alias = lab.fabric_dir / "extra" / "alias.yaml"
    alias.symlink_to(real)
    pfs = [plugin_file(real)]
    assert writable(alias, [lab], ws, description, pfs)
    stray = lab.fabric_dir / "extra" / "stray.yaml"
    stray.write_text("")
    assert not writable(stray, [lab], ws, description, pfs)


@pytest.fixture
def case_insensitive_fs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``os.path.lexists`` answer as a case-insensitive filesystem does (macOS, Windows),
    so the test needs no such filesystem under it."""
    lexists = os.path.lexists

    def insensitive(path: object) -> bool:
        p = Path(os.fspath(path))  # type: ignore[arg-type]
        if lexists(p):
            return True
        try:
            return p.name.lower() in {n.lower() for n in os.listdir(p.parent)}
        except OSError:
            return False

    monkeypatch.setattr(os.path, "lexists", insensitive)


@pytest.mark.usefixtures("case_insensitive_fs")
def test_case_mismatch_below_the_root_is_refused(tmp_path: Path, description: Description) -> None:
    ws, lab = setup(tmp_path, description)
    assert writable(lab.fabric_dir / "sites" / "s1.yaml", [lab], ws, description, [])
    wrong = lab.fabric_dir / "sites" / "S1.yaml"  # the disk holds s1.yaml
    assert not writable(wrong, [lab], ws, description, [])
    assert not readable(wrong, [lab], ws, description, [])
    assert not writable(draft_path(wrong), [lab], ws, description, [])
    with pytest.raises(AccessError, match="path case does not match the file on disk"):
        resolve_writable(wrong, [lab], ws, description, [])
    wrong_dir = lab.fabric_dir / "SITES" / "s1.yaml"
    assert not readable(wrong_dir, [lab], ws, description, [])
    # components that do not exist yet are unaffected
    assert writable(lab.fabric_dir / "sites" / "New.yaml", [lab], ws, description, [])


def test_generated_classification_beats_a_plugin_authored_claim(
    tmp_path: Path, description: Description
) -> None:
    ws, lab = setup(tmp_path, description)
    bound = lab.fabric_dir / rel_path(description, "bound-topology", fabric="clos", site="s1")
    claim = plugin_file(bound, origin="authored")
    assert not writable(bound, [lab], ws, description, [claim])
    assert not writable(draft_path(bound), [lab], ws, description, [claim])
