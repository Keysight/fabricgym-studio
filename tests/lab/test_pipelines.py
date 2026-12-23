"""A lab's files classified and linked into pipelines."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from fabricgym.fabric import BoundTopology
from pydantic import BaseModel, ValidationError

from fabricgym_studio.lab.description import Description
from fabricgym_studio.lab.drafts import write_draft
from fabricgym_studio.lab.labs import Lab
from fabricgym_studio.lab.pipelines import (
    LabFile,
    LabView,
    build_view,
    describe_load_error,
    new_pipeline_choices,
    scan,
)
from tests.lab.conftest import load_modified, make_lab


def bound_yaml(name: str = "clos", *, params: str = "{}", credentials: str | None = None) -> str:
    cred = f"credentials: {credentials}\n" if credentials else ""
    return f"name: {name}\ntemplate: t\nparams: {params}\nplatform: p\n{cred}nodes: []\nlinks: []\n"


def deployed_yaml(
    name: str = "clos", *, bound_hash: str | None = None, state: str = "deployed"
) -> str:
    h = f'bound_source_hash: "{bound_hash}"\n' if bound_hash else ""
    return f"name: {name}\nstate: {state}\nplatform: p\nnodes: []\nlinks: []\n{h}"


def lab_of(root: Path, desc: Description) -> Lab:
    return Lab(
        id="x",
        name=root.name,
        root=root,
        fabric_dir=root / desc.lab_dir_subdir,
        is_workspace=False,
        problem=None,
    )


def add_local_bound(lab_root: Path, desc: Description, fabric: str, content: str) -> None:
    """Write the local site's bound file, which make_lab cannot (its key needs a site)."""
    pattern = desc.kind("bound-topology").patterns[1]
    path = lab_root / desc.lab_dir_subdir / pattern.format(fabric=fabric)
    path.write_text(content)


def view_of(
    tmp_path: Path, desc: Description, files: dict[str, str], local: dict[str, str] | None = None
) -> LabView:
    """Build a lab from ``files``; ``local`` maps fabric -> content of its local-site bound file."""
    root = make_lab(tmp_path, desc, "lab1", files)
    for fabric, content in (local or {}).items():
        add_local_bound(root, desc, fabric, content)
    lab = lab_of(root, desc)
    return build_view(scan(lab, desc), desc)


def hash_of(tmp_path: Path, content: str) -> str:
    probe = tmp_path / "probe.yaml"
    probe.write_text(content)
    return BoundTopology.load_yaml(probe).content_hash()


def test_one_pipeline_per_bound(tmp_path: Path, description: Description) -> None:
    view = view_of(
        tmp_path,
        description,
        {
            "fabric-spec:fabric=clos": "fabric: clos\n",
            "site:site=s1": "name: s1\n",
            "site-discovered:site=s1": "x: 1\n",
            "bound-topology:fabric=clos,site=s1": bound_yaml(),
            "bound-topology:fabric=other,site=s1": bound_yaml("other"),
        },
    )
    assert [(p.fabric, p.site) for p in view.pipelines] == [("clos", "s1"), ("other", "s1")]
    first, second = view.pipelines
    assert first.spec is not None and first.spec.parts == {"fabric": "clos"}
    assert first.site_file is not None and first.discovered is not None
    assert first.bound is not None and first.label == "clos@s1"
    assert second.spec is None  # no spec file named "other"
    assert view.unpaired == []


def test_local_site_pipeline(tmp_path: Path, description: Description) -> None:
    lab = lab_of(
        make_lab(tmp_path, description, "lab1", {"fabric-spec:fabric=clos": "fabric: clos\n"}),
        description,
    )
    local = description.kind("bound-topology").patterns[1]
    (lab.fabric_dir / local.format(fabric="clos")).write_text(bound_yaml())
    (pipeline,) = build_view(scan(lab, description), description).pipelines
    assert (pipeline.fabric, pipeline.site, pipeline.label) == ("clos", "local", "clos")
    assert pipeline.spec is not None and pipeline.site_file is None


