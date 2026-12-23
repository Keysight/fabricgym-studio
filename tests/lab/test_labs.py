"""Listing the installation's labs and adding new ones."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from fabricgym_studio.lab.description import Description
from fabricgym_studio.lab.labs import LabError, add_lab, find_lab, list_labs
from tests.lab.conftest import load_modified, make_lab


@pytest.fixture
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A directory outside the workspace: core refuses labs nested in the workspace."""
    return tmp_path_factory.mktemp("labs")


def lab_key(desc: Description) -> str:
    return desc.labs_file().lab_list.key  # type: ignore[union-attr]


def labs_path(ws: Path, desc: Description) -> Path:
    return ws / desc.labs_file().path


def write_labs(ws: Path, desc: Description, text: str) -> Path:
    path = labs_path(ws, desc)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def entries(ws: Path, desc: Description) -> list[str]:
    import yaml

    key = desc.labs_file().lab_list.key  # type: ignore[union-attr]
    return list(yaml.safe_load(labs_path(ws, desc).read_text())[key])


def flow_input(desc: Description) -> str:
    key = lab_key(desc)
    return f"# mine\n{key}: [a]  # x\n"


def test_workspace_lab_first_then_file_order(tmp_path: Path, base: Path, description: Description):
    make_lab(base, description, "zeta", {})
    make_lab(base, description, "alpha", {})
    key = lab_key(description)
    write_labs(tmp_path, description, f"{key}:\n  - {base / 'zeta'}\n  - {base / 'alpha'}\n")
    labs, error = list_labs(tmp_path, description)
    assert error is None
    assert [lab.name for lab in labs] == ["Workspace", "zeta", "alpha"]
    assert labs[0].id == "workspace" and labs[0].is_workspace
    assert labs[0].root == tmp_path
    assert labs[0].fabric_dir == tmp_path / description.lab_dir_subdir
    assert labs[1].root == (base / "zeta").resolve()
    assert labs[1].fabric_dir == labs[1].root / description.lab_dir_subdir
    assert all(lab.problem is None for lab in labs[1:])


def test_no_labs_file_lists_only_workspace(tmp_path: Path, description: Description):
    labs, error = list_labs(tmp_path, description)
    assert error is None
    assert [lab.name for lab in labs] == ["Workspace"]


def test_relative_and_home_entries_resolve(
    tmp_path: Path, base: Path, description: Description, monkeypatch: pytest.MonkeyPatch
):
    (tmp_path / "sub").mkdir()
    make_lab(tmp_path / "sub", description, "rel", {})
    make_lab(base, description, "home", {})
    monkeypatch.setenv("HOME", str(base))
    key = lab_key(description)
    write_labs(tmp_path, description, f"{key}: [sub/rel, ~/home]\n")
    labs, _ = list_labs(tmp_path, description)
    assert labs[1].root == (tmp_path / "sub" / "rel").resolve()
    assert labs[2].root == (base / "home").resolve()


def test_colliding_names_get_parent(tmp_path: Path, base: Path, description: Description):
    (base / "a").mkdir()
    (base / "b").mkdir()
    make_lab(base / "a", description, "lab", {})
    make_lab(base / "b", description, "lab", {})
    make_lab(base, description, "solo", {})
    key = lab_key(description)
    write_labs(
        tmp_path,
        description,
        f"{key}:\n  - {base / 'a' / 'lab'}\n  - {base / 'b' / 'lab'}\n  - {base / 'solo'}\n",
    )
    labs, _ = list_labs(tmp_path, description)
    assert [lab.name for lab in labs[1:]] == ["a/lab", "b/lab", "solo"]


def test_missing_root_listed_with_problem(tmp_path: Path, base: Path, description: Description):
    (base / "bare").mkdir()
    key = lab_key(description)
    write_labs(tmp_path, description, f"{key}:\n  - {base / 'gone'}\n  - {base / 'bare'}\n")
    labs, error = list_labs(tmp_path, description)
    assert error is None
    gone, bare = labs[1], labs[2]
    assert gone.problem is not None and "does not exist" in gone.problem
    assert bare.problem is not None and description.lab_dir_subdir in bare.problem


