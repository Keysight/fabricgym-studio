from __future__ import annotations

import importlib.metadata
import json
from pathlib import Path

import pytest

from fabricgym_studio.lab.description import (
    Choice,
    Description,
    DescriptionError,
    Reference,
    load_description,
    version_warning,
)

from .conftest import DESCRIPTION_FILE, install_description, load_modified

DOTS_ALLOWED = r"[^/@\-][^/@]*"


def _allow_dots(raw):
    raw["part_pattern"] = DOTS_ALLOWED


def _swap_discovered_and_site(raw):
    _allow_dots(raw)
    kinds = {k["kind"]: k for k in raw["kinds"]}
    others = [k for k in raw["kinds"] if k["kind"] not in ("site-discovered", "site")]
    raw["kinds"] = [kinds["site"], kinds["site-discovered"], *others]


def test_discovered_file_classifies_as_site_discovered(description):
    rel = description.kind("site-discovered").patterns[0].format(site="s1")
    kind, parts = description.classify(rel)
    assert kind.kind == "site-discovered" and parts == {"site": "s1"}


def test_first_matching_kind_wins(tmp_path):
    # With dots allowed in parts, both kinds match a discovered file; the earlier one wins.
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    desc = load_modified(tmp_path / "a", _allow_dots)
    rel = desc.kind("site-discovered").patterns[0].format(site="s1")
    assert desc.kind("site").patterns[0].match(rel) is not None
    assert desc.classify(rel)[0].kind == "site-discovered"
    swapped = load_modified(tmp_path / "b", _swap_discovered_and_site)
    assert swapped.classify(rel)[0].kind == "site"


def test_classifies_site_and_authored_kinds(description):
    rel = description.kind("site").patterns[0].format(site="s1")
    kind, parts = description.classify(rel)
    assert kind.kind == "site" and parts == {"site": "s1"}


def test_local_bound_defaults_site(description):
    rel = description.kind("bound-topology").patterns[1].format(fabric="f")
    assert description.classify(rel)[1] == {"fabric": "f", "site": "local"}


def test_bound_with_site_matches_first_pattern(description):
    rel = description.kind("bound-topology").patterns[0].format(fabric="f", site="s1")
    assert description.classify(rel)[1] == {"fabric": "f", "site": "s1"}


def test_dot_segments_never_classify(tmp_path):
    # Dots (and a leading dot) are allowed in parts here, so only the guard stops a match.
    desc = load_modified(tmp_path, _allow_dots)
    site = desc.kind("site").patterns[0]
    hidden = site.format(site=".s1")
    assert site.match(hidden) == {"site": ".s1"}
    assert desc.classify(hidden) is None
    assert desc.classify(site.format(site="s1").replace("s1.yaml", ".s1.yaml.studio-draft")) is None
    assert desc.classify(".hidden/" + site.format(site="s1")) is None
    assert desc.classify(site.format(site="s1")) is not None


def test_unknown_path_does_not_classify(description):
    assert description.classify("nothing/here.txt") is None


def test_option_like_part_is_refused(description):
    assert description.classify(description.kind("site").patterns[0].format(site="-rf")) is None


def test_missing_description_names_setup(tmp_path):
    with pytest.raises(DescriptionError, match="fabricgym setup"):
        load_description(tmp_path)


def test_other_format_refused(tmp_path):
    install_description(tmp_path)
    path = tmp_path / DESCRIPTION_FILE
    raw = json.loads(path.read_text())
    raw["format"] = 3
    path.write_text(json.dumps(raw))
    with pytest.raises(DescriptionError, match="format 2") as exc:
        load_description(tmp_path)
    assert "format 3" in str(exc.value)


def test_format_1_refused_with_setup_hint(tmp_path):
    install_description(tmp_path)
    path = tmp_path / DESCRIPTION_FILE
    raw = json.loads(path.read_text())
    raw["format"] = 1
    path.write_text(json.dumps(raw))
    with pytest.raises(DescriptionError, match="format 2") as exc:
        load_description(tmp_path)
    assert "format 1" in str(exc.value) and "fabricgym setup" in str(exc.value)