def add_local_deployed(lab_root: Path, desc: Description, fabric: str, content: str) -> None:
    pattern = desc.kind("deployed-topology").patterns[1]
    path = lab_root / desc.lab_dir_subdir / pattern.format(fabric=fabric)
    path.write_text(content)


def test_deployed_links_by_parts(tmp_path: Path, description: Description) -> None:
    h = hash_of(tmp_path, bound_yaml())
    root = make_lab(
        tmp_path,
        description,
        "lab1",
        {
            "bound-topology:fabric=clos,site=s1": bound_yaml(),
            "deployed-topology:fabric=clos,site=s1": deployed_yaml(bound_hash=h),
        },
    )
    add_local_bound(root, description, "ring", bound_yaml("ring"))
    add_local_deployed(root, description, "ring", deployed_yaml("ring"))
    view = build_view(scan(lab_of(root, description), description), description)
    by_fabric = {p.fabric: p for p in view.pipelines}
    (site_link,) = by_fabric["clos"].deployed
    assert (site_link.linked_by, site_link.stale, site_link.destroyed) == ("parts", False, False)
    (local_link,) = by_fabric["ring"].deployed
    assert local_link.linked_by == "parts" and local_link.stale is False
    assert view.unlinked_deployed == []


def test_deployed_links_by_hash_when_names_differ(tmp_path: Path, description: Description) -> None:
    h = hash_of(tmp_path, bound_yaml())
    view = view_of(
        tmp_path,
        description,
        {
            "bound-topology:fabric=clos,site=s1": bound_yaml(),
            "deployed-topology:fabric=nightly,site=s1": deployed_yaml(
                bound_hash=h, state="destroyed"
            ),
        },
    )
    (link,) = view.pipelines[0].deployed
    assert (link.linked_by, link.stale, link.destroyed) == ("hash", False, True)


def test_stale_deployed_after_rebuild(tmp_path: Path, description: Description) -> None:
    old = hash_of(tmp_path, bound_yaml())
    view = view_of(
        tmp_path,
        description,
        {
            "bound-topology:fabric=clos,site=s1": bound_yaml(params="{n: 2}"),
            "deployed-topology:fabric=clos,site=s1": deployed_yaml(bound_hash=old),
        },
    )
    (link,) = view.pipelines[0].deployed
    assert link.linked_by == "parts" and link.stale is True


def test_unlinked_deployed_listed_with_reason(tmp_path: Path, description: Description) -> None:
    view = view_of(
        tmp_path,
        description,
        {
            "bound-topology:fabric=clos,site=s1": bound_yaml(),
            "deployed-topology:fabric=orphan,site=s1": deployed_yaml(bound_hash="0" * 16),
        },
    )
    assert view.pipelines[0].deployed == []
    ((file, reason, destroyed),) = view.unlinked_deployed
    assert file.parts == {"fabric": "orphan", "site": "s1"}
    assert "orphan@s1" in reason and "bound_source_hash" in reason
    assert destroyed is False


def test_unlinked_deployed_carries_destroyed(tmp_path: Path, description: Description) -> None:
    view = view_of(
        tmp_path,
        description,
        {
            "deployed-topology:fabric=old,site=s1": deployed_yaml(state="destroyed"),
            "deployed-topology:fabric=bad,site=s1": "state: [unclosed\n",
        },
    )
    flags = {u.file.parts["fabric"]: u.destroyed for u in view.unlinked_deployed}
    assert flags == {"old": True, "bad": False}  # unreadable: let core's plan explain


def test_credentials_attach_by_reference(tmp_path: Path, description: Description) -> None:
    # The reference is read by its path; a top-level path is the field it always was.
    assert "credentials" in {r.path for r in description.kind("bound-topology").references}
    view = view_of(
        tmp_path,
        description,
        {
            "bound-topology:fabric=clos,site=s1": bound_yaml(credentials="lab-creds"),
            "bound-topology:fabric=big,site=s1": bound_yaml("big"),
            "credentials:name=lab-creds": "password: x\n",
            "credentials:name=unused": "password: y\n",
        },
    )
    big, clos = view.pipelines
    assert [f.parts["name"] for f in clos.shared] == ["lab-creds"]
    assert big.shared == []
    assert [f.parts["name"] for f in view.unpaired] == ["unused"]