def test_unparseable_labs_file(tmp_path: Path, description: Description):
    path = write_labs(tmp_path, description, f"{lab_key(description)}: [a\n  - : :\n")
    labs, error = list_labs(tmp_path, description)
    assert [lab.name for lab in labs] == ["Workspace"]
    assert error is not None and str(path) in error


def test_lab_ids_stable_across_calls(tmp_path: Path, base: Path, description: Description):
    make_lab(base, description, "one", {})
    key = lab_key(description)
    write_labs(tmp_path, description, f"{key}: [{base / 'one'}]\n")
    first, _ = list_labs(tmp_path, description)
    second, _ = list_labs(tmp_path, description)
    assert [lab.id for lab in first] == [lab.id for lab in second]
    assert len(first[1].id) == 12 and int(first[1].id, 16) >= 0
    assert find_lab(second, first[1].id) == second[1]
    with pytest.raises(KeyError):
        find_lab(second, "nope")


def test_add_lab_creates_tree_and_appends(tmp_path: Path, base: Path, description: Description):
    existing = make_lab(base, description, "old", {})
    key = lab_key(description)
    write_labs(tmp_path, description, f"{key}:\n  - {existing}\n")
    target = base / "new"
    lab = add_lab(tmp_path, description, str(target))
    root = target / description.lab_dir_subdir
    assert lab.root == target.resolve() and lab.problem is None
    for sub in description.lab_dir_create:
        assert (root / sub).is_dir()
    assert entries(tmp_path, description) == [str(existing), str(target)]
    assert [x.name for x in list_labs(tmp_path, description)[0]] == ["Workspace", "old", "new"]


