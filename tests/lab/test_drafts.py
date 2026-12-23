"""Drafts beside the file, validation with line numbers, and Save gated on the schema."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest

from fabricgym_studio.lab.drafts import (
    ConflictError,
    InvalidError,
    discard_draft,
    draft_path,
    file_sha,
    read_draft,
    save,
    validate,
    write_draft,
)

SCHEMA: dict[str, Any] = {
    "type": ["object", "null"],
    "required": ["name"],
    "properties": {
        "name": {"type": "string"},
        "kind": {"enum": ["a", "b"]},
        "nested": {"type": "object", "properties": {"n": {"type": "integer"}}},
    },
}


def test_draft_name_is_hidden_and_not_yaml(tmp_path: Path) -> None:
    assert draft_path(tmp_path / "s.yaml").name == ".s.yaml.studio-draft"


def test_draft_round_trip_and_discard(tmp_path: Path) -> None:
    f = tmp_path / "s.yaml"
    assert read_draft(f) is None
    write_draft(f, "name: x\n")
    write_draft(f, "name: y\n")
    assert read_draft(f) == "name: y\n"
    assert [p.name for p in tmp_path.iterdir()] == [".s.yaml.studio-draft"]  # no temp left
    discard_draft(f)
    discard_draft(f)  # discarding nothing is fine
    assert read_draft(f) is None


def test_validate_reports_schema_error_line(tmp_path: Path) -> None:
    issues = validate("name: x\n\nkind: zzz\n", SCHEMA)
    assert [i.line for i in issues] == [3]
    assert "zzz" in issues[0].message


def test_validate_nested_error_line() -> None:
    issues = validate("name: x\nnested:\n  n: one\n", SCHEMA)
    assert [i.line for i in issues] == [3]


def test_validate_missing_required_at_root_has_no_line() -> None:
    issues = validate("kind: a\n", SCHEMA)
    assert len(issues) == 1 and issues[0].line is None


def test_validate_missing_required_below_root_uses_parent_line() -> None:
    schema = {"properties": {"nested": {"required": ["n"]}}}
    issues = validate("x: 1\nnested:\n  m: 1\n", schema)
    assert [i.line for i in issues] == [2]


def test_validate_reports_parse_error() -> None:
    issues = validate("name: [unclosed\n", SCHEMA)
    assert len(issues) == 1 and issues[0].line is not None


def test_validate_reports_duplicate_key_as_parse_error() -> None:
    issues = validate("name: a\nname: b\n", SCHEMA)
    assert [i.line for i in issues] == [2]


def test_validate_json_parse_error() -> None:
    issues = validate('{"a": 1,\n "b" }', None, json_file=True)
    assert len(issues) == 1 and issues[0].line == 2


def test_validate_json_schema_error_has_no_line() -> None:
    issues = validate('{"name": 3}', SCHEMA, json_file=True)
    assert len(issues) == 1 and issues[0].line is None


def test_validate_empty_yaml_goes_to_schema_as_null() -> None:
    assert validate("", SCHEMA) == []
    assert validate("# only a comment\n", SCHEMA) == []
    strict = {"type": "object"}
    assert len(validate("", strict)) == 1  # the schema decides, nothing coerces None to {}


def test_validate_without_schema_only_parses() -> None:
    assert validate("a: 1\n", None) == []
    assert validate("a: [\n", None) != []


def test_save_refuses_invalid(tmp_path: Path) -> None:
    f = tmp_path / "s.yaml"
    f.write_text("name: x\n")
    write_draft(f, "kind: zzz\n")
    with pytest.raises(InvalidError) as err:
        save(f, "kind: zzz\n", base_sha=file_sha(f), schema=SCHEMA)
    assert err.value.issues
    assert f.read_text() == "name: x\n"
    assert read_draft(f) == "kind: zzz\n"


def test_save_refuses_when_disk_changed(tmp_path: Path) -> None:
    f = tmp_path / "s.yaml"
    f.write_text("name: x\n")
    base = file_sha(f)
    write_draft(f, "name: mine\n")
    f.write_text("name: theirs\n")  # edited by hand while the draft was open
    with pytest.raises(ConflictError) as err:
        save(f, "name: mine\n", base_sha=base, schema=SCHEMA)
    assert err.value.disk_text == "name: theirs\n"
    assert f.read_text() == "name: theirs\n"
    assert read_draft(f) == "name: mine\n"


def test_save_new_file_refuses_when_it_now_exists(tmp_path: Path) -> None:
    f = tmp_path / "s.yaml"
    f.write_text("name: other\n")
    with pytest.raises(ConflictError) as err:
        save(f, "name: mine\n", base_sha="", schema=SCHEMA)
    assert err.value.disk_text == "name: other\n"
    assert f.read_text() == "name: other\n"


def test_save_creates_new_file(tmp_path: Path) -> None:
    f = tmp_path / "s.yaml"
    result = save(f, "name: x\n", base_sha="", schema=SCHEMA)
    assert f.read_text() == "name: x\n"
    assert result.sha == file_sha(f)


def test_save_writes_atomically_and_drops_draft(tmp_path: Path) -> None:
    f = tmp_path / "s.yaml"
    f.write_text("name: x\n")
    f.chmod(0o600)
    write_draft(f, "name: y\n")
    result = save(f, "name: y\n", base_sha=file_sha(f), schema=SCHEMA)
    assert f.read_text() == "name: y\n"
    assert result.sha == file_sha(f)
    assert read_draft(f) is None
    assert stat.S_IMODE(f.stat().st_mode) == 0o600  # permission bits kept
    assert [p.name for p in tmp_path.iterdir()] == ["s.yaml"]  # no temp files left


def test_save_through_symlink_keeps_the_link(tmp_path: Path) -> None:
    target = tmp_path / "real.yaml"
    target.write_text("name: x\n")
    link = tmp_path / "link.yaml"
    link.symlink_to(target)
    save(link, "name: y\n", base_sha=file_sha(link), schema=SCHEMA)
    assert link.is_symlink() and target.read_text() == "name: y\n"


def test_file_sha_of_missing_is_empty(tmp_path: Path) -> None:
    assert file_sha(tmp_path / "nope") == ""
    assert os.path.exists(tmp_path)


def test_validate_uses_yaml_1_1_scalars_like_core() -> None:
    # core loads with PyYAML (YAML 1.1): `yes` is a boolean there, a string in YAML 1.2
    assert len(validate("name: yes\n", SCHEMA)) == 1
    assert len(validate("name: 0755\n", SCHEMA)) == 1  # an octal integer in 1.1


def test_validate_deep_nesting_is_an_issue_not_a_crash() -> None:
    issues = validate("a: " + "[" * 100_000 + "]" * 100_000 + "\n", SCHEMA)
    assert len(issues) == 1


def test_validate_refuses_oversized_text() -> None:
    issues = validate("name: " + "x" * (1024 * 1024), SCHEMA)
    assert [i.message for i in issues] == ["file too large to validate"]
    assert validate("{" + "x" * (1024 * 1024), None, json_file=True)[0].message == (
        "file too large to validate"
    )


def test_save_validates_before_checking_the_disk(tmp_path: Path) -> None:
    f = tmp_path / "s.yaml"
    f.write_text("name: x\n")
    with pytest.raises(InvalidError):
        save(f, "kind: zzz\n", base_sha="stale", schema=SCHEMA)


def test_save_creates_missing_parent_directories(tmp_path: Path) -> None:
    f = tmp_path / "new" / "dir" / "s.yaml"
    save(f, "name: x\n", base_sha="", schema=SCHEMA)
    assert f.read_text() == "name: x\n"


def test_writes_are_fsynced_before_the_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    real_replace = os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: events.append("fsync"))

    def replace(src: Any, dst: Any) -> None:
        events.append("replace")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    f = tmp_path / "s.yaml"
    write_draft(f, "name: x\n")
    assert events == ["fsync", "replace"]
    events.clear()
    save(f, "name: x\n", base_sha="", schema=SCHEMA)
    assert events == ["fsync", "replace"]


def test_validate_stringifies_non_string_keys_like_json() -> None:
    schema = {"patternProperties": {"^a": {"type": "string"}}, "additionalProperties": False}
    issues = validate("2: x\nyes: y\na: z\n", schema)  # int and bool keys
    assert [i.message for i in issues] == ["'2', 'True' do not match any of the regexes: '^a'"]


def test_validate_reports_keys_that_collide_once_stringified() -> None:
    issues = validate("a: 1\nn:\n  1: x\n  '1': y\n", None)
    assert len(issues) == 1
    assert issues[0].line == 4 and "'1'" in issues[0].message


def test_plain_text_is_not_parsed_and_saves(tmp_path: Path) -> None:
    text = "router bgp {{ asn }}: [not yaml\n"
    assert validate(text, None) != []
    assert validate(text, None, plain=True) == []
    target = tmp_path / "r1.conf.tmpl"
    target.write_text("old\n")
    with pytest.raises(InvalidError):
        save(target, text, base_sha=file_sha(target), schema=None)
    save(target, text, base_sha=file_sha(target), schema=None, plain=True)
    assert target.read_text() == text


def test_draft_takes_the_owner_files_mode(tmp_path: Path) -> None:
    f = tmp_path / "creds.yaml"
    f.write_text("name: x\n")
    f.chmod(0o600)
    write_draft(f, "name: y\n")
    assert stat.S_IMODE(draft_path(f).stat().st_mode) == 0o600


def test_draft_of_a_missing_file_is_private(tmp_path: Path) -> None:
    f = tmp_path / "new.yaml"
    write_draft(f, "name: y\n")
    assert stat.S_IMODE(draft_path(f).stat().st_mode) == 0o600


def test_a_value_on_the_line_above_is_named_in_mapping_values_not_allowed() -> None:
    """A credential entry's name typed after its key's colon (`name: eos`) puts a value
    there, so the indented `method:` below cannot belong to it. YAML says only "mapping values
    are not allowed here", on the `method:` line: the problem names the line above and why."""
    text = "credentials:\n  name: eos\n    method: password\n"
    (issue,) = validate(text, None)
    assert issue.line == 3
    assert issue.message.startswith("mapping values are not allowed here")
    assert "line 2 (name:) has a value after its colon" in issue.message
    assert "before the colon" in issue.message
    # Only the key is named: the value could be a secret the editor masks.
    secret = validate("credentials:\n  a:\n    password: hunter2\n      x: 1\n", None)[0]
    assert "line 3 (password:)" in secret.message and "hunter2" not in secret.message