def test_site_references_attach_too(tmp_path: Path, description: Description) -> None:
    view = view_of(
        tmp_path,
        description,
        {
            "site:site=s1": "credentials: lab-creds\n",
            "bound-topology:fabric=clos,site=s1": bound_yaml(),
            "credentials:name=lab-creds": "password: x\n",
        },
    )
    assert [f.parts["name"] for f in view.pipelines[0].shared] == ["lab-creds"]


def test_unknown_files_are_other(tmp_path: Path, description: Description) -> None:
    lab = lab_of(
        make_lab(tmp_path, description, "lab1", {"site:site=s1": "name: s1\n"}), description
    )
    site_rel = description.kind("site").patterns[0].format(site="s1")
    (lab.fabric_dir / "notes.txt").write_text("hi")
    (lab.fabric_dir / ".hidden").mkdir()
    (lab.fabric_dir / ".hidden" / "x.yaml").write_text("a: 1\n")
    files = scan(lab, description)
    assert sorted(f.rel for f in files) == sorted(["notes.txt", site_rel])
    view = build_view(files, description)
    assert [f.rel for f in view.other] == ["notes.txt"]
    assert all(".hidden" not in f.rel for f in files)
    assert [f.rel for f in view.unpaired] == [site_rel]
    assert view.other[0].kind is None and view.other[0].origin == "authored"


def test_broken_yaml_still_listed(tmp_path: Path, description: Description) -> None:
    root = make_lab(
        tmp_path,
        description,
        "lab1",
        {
            "bound-topology:fabric=clos,site=s1": bound_yaml(),
            "bound-topology:fabric=ring,site=s1": "{{{ not yaml",
            "deployed-topology:fabric=clos,site=s1": "{{{ not yaml",
            "deployed-topology:fabric=ring,site=s1": deployed_yaml("ring"),
            "deployed-topology:fabric=other,site=s1": deployed_yaml("other"),
        },
    )
    lab = lab_of(root, description)
    (lab.fabric_dir / "notes.txt").write_text("hi")
    view = build_view(scan(lab, description), description)
    by_label = {p.label: p for p in view.pipelines}
    assert set(by_label) == {"clos@s1", "ring@s1"}
    assert by_label["clos@s1"].deployed == []  # matching parts, but the deployed file is broken
    reasons = {f.parts["fabric"]: why for f, why, _ in view.unlinked_deployed}
    assert set(reasons) == {"clos", "other"}
    # The line is wherever the parser stops: libyaml and PyYAML's own parser differ.
    assert re.fullmatch(
        r"clos@s1 could not be read as a deployed topology "
        r"\(line \d+, column \d+: [^)]+\), so it cannot be linked",
        reasons["clos"],
    )
    assert "\n" not in reasons["clos"]
    assert reasons["other"] == (
        "no bound file pairs with other@s1 and it records no bound_source_hash"
    )
    # A bound file that fails to load keeps its pipeline, and its deployed file links by
    # parts; with no hash to compare it is not reported stale.
    (link,) = by_label["ring@s1"].deployed
    assert link.linked_by == "parts" and link.stale is False
    assert by_label["ring@s1"].bound is not None
    assert [(f.rel, f.kind) for f in view.other] == [("notes.txt", None)]


def test_unlinked_reason_names_the_derived_label(tmp_path: Path, description: Description) -> None:
    root = make_lab(tmp_path, description, "lab1", {})
    add_local_deployed(root, description, "solo", deployed_yaml("solo"))
    view = build_view(scan(lab_of(root, description), description), description)
    ((_, reason, _),) = view.unlinked_deployed
    assert reason == "no bound file pairs with solo and it records no bound_source_hash"


