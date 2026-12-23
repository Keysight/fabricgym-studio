"""Decide which of a run's plugins Studio is missing.

Feeds the "made with a plugin Studio doesn't have" banners. Pure: the caller
passes what Studio has installed.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

from fabricgym.runs import namespace_installed, plugin_provenance
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

PLUGINS_DOCS_URL: Final = (
    "https://github.com/Keysight/fabricgym-studio/blob/main/fabricgym_studio/docs/usage.md#plugins"
)

_CORE_DISTRIBUTION: Final = "fabricgym"
_CORE_PREFIX: Final = "fabricgym."

_log = logging.getLogger(__name__)
# Version strings already logged as unparsable; one log line per string per process.
_warned_versions: set[str] = set()


@dataclass(frozen=True)
class AffectedPlugin:
    kind: Literal["missing", "incompatible", "namespace"]
    package: str | None
    namespace: str
    run_version: str | None
    studio_version: str | None


def _major(version: str) -> tuple[int, ...] | None:
    """Compatibility key: `release[:2]` for 0.x, else `release[:1]`; None if unparsable."""
    try:
        release = Version(version).release
    except InvalidVersion:
        if version not in _warned_versions:
            _warned_versions.add(version)
            _log.warning("Cannot parse plugin version %r; treating it as compatible", version)
        return None
    return release[:2] if release[0] == 0 else release[:1]


def affected_plugins(
    manifest: Mapping[str, Any] | None,
    installed: Mapping[str, str],
    namespaces: frozenset[str],
) -> tuple[AffectedPlugin, ...]:
    """The run's plugins Studio lacks, one per package, sorted by (package, namespace).

    `installed` maps distribution name to version; `namespaces` is what Studio
    has installed by namespace. A manifest that is None or malformed yields ().
    """
    if not isinstance(manifest, Mapping):
        return ()
    try:
        found = _affected(manifest, installed, namespaces)
    except (TypeError, AttributeError, ValueError):
        _log.debug("Unreadable run manifest; no plugin banner", exc_info=True)
        return ()
    return tuple(sorted(found, key=lambda a: (a.package or "", a.namespace)))


def _affected(
    manifest: Mapping[str, Any],
    installed: Mapping[str, str],
    namespaces: frozenset[str],
) -> list[AffectedPlugin]:
    have: dict[str, str] = {canonicalize_name(n): v for n, v in installed.items()}
    provenance = plugin_provenance(manifest)
    if provenance is None:
        return [
            AffectedPlugin("namespace", None, ns, None, None)
            for ns in sorted(_legacy_namespaces(manifest))
            if not _covered(ns, namespaces)
        ]

    run_versions: dict[str, str] = {
        canonicalize_name(p.name): p.version for p in provenance.packages
    }
    names: dict[str, str] = {}  # canonical package name -> display name
    first_ns: dict[str, str] = {}  # canonical package name -> first namespace
    found: list[AffectedPlugin] = []
    for ns in sorted(provenance.owners):
        owner = provenance.owners[ns]
        if owner is None:
            if not _covered(ns, namespaces):
                found.append(AffectedPlugin("namespace", None, ns, None, None))
            continue
        canonical = canonicalize_name(owner)
        if canonical == _CORE_DISTRIBUTION:
            continue
        names.setdefault(canonical, owner)
        first_ns.setdefault(canonical, ns)

    for pkg, name in names.items():
        run_version = run_versions.get(pkg)
        studio_version = have.get(pkg)
        if studio_version is None:
            found.append(AffectedPlugin("missing", name, first_ns[pkg], run_version, None))
        elif run_version is not None and _incompatible(run_version, studio_version):
            found.append(
                AffectedPlugin("incompatible", name, first_ns[pkg], run_version, studio_version)
            )
    return found


def _incompatible(run_version: str, studio_version: str) -> bool:
    """Studio's plugin is a major version behind the run's; a newer one reads older runs."""
    run, studio = _major(run_version), _major(studio_version)
    return run is not None and studio is not None and studio < run


def _covered(namespace: str, namespaces: frozenset[str]) -> bool:
    return namespace.startswith(_CORE_PREFIX) or namespace_installed(namespace, namespaces)


def _legacy_namespaces(manifest: Mapping[str, Any]) -> set[str]:
    """Namespaces an older run recorded: `artifacts.plugins` keys and the
    `vendor.name` prefix of each `plugin_artifacts` key."""
    out: set[str] = set()
    artifacts = manifest.get("artifacts")
    if isinstance(artifacts, Mapping):
        plugins = artifacts.get("plugins")
        if isinstance(plugins, Mapping):
            out.update(k for k in plugins if isinstance(k, str))
    plugin_artifacts = manifest.get("plugin_artifacts")
    if isinstance(plugin_artifacts, Mapping):
        for key in plugin_artifacts:
            parts = key.split(".") if isinstance(key, str) else []
            if len(parts) >= 2:
                out.add(".".join(parts[:2]))
    return out