def test_add_lab_creates_missing_labs_file_and_keeps_tilde(
    tmp_path: Path, base: Path, description: Description, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("HOME", str(base))
    assert not labs_path(tmp_path, description).exists()
    lab = add_lab(tmp_path, description, "~/fresh")
    assert lab.root == (base / "fresh").resolve()
    assert entries(tmp_path, description) == ["~/fresh"]


def test_add_lab_refuses_existing_path(tmp_path: Path, base: Path, description: Description):
    (base / "here").mkdir()
    with pytest.raises(LabError, match="exists"):
        add_lab(tmp_path, description, str(base / "here"))
    assert not labs_path(tmp_path, description).exists()


def test_add_lab_refuses_nesting(tmp_path: Path, base: Path, description: Description):
    outer = make_lab(base, description, "outer", {})
    key = lab_key(description)
    path = write_labs(tmp_path, description, f"{key}: [{outer}]\n")
    before = path.read_text()
    inside_lab = outer / "inner"
    cases = {
        "inside a listed lab": inside_lab,
        "inside the workspace": tmp_path / "x",
        "inside the workspace fabric dir": tmp_path / description.lab_dir_subdir / "x",
    }
    for candidate in cases.values():
        with pytest.raises(LabError, match="nest"):
            add_lab(tmp_path, description, str(candidate))
    assert path.read_text() == before
    assert not inside_lab.exists() and not (tmp_path / "x").exists()


def test_add_lab_refuses_path_containing_a_listed_lab(
    tmp_path: Path, base: Path, description: Description
):
    # The containing directory must not exist yet for add_lab to get past the exists check,
    # so list a lab whose root is missing: its parent chain does not exist either.
    key = lab_key(description)
    path = write_labs(tmp_path, description, f"{key}: [{base / 'wrap' / 'inner'}]\n")
    before = path.read_text()
    with pytest.raises(LabError, match="nest"):
        add_lab(tmp_path, description, str(base / "wrap"))
    assert path.read_text() == before
    assert not (base / "wrap").exists()


def test_add_lab_refuses_duplicate_of_listed_missing_lab(
    tmp_path: Path, base: Path, description: Description
):
    key = lab_key(description)
    write_labs(tmp_path, description, f"{key}: [{base / 'gone'}]\n")
    with pytest.raises(LabError, match="already listed"):
        add_lab(tmp_path, description, str(base / "gone"))
    assert not (base / "gone").exists()


def test_add_lab_refuses_unparseable_file_and_never_rewrites_it(
    tmp_path: Path, base: Path, description: Description
):
    path = write_labs(tmp_path, description, f"{lab_key(description)}: [a\n  - : :\n")
    before = path.read_text()
    with pytest.raises(LabError) as excinfo:
        add_lab(tmp_path, description, str(base / "new"))
    assert str(path) in str(excinfo.value)
    assert path.read_text() == before
    assert not (base / "new").exists()


def test_add_lab_keeps_comments_and_flow_style(
    tmp_path: Path, base: Path, description: Description
):
    path = write_labs(tmp_path, description, flow_input(description))
    target = base / "b"
    add_lab(tmp_path, description, str(target))
    key = lab_key(description)
    text = path.read_text()
    assert text.startswith("# mine\n")
    assert "# x" in text
    assert f"{key}: [a, {target}]" in text
    assert entries(tmp_path, description) == ["a", str(target)]


def test_add_lab_keeps_block_list_comments_and_indentation(
    tmp_path: Path, base: Path, description: Description
):
    key = lab_key(description)
    original = f"# head\n{key}:\n    # first\n    - a  # one\n    - b\n"
    path = write_labs(tmp_path, description, original)
    target = base / "c"
    add_lab(tmp_path, description, str(target))
    assert path.read_text() == original + f"    - {target}\n"


def test_add_lab_keeps_comment_only_file(tmp_path: Path, base: Path, description: Description):
    path = write_labs(tmp_path, description, "# nothing yet\n")
    add_lab(tmp_path, description, str(base / "d"))
    assert path.read_text().startswith("# nothing yet\n")
    assert entries(tmp_path, description) == [str(base / "d")]


def test_add_lab_refuses_file_it_cannot_round_trip(
    tmp_path: Path, base: Path, description: Description
):
    key = lab_key(description)
    original = f"{key}:\n  -   a\n  - b\n"
    path = write_labs(tmp_path, description, original)
    with pytest.raises(LabError) as excinfo:
        add_lab(tmp_path, description, str(base / "e"))
    assert str(path) in str(excinfo.value)
    assert path.read_text() == original
    assert not (base / "e").exists()


def test_add_lab_refuses_wrong_shape(tmp_path: Path, base: Path, description: Description):
    path = write_labs(tmp_path, description, "- just\n- a list\n")
    with pytest.raises(LabError, match=str(path)):
        add_lab(tmp_path, description, str(base / "f"))


def test_add_lab_keeps_other_top_level_keys(tmp_path: Path, base: Path, description: Description):
    key = lab_key(description)
    path = write_labs(tmp_path, description, f"other: 1\n{key}: [a]\n")
    add_lab(tmp_path, description, str(base / "g"))
    assert path.read_text().startswith("other: 1\n")
    assert entries(tmp_path, description) == ["a", str(base / "g")]


@pytest.mark.parametrize("text", ["null\n", "~\n", "# c\nnull\n", "42\n"])
def test_add_lab_refuses_bare_scalar_file(
    tmp_path: Path, base: Path, description: Description, text: str
):
    path = write_labs(tmp_path, description, text)
    with pytest.raises(LabError, match=str(path)):
        add_lab(tmp_path, description, str(base / "h"))
    assert path.read_text() == text
    assert not (base / "h").exists()


def test_add_lab_unreadable_file_is_a_lab_error(
    tmp_path: Path, base: Path, description: Description, monkeypatch: pytest.MonkeyPatch
):
    # Refused by raising, not by chmod: root (a CI job) ignores file modes.
    path = write_labs(tmp_path, description, f"{lab_key(description)}: [a]\n")
    read_text = Path.read_text

    def refuse(self: Path, *args: object, **kwargs: object) -> str:
        if self == path:
            raise PermissionError(13, "Permission denied", str(self))
        return read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", refuse)
    with pytest.raises(LabError, match=str(path)):
        add_lab(tmp_path, description, str(base / "i"))
    assert not (base / "i").exists()


def test_add_lab_failed_write_leaves_nothing_and_retry_works(
    tmp_path: Path, base: Path, description: Description, monkeypatch: pytest.MonkeyPatch
):
    # The write is refused by raising, not by chmod: root (a CI job) ignores file modes.
    path = write_labs(tmp_path, description, f"{lab_key(description)}: [a]\n")
    before = path.read_text()
    target = base / "deep" / "new"
    write_text = Path.write_text

    def refuse(self: Path, *args: object, **kwargs: object) -> int:
        if self.parent == path.parent:
            raise PermissionError(13, "Permission denied", str(self))
        return write_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "write_text", refuse)
    with pytest.raises(LabError, match=str(path)):
        add_lab(tmp_path, description, str(target))
    monkeypatch.undo()
    assert not (base / "deep").exists()
    assert path.read_text() == before
    add_lab(tmp_path, description, str(target))
    assert entries(tmp_path, description) == ["a", str(target)]