def test_hash_field_follows_the_description(tmp_path: Path) -> None:
    def other_field(raw: dict) -> None:  # type: ignore[type-arg]
        for kind in raw["kinds"]:
            if kind["kind"] == "deployed-topology":
                kind["inputs"][1]["field"] = "credentials"

    desc = load_modified(tmp_path, other_field)
    h = hash_of(tmp_path, bound_yaml())
    content = deployed_yaml(bound_hash="0" * 16) + f'credentials: "{h}"\n'
    view = view_of(
        tmp_path,
        desc,
        {
            "bound-topology:fabric=clos,site=s1": bound_yaml(),
            "deployed-topology:fabric=nightly,site=s1": content,
        },
    )
    (link,) = view.pipelines[0].deployed
    assert link.linked_by == "hash" and link.stale is False


def test_unknown_hash_field_is_reported_not_ignored(tmp_path: Path) -> None:
    def bad_field(raw: dict) -> None:  # type: ignore[type-arg]
        for kind in raw["kinds"]:
            if kind["kind"] == "deployed-topology":
                kind["inputs"][1]["field"] = "no_such_field"

    desc = load_modified(tmp_path, bad_field)
    view = view_of(
        tmp_path,
        desc,
        {
            "bound-topology:fabric=clos,site=s1": bound_yaml(),
            "deployed-topology:fabric=clos,site=s1": deployed_yaml(),
        },
    )
    assert view.pipelines[0].deployed == []
    ((_, reason, _),) = view.unlinked_deployed
    assert "no_such_field" in reason and reason.startswith("clos@s1")


def test_site_and_spec_repeat_under_each_pipeline(tmp_path: Path, description: Description) -> None:
    view = view_of(
        tmp_path,
        description,
        {
            "site:site=s1": "name: s1\n",
            "fabric-spec:fabric=f1": "fabric: f1\n",
            "bound-topology:fabric=f1,site=s1": bound_yaml("f1"),
            "bound-topology:fabric=f2,site=s1": bound_yaml("f2"),
        },
    )
    f1, f2 = view.pipelines
    assert f1.site_file is not None and f1.site_file == f2.site_file
    assert f1.spec is not None and f2.spec is None
    assert view.unpaired == []


def test_reference_matches_the_name_not_another_part(tmp_path: Path) -> None:
    """A reference names a file the way its kind's pattern writes the name (``owner@label``),
    so a value equal to just one of the candidate's parts must not attach it."""

    def two_part_credentials(raw: dict) -> None:  # type: ignore[type-arg]
        for kind in raw["kinds"]:
            if kind["kind"] == "credentials":
                kind["patterns"] = [{"path": "credentials/{owner}@{label}.yaml"}]

    desc = load_modified(tmp_path, two_part_credentials)
    files = {
        "credentials:owner=clos,label=x": "password: x\n",
        "credentials:owner=y,label=clos": "password: y\n",
    }
    by_part = view_of(
        tmp_path,
        desc,
        {"bound-topology:fabric=clos,site=s1": bound_yaml(credentials="clos"), **files},
    )
    assert by_part.pipelines[0].shared == []
    assert len(by_part.unpaired) == 2
    by_name = view_of(
        tmp_path / "again",
        desc,
        {"bound-topology:fabric=clos,site=s1": bound_yaml(credentials="clos@x"), **files},
    )
    assert [f.parts["label"] for f in by_name.pipelines[0].shared] == ["x"]


def test_pipeline_label_comes_from_parts(tmp_path: Path, description: Description) -> None:
    root = make_lab(
        tmp_path, description, "lab1", {"bound-topology:fabric=clos,site=lab1": bound_yaml()}
    )
    add_local_bound(root, description, "ring", bound_yaml("ring"))
    view = build_view(scan(lab_of(root, description), description), description)
    assert sorted(p.label for p in view.pipelines) == ["clos@lab1", "ring"]


def test_shared_file_repeats_under_each_referencing_pipeline(
    tmp_path: Path, description: Description
) -> None:
    view = view_of(
        tmp_path,
        description,
        {
            "bound-topology:fabric=clos,site=s1": bound_yaml(credentials="lab-creds"),
            "bound-topology:fabric=ring,site=s1": bound_yaml("ring", credentials="lab-creds"),
            "credentials:name=lab-creds": "password: x\n",
        },
    )
    assert [[f.parts["name"] for f in p.shared] for p in view.pipelines] == [
        ["lab-creds"],
        ["lab-creds"],
    ]
    assert view.unpaired == []