def test_malformed_description_refused(tmp_path):
    (tmp_path / DESCRIPTION_FILE).write_text("{not json")
    with pytest.raises(DescriptionError, match="malformed"):
        load_description(tmp_path)


def test_missing_field_is_malformed(tmp_path):
    (tmp_path / DESCRIPTION_FILE).write_text(json.dumps({"format": 2}))
    with pytest.raises(DescriptionError, match="malformed"):
        load_description(tmp_path)


def test_version_warning(description, monkeypatch):
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "9.9.9")
    message = version_warning(description)
    assert message is not None
    assert "9.9.9" in message and description.fabricgym_version in message


def test_no_version_warning_when_equal(description, monkeypatch):
    monkeypatch.setattr(importlib.metadata, "version", lambda name: description.fabricgym_version)
    assert version_warning(description) is None


def test_optional_argv_group_parses(description):
    argv = description.kind("deployed-topology").producer.argv
    assert argv[-1] == ("--ssh-host", "{ssh_host}")
    assert all(isinstance(a, str) for a in argv[:-1])


def test_command_details(description):
    producer = description.kind("deployed-topology").producer
    assert producer.effect == "changes-lab"
    assert producer.needs_acceptance.exit_code == 3
    assert producer.needs_acceptance.add_argv == ("--yes",)
    ph = producer.placeholders["ssh_host"]
    assert ph.source == "user" and ph.optional and ph.pattern and ph.label
    teardown = description.kind("deployed-topology").teardown
    assert teardown.plan[-1] == "--plan"


def test_field_placeholder(description):
    ph = description.kind("site-discovered").producer.placeholders["credentials"]
    assert ph.source == "field" and ph.kind == "site" and ph.field == "credentials"


def test_kind_inputs_references_staleness(description):
    bound = description.kind("bound-topology")
    assert [(i.kind, i.by, i.optional) for i in bound.inputs][-1] == (
        "site-discovered",
        "parts",
        True,
    )
    assert bound.references[0] == Reference("credentials", "credentials", None)
    assert bound.staleness.batch and bound.staleness.argv[0] == "fabric"
    dep = description.kind("deployed-topology")
    assert dep.staleness.by == "hash" and dep.staleness.field == "bound_source_hash"
    assert description.kind("credentials").secrets == (
        "credentials/*/password",
        "credentials/*/passphrase",
    )


def test_labs_file_and_schema(description):
    labs = description.labs_file()
    assert labs.lab_list.key == "lab_dirs" and labs.lab_list.refuses == ("nesting", "duplicates")
    real = json.loads((description.root / labs.schema).read_text())
    assert description.schema(labs.schema) == real
    assert description.schema(labs.schema) is description.schema(labs.schema)


def test_top_level_fields(description: Description):
    assert description.format == 2
    assert description.lab_dir_subdir == "fabric"
    assert "bound" in description.lab_dir_create
    assert "config/fabricgym.yaml" in description.shipped
    assert description.root.is_dir()


def test_unknown_kind_raises(description):
    with pytest.raises(KeyError):
        description.kind("nope")


def test_load_from_workspace_is_independent(tmp_path: Path):
    install_description(tmp_path)
    assert load_description(tmp_path).root == tmp_path


def _set(path, value):
    def mutate(raw):
        node = raw
        for step in path[:-1]:
            node = node[step]
        node[path[-1]] = value

    return mutate


@pytest.mark.parametrize(
    ("what", "mutate", "kind"),
    [
        ("effect", _set(["kinds", 3, "producer", "effect"], "bogus"), "bound-topology"),
        ("effect", _set(["kinds", 4, "teardown", "effect"], "bogus"), "deployed-topology"),
        (
            "placeholder source",
            _set(["kinds", 4, "producer", "placeholders", "ssh_host", "from"], "bogus"),
            "deployed-topology",
        ),
        ("input source", _set(["kinds", 3, "inputs", 0, "by"], "bogus"), "bound-topology"),
        ("origin", _set(["kinds", 1, "origin"], "bogus"), "site"),
    ],
)
def test_unknown_vocabulary_value_is_refused(tmp_path, what, mutate, kind):
    with pytest.raises(DescriptionError) as exc:
        load_modified(tmp_path, mutate)
    message = str(exc.value)
    assert what in message and repr(kind) in message and "bogus" in message