def test_mapping_values_not_allowed_without_a_value_above_is_left_alone() -> None:
    (issue,) = validate("a: b: c\n", None)
    assert issue.message == "mapping values are not allowed here"


CREDS_SCHEMA = json.loads(
    (Path(__file__).parents[1] / "fixtures/lab/fabric/schemas/credentials.json").read_text()
)
CREDS_SECRETS = ("credentials/*/password", "credentials/*/passphrase")


def _creds(text: str) -> list[str]:
    return [f"{i.line}: {i.message}" for i in validate(text, CREDS_SCHEMA, secrets=CREDS_SECRETS)]


def test_an_entry_with_no_method_says_which_methods_there_are() -> None:
    """A store entry is a oneOf of kinds picked by `method`: with it empty the problem is the
    method, listed from the schema, not "does not match the allowed forms"."""
    text = "credentials:\n  eos:\n    method:\n    username:\n    password:\n"
    assert _creds(text) == ["3: method must be one of: gnmi_mtls, password, ssh_agent, ssh_key"]
    assert _creds("credentials:\n  eos:\n    username: admin\n") == [
        "2: method must be one of: gnmi_mtls, password, ssh_agent, ssh_key"
    ]


def test_an_entry_with_its_method_reports_that_kinds_problems() -> None:
    text = "credentials:\n  eos:\n    method: ssh_key\n    username: admin\n"
    assert _creds(text) == ["2: 'key_path' is a required property"]
    # A secret's own problem still never quotes the value.
    bad = "credentials:\n  eos:\n    method: password\n    username: admin\n    password: 12345\n"
    (msg,) = _creds(bad)
    assert msg == "5: must be of type string" and "12345" not in msg


def test_a_blank_field_is_called_empty() -> None:
    """Picking a method adds its fields blank: "None is not of type 'string'" (and, for a
    secret, "must be of type string") said it in schema terms."""
    text = "credentials:\n  eos:\n    method: password\n    username:\n    password:\n"
    assert _creds(text) == ["4: username is empty", "5: password is empty"]


def test_a_field_left_from_another_method_is_flagged_on_its_line() -> None:
    """Changing the method keeps fields with values; if left, each is flagged where it is,
    by name (never by value), as the loader would refuse it."""
    text = (
        "credentials:\n  eos:\n    method: ssh_key\n    username: admin\n"
        "    key_path: k\n    password: pw\n"
    )
    assert _creds(text) == ["6: password is not a field of method ssh_key: remove it"]