def test_new_pipeline_choices(tmp_path: Path, description: Description) -> None:
    view = view_of(
        tmp_path,
        description,
        {
            "fabric-spec:fabric=clos": "fabric: clos\n",
            "fabric-spec:fabric=ring": "fabric: ring\n",
            "site:site=s1": "name: s1\n",
            "site:site=s2": "name: s2\n",
            "bound-topology:fabric=clos,site=s1": bound_yaml(),
        },
    )
    assert new_pipeline_choices(view) == [("clos", "s2"), ("ring", "s1"), ("ring", "s2")]


def test_scan_does_not_follow_symlinks_out_of_the_lab(
    tmp_path: Path, description: Description
) -> None:
    lab = lab_of(
        make_lab(tmp_path, description, "lab1", {"site:site=s1": "name: s1\n"}), description
    )
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.yaml").write_text("password: x\n")
    s2 = lab.fabric_dir / description.kind("site").patterns[0].format(site="s2")
    s2.symlink_to(outside / "secret.yaml")
    (lab.fabric_dir / "escape").symlink_to(outside, target_is_directory=True)
    rels = [f.rel for f in scan(lab, description)]
    assert rels == [description.kind("site").patterns[0].format(site="s1")]


def test_scan_marks_shipped_in_the_workspace(tmp_path: Path, description: Description) -> None:
    sub = description.lab_dir_subdir
    shipped = sorted(
        p for p in description.shipped if p.startswith(sub + "/") and p.endswith(".yaml")
    )[-1]
    assert shipped.startswith(sub + "/")
    target = tmp_path / shipped
    target.parent.mkdir(parents=True)
    target.write_text("a: 1\n")
    (target.parent / "mine.yaml").write_text("a: 1\n")
    mine_rel = (Path(shipped.removeprefix(sub + "/")).parent / "mine.yaml").as_posix()
    ws = Lab("workspace", "Workspace", tmp_path, tmp_path / sub, True, None)
    by_rel = {f.rel: f for f in scan(ws, description)}
    assert by_rel[shipped.removeprefix(sub + "/")].shipped is True
    assert by_rel[mine_rel].shipped is False
    other = lab_of(tmp_path, description)
    assert not any(f.shipped for f in scan(other, description))


def test_labfile_is_a_plain_value(tmp_path: Path) -> None:
    f = LabFile("a.yaml", tmp_path / "a.yaml", None, {}, False, False)
    assert f.origin == "authored"


def test_non_string_reference_attaches_nothing(tmp_path: Path, description: Description) -> None:
    view = view_of(
        tmp_path,
        description,
        {
            "site:site=s1": "credentials: [a, b]\n",
            "bound-topology:fabric=clos,site=s1": bound_yaml(),
            "credentials:name=a": "password: x\n",
        },
    )
    assert view.pipelines[0].shared == []
    assert [f.parts["name"] for f in view.unpaired if f.kind and f.kind.kind == "credentials"] == [
        "a"
    ]
    mapping = view_of(
        tmp_path / "again",
        description,
        {
            "site:site=s1": "credentials: {a: b}\n",
            "bound-topology:fabric=clos,site=s1": bound_yaml(),
        },
    )
    assert mapping.pipelines[0].shared == []


def test_spec_repeats_under_each_site_pipeline(tmp_path: Path, description: Description) -> None:
    view = view_of(
        tmp_path,
        description,
        {
            "fabric-spec:fabric=f1": "fabric: f1\n",
            "bound-topology:fabric=f1,site=s1": bound_yaml("f1"),
            "bound-topology:fabric=f1,site=s2": bound_yaml("f1"),
        },
    )
    s1, s2 = view.pipelines
    assert s1.spec is not None and s1.spec == s2.spec
    assert view.unpaired == []