def test_add_lab_failure_after_mkdir_removes_what_it_created(
    tmp_path: Path, base: Path, description: Description, monkeypatch: pytest.MonkeyPatch
):
    path = write_labs(tmp_path, description, f"{lab_key(description)}: [a]\n")
    before = path.read_text()

    def boom(self: Path, target: object) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", boom)
    with pytest.raises(LabError, match=str(path)):
        add_lab(tmp_path, description, str(base / "deep" / "new"))
    monkeypatch.undo()
    assert not (base / "deep").exists()
    assert path.read_text() == before
    assert not list(path.parent.glob(".*.tmp"))


def test_two_entries_for_one_root_flag_the_second(
    tmp_path: Path, base: Path, description: Description
):
    lab = make_lab(base, description, "same", {})
    write_labs(tmp_path, description, f"{lab_key(description)}: [{lab}, {lab}/../same]\n")
    labs, _ = list_labs(tmp_path, description)
    assert labs[1].problem is None
    assert labs[2].problem is not None and "duplicate of" in labs[2].problem
    assert labs[1].id == labs[2].id


def test_symlink_into_a_listed_lab_is_refused_as_nesting(
    tmp_path: Path, base: Path, description: Description
):
    outer = make_lab(base, description, "outer", {})
    write_labs(tmp_path, description, f"{lab_key(description)}: [{outer}]\n")
    link = base / "link"
    link.symlink_to(outer)
    with pytest.raises(LabError, match="nest"):
        add_lab(tmp_path, description, str(link / "new"))
    assert not (outer / "new").exists()


def test_dangling_symlink_counts_as_existing(tmp_path: Path, base: Path, description: Description):
    link = base / "dangling"
    link.symlink_to(base / "nowhere")
    with pytest.raises(LabError, match="exists"):
        add_lab(tmp_path, description, str(link))
    assert not (base / "nowhere").exists()


def test_refusals_follow_the_description(tmp_path: Path, base: Path):
    def no_nesting(raw: dict[str, Any]) -> None:
        for f in raw["installation_files"]:
            if f.get("lab_list"):
                f["lab_list"]["refuses"] = ["duplicates"]

    desc = load_modified(tmp_path, no_nesting)
    outer = make_lab(base, desc, "outer", {})
    gone = base / "gone"
    write_labs(tmp_path, desc, f"{lab_key(desc)}: [{outer}, {gone}]\n")
    add_lab(tmp_path, desc, str(outer / "inner"))
    assert entries(tmp_path, desc) == [str(outer), str(gone), str(outer / "inner")]
    with pytest.raises(LabError, match="already listed"):
        add_lab(tmp_path, desc, str(gone))


def test_add_lab_through_a_symlinked_labs_file_keeps_the_link(
    tmp_path: Path, base: Path, description: Description
):
    real = tmp_path / "shared" / "labs.yaml"
    real.parent.mkdir()
    real.write_text(f"{lab_key(description)}: [a]\n")
    link = labs_path(tmp_path, description)
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(real)
    target = base / "new"
    add_lab(tmp_path, description, str(target))
    assert link.is_symlink() and link.resolve() == real.resolve()
    assert entries(tmp_path, description) == ["a", str(target)]
    assert real.read_text().count(str(target)) == 1