@pytest.mark.parametrize("bad", [True, 1.5, "1"])
def test_non_integer_format_refused(tmp_path, bad):
    with pytest.raises(DescriptionError, match="format 2"):
        load_modified(tmp_path, _set(["format"], bad))


def test_label_is_no_longer_an_input_source(tmp_path):
    with pytest.raises(DescriptionError, match="input source"):
        load_modified(tmp_path, _set(["kinds", 3, "inputs", 0, "by"], "label"))


@pytest.mark.parametrize("code", [0, -1, "3", True, None])
def test_acceptance_exit_code_must_be_positive_int(tmp_path, code):
    def mutate(raw):
        for k in raw["kinds"]:
            if k.get("producer", {}).get("needs_acceptance"):
                k["producer"]["needs_acceptance"]["exit_code"] = code

    with pytest.raises(DescriptionError, match="exit_code"):
        load_modified(tmp_path, mutate)


def test_bound_kind_has_preview(description):
    preview = description.kind("bound-topology").preview
    assert preview is not None and preview.argv[-1] == "--print"


def test_kind_without_preview_is_none(tmp_path):
    def drop(raw):
        for k in raw["kinds"]:
            k.pop("preview", None)

    assert load_modified(tmp_path, drop).kind("bound-topology").preview is None


def test_the_namespace_changed_exit_code_is_read_from_the_description(description):
    assert description.plugin_namespace_changed_exit == 4


def test_a_description_without_exit_codes_still_parses(tmp_path):
    desc = load_modified(tmp_path, lambda raw: raw.pop("exit_codes", None))
    assert desc.plugin_namespace_changed_exit is None


@pytest.mark.parametrize("bad", [0, -1, True, "4"])
def test_a_malformed_namespace_exit_code_is_refused(tmp_path, bad):
    with pytest.raises(DescriptionError, match="plugin_namespace_changed"):
        load_modified(
            tmp_path, lambda raw: raw.__setitem__("exit_codes", {"plugin_namespace_changed": bad})
        )


def test_nested_reference_parsed(description):
    refs = {r.path: r for r in description.kind("fabric-spec").references}
    assert refs["roles/*/profile"] == Reference("profile", "roles/*/profile", None)


def test_entry_reference_parsed(description):
    refs = {r.path: r for r in description.kind("site").references}
    entry = refs["nodes/*/gnmi/credential_ref"]
    assert (entry.kind, entry.entry_of) == ("credentials", "credentials")
    assert refs["credentials"].entry_of is None


def test_choices_parsed(description):
    spec = description.kind("fabric-spec")
    assert Choice("roles/*/nos", "nos") in spec.choices
    assert Choice("topology", "templates") in spec.choices
    assert description.kind("profile").choices == (Choice("kind", "nos-kinds"),)
    assert description.kind("credentials").choices == (
        Choice("credentials/*/method", "credential-methods"),
    )


def test_unknown_choice_source_is_kept(tmp_path):
    def mutate(raw):
        kind = next(k for k in raw["kinds"] if k["kind"] == "profile")
        kind["choices"] = [{"path": "kind", "source": "brand-new-source"}]

    desc = load_modified(tmp_path, mutate)
    assert desc.kind("profile").choices == (Choice("kind", "brand-new-source"),)


def test_lab_commands_parsed(description):
    assert set(description.lab_commands) == {"status", "choices", "init", "remove"}
    status = description.lab_commands["status"]
    assert status.argv == ("lab", "status", "--lab-dir", "{lab}", "--json")
    assert status.effect == "local"
