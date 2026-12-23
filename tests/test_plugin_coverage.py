from __future__ import annotations

import logging
from typing import Any

import pytest

from fabricgym_studio import plugin_coverage
from fabricgym_studio.plugin_coverage import PLUGINS_DOCS_URL, AffectedPlugin, affected_plugins


def _manifest(
    owners: dict[str, str | None] | None = None,
    packages: dict[str, str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    m: dict[str, Any] = {
        "environment": {
            "plugins": [
                {"name": n, "version": v, "editable": False} for n, v in (packages or {}).items()
            ]
        },
    }
    if owners is not None:
        m["plugin_owners"] = owners
    m.update(extra)
    return m


@pytest.fixture(autouse=True)
def _reset_log_guard() -> None:
    plugin_coverage._warned_versions.clear()


def test_docs_url() -> None:
    assert PLUGINS_DOCS_URL.endswith("fabricgym_studio/docs/usage.md#plugins")


def test_missing_owner_is_reported() -> None:
    m = _manifest(owners={"acme.pairs": "acme-pairs"}, packages={"acme-pairs": "0.11.0"})
    assert affected_plugins(m, {}, frozenset()) == (
        AffectedPlugin("missing", "acme-pairs", "acme.pairs", "0.11.0", None),
    )


def test_owner_absent_from_environment_is_missing_with_no_version() -> None:
    m = _manifest(owners={"acme.pairs": "acme-pairs"}, packages={})
    assert affected_plugins(m, {}, frozenset()) == (
        AffectedPlugin("missing", "acme-pairs", "acme.pairs", None, None),
    )


def test_same_major_is_fine() -> None:
    m = _manifest(owners={"acme.x": "acme"}, packages={"acme": "1.2.0"})
    assert affected_plugins(m, {"acme": "1.9.3"}, frozenset()) == ()


def test_an_older_major_in_studio_is_incompatible() -> None:
    m = _manifest(owners={"acme.x": "acme"}, packages={"acme": "2.0.0"})
    assert affected_plugins(m, {"acme": "1.9.3"}, frozenset()) == (
        AffectedPlugin("incompatible", "acme", "acme.x", "2.0.0", "1.9.3"),
    )


def test_zero_x_minor_counts_as_major() -> None:
    m = _manifest(owners={"acme.x": "acme"}, packages={"acme": "0.11.0"})
    assert affected_plugins(m, {"acme": "0.10.0"}, frozenset()) == (
        AffectedPlugin("incompatible", "acme", "acme.x", "0.11.0", "0.10.0"),
    )


def test_a_newer_major_in_studio_reads_an_older_run() -> None:
    m = _manifest(owners={"acme.x": "acme"}, packages={"acme": "1.9.3"})
    assert affected_plugins(m, {"acme": "2.0.0"}, frozenset()) == ()


def test_a_newer_zero_x_minor_in_studio_reads_an_older_run() -> None:
    m = _manifest(owners={"acme.x": "acme"}, packages={"acme": "0.11.0"})
    assert affected_plugins(m, {"acme": "0.12.0"}, frozenset()) == ()


def test_dev_build_compares_on_release() -> None:
    m = _manifest(owners={"acme.x": "acme"}, packages={"acme": "0.11.0.dev0"})
    assert affected_plugins(m, {"acme": "0.11.0"}, frozenset()) == ()


def test_distribution_names_are_normalized() -> None:
    m = _manifest(owners={"acme.x": "Acme_Pairs"}, packages={"Acme_Pairs": "1.0.0"})
    assert affected_plugins(m, {"acme-pairs": "1.0.0"}, frozenset()) == ()


def test_core_owner_never_reported() -> None:
    m = _manifest(owners={"fabricgym.callback": "fabricgym"}, packages={"fabricgym": "0.20.0"})
    assert affected_plugins(m, {}, frozenset()) == ()


def test_unowned_namespace_checked_by_installed_namespaces() -> None:
    m = _manifest(owners={"acme.x": None})
    assert affected_plugins(m, {}, frozenset({"acme.x"})) == ()
    assert affected_plugins(m, {}, frozenset()) == (
        AffectedPlugin("namespace", None, "acme.x", None, None),
    )


def test_unowned_core_namespace_always_covered() -> None:
    m = _manifest(owners={"fabricgym.callback": None})
    assert affected_plugins(m, {}, frozenset()) == ()


def test_older_run_uses_namespaces() -> None:
    m = {
        "artifacts": {"plugins": {"acme.x": {}, "fabricgym.callback": {}}},
        "plugin_artifacts": {"acme.y.uuid": {}},
    }
    assert affected_plugins(m, {}, frozenset()) == (
        AffectedPlugin("namespace", None, "acme.x", None, None),
        AffectedPlugin("namespace", None, "acme.y", None, None),
    )


def test_installed_workload_only_namespace_is_covered() -> None:
    m = {"artifacts": {"plugins": {"acme.x": {}}}}
    assert affected_plugins(m, {}, frozenset({"acme.x"})) == ()


@pytest.mark.parametrize("m", [None, {}, "junk", [], {"plugin_owners": "junk"}, {"artifacts": 3}])
def test_no_manifest_no_banner(m: Any) -> None:
    assert affected_plugins(m, {}, frozenset()) == ()


def test_several_affected_sorted() -> None:
    m = _manifest(
        owners={
            "zed.b": "zed",
            "acme.z": "acme",
            "acme.a": "acme",
            "loose.n": None,
            "beta.q": "beta",
        },
        packages={"zed": "1.0.0", "acme": "1.0.0", "beta": "2.0.0"},
    )
    got = affected_plugins(m, {"beta": "1.0.0"}, frozenset())
    assert [(a.package, a.namespace, a.kind) for a in got] == [
        (None, "loose.n", "namespace"),
        ("acme", "acme.a", "missing"),
        ("beta", "beta.q", "incompatible"),
        ("zed", "zed.b", "missing"),
    ]


def test_unparsable_version_is_treated_as_compatible(caplog: pytest.LogCaptureFixture) -> None:
    m = _manifest(owners={"acme.x": "acme"}, packages={"acme": "not a version"})
    with caplog.at_level(logging.WARNING, logger="fabricgym_studio.plugin_coverage"):
        assert affected_plugins(m, {"acme": "1.0.0"}, frozenset()) == ()
        assert affected_plugins(m, {"acme": "1.0.0"}, frozenset()) == ()
    assert len([r for r in caplog.records if "not a version" in r.getMessage()]) == 1


def test_a_run_namespace_inside_an_installed_one_is_not_missing() -> None:
    m = _manifest(owners={"otg.ccl": None})
    assert affected_plugins(m, {}, frozenset({"otg"})) == ()
    assert affected_plugins(m, {}, frozenset({"otgx"})) == (
        AffectedPlugin("namespace", None, "otg.ccl", None, None),
    )


def test_a_legacy_run_namespace_inside_an_installed_one_is_not_missing() -> None:
    m = {"plugin_artifacts": {"otg.ccl.sweep": {}}}
    assert affected_plugins(m, {}, frozenset({"otg"})) == ()