def test_reference_resolves_through_a_second_pattern(tmp_path: Path) -> None:
    def two_patterns(raw: dict) -> None:  # type: ignore[type-arg]
        for kind in raw["kinds"]:
            if kind["kind"] == "credentials":
                kind["patterns"].append({"path": "credentials/shared/{name}.yaml"})

    desc = load_modified(tmp_path, two_patterns)
    root = make_lab(
        tmp_path,
        desc,
        "lab1",
        {"bound-topology:fabric=clos,site=s1": bound_yaml(credentials="lab-creds")},
    )
    second = desc.kind("credentials").patterns[1].format(name="lab-creds")
    path = root / desc.lab_dir_subdir / second
    path.parent.mkdir(parents=True)
    path.write_text("password: x\n")
    view = build_view(scan(lab_of(root, desc), desc), desc)
    assert [f.rel for f in view.pipelines[0].shared] == [second]


def test_scan_marks_files_with_a_draft(tmp_path: Path, description: Description) -> None:
    root = make_lab(
        tmp_path, description, "lab1", {"site:site=s1": "name: s1\n", "site:site=s2": "name: s2\n"}
    )
    lab = lab_of(root, description)
    write_draft(lab.fabric_dir / description.kind("site").patterns[0].format(site="s1"), "x: 1\n")
    files = {f.rel: f for f in scan(lab, description)}
    assert [f.has_draft for f in files.values()] == [True, False]
    assert all(not f.rel.startswith(".") for f in files.values())  # the draft is not listed


class _Node(BaseModel):
    name: str
    address: str
    port: int = 0


class _Topo(BaseModel):
    nodes: list[_Node]
    links: list[str] = []


def _validation_error(data: object) -> ValidationError:
    with pytest.raises(ValidationError) as info:
        _Topo.model_validate(data)
    return info.value


def test_load_error_folds_list_indices_into_ranges() -> None:
    nodes = [{"name": f"n{i}"} for i in range(12)]
    nodes[5]["address"] = "a"  # n5 is fine
    exc = _validation_error({"nodes": nodes})
    assert describe_load_error(exc) == "nodes[0-4,6-11].address: Field required"


def test_load_error_keeps_distinct_problems_apart_and_caps_them() -> None:
    exc = _validation_error(
        {
            "nodes": [{"name": "a", "port": "x"}, {"address": "b"}],
            "links": [1],
        }
    )
    summary = describe_load_error(exc)
    assert "\n" not in summary and "pydantic.dev" not in summary
    assert summary == (
        "nodes[0].address: Field required; "
        "nodes[0].port: Input should be a valid integer, unable to parse string as an integer; "
        "nodes[1].name: Field required; and 1 more"
    )


def test_load_error_top_level_problem_names_the_file() -> None:
    assert describe_load_error(_validation_error([])) == (
        "file: Input should be a valid dictionary or instance of _Topo"
    )


def test_load_error_yaml_gives_line_and_column() -> None:
    with pytest.raises(yaml.YAMLError) as info:
        yaml.safe_load("a: 1\nb: [2\n")
    assert describe_load_error(info.value) == (
        "line 3, column 1: expected ',' or ']', but got '<stream end>'"
    )


def test_load_error_other_keeps_first_line() -> None:
    assert describe_load_error(ValueError("first\nsecond")) == "first"


def test_unlinked_deployed_reason_is_one_short_line(
    tmp_path: Path, description: Description
) -> None:
    nodes = "nodes:\n" + "".join(f"- name: n{i}\n" for i in range(4))
    deployed = deployed_yaml().replace("nodes: []\n", nodes)
    root = make_lab(
        tmp_path,
        description,
        "lab1",
        {
            "bound-topology:fabric=clos,site=s1": bound_yaml(),
            "deployed-topology:fabric=clos,site=s1": deployed,
        },
    )
    view = build_view(scan(lab_of(root, description), description), description)
    ((_, why, _),) = view.unlinked_deployed
    assert "\n" not in why and "pydantic.dev" not in why
    assert why.startswith(
        "clos@s1 could not be read as a deployed topology (nodes[0-3].role: Field required; "
    )
    assert why.endswith(" more), so it cannot be linked")
