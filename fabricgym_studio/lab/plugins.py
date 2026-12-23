"""Plugin-provided files for a lab's sites: core's ``fabricgym.site_files`` entry points.

Core defines the contract (``fabricgym.methodologies.SITE_FILES_GROUP``): a callable named for a
site's ``plugins.<name>`` block, given the site file's absolute path and that block, returning the
files the block names. The studio calls it and checks the reply with core's
``site_files_problem``; what follows (timeouts, files outside the lab) is the studio's policy.

Hooks are third-party code, so each call runs in a daemon worker thread and the studio waits at
most ``timeout_s`` for it. A Python thread cannot be killed: on timeout the thread is abandoned
and keeps running (and holding whatever it holds) until it returns on its own; its late result
is discarded. The page is never blocked on it. Loading an entry point (``discover_hooks``) imports
the plugin's code unbounded and in-process: a plugin that hangs at import hangs the studio.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import yaml
from fabricgym.methodologies import SITE_FILES_GROUP, site_files_problem

from fabricgym_studio.lab.labs import Lab
from fabricgym_studio.lab.pipelines import LabFile

GROUP = SITE_FILES_GROUP

# The key in a site file (from core's site model) that holds one block per plugin. It names a
# key inside the file, not a path; the hook's entry-point name is that block's key.
PLUGINS_KEY = "plugins"

Hook = Callable[[str, dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class PluginFile:
    path: Path
    kind: str
    label: str
    origin: str
    schema: dict[str, Any] | None
    plugin: str
    site: Path
    inside_lab: bool


def discover_hooks() -> tuple[dict[str, Hook], list[str]]:
    """The installed hooks by name, and a warning for each one that fails to load."""
    hooks: dict[str, Hook] = {}
    warnings: list[str] = []
    for ep in entry_points(group=GROUP):
        try:
            hooks[ep.name] = ep.load()
        except Exception as exc:
            warnings.append(f"plugin {ep.name}: could not be loaded ({exc})")
    return hooks, warnings


def _blocks(site: LabFile) -> dict[str, Any]:
    try:
        data = yaml.safe_load(site.path.read_text())
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    blocks = data.get(PLUGINS_KEY) if isinstance(data, dict) else None
    return blocks if isinstance(blocks, dict) else {}


class _Call:
    """One hook call in a daemon thread; ``wait`` returns False if it did not finish in time."""

    def __init__(self, hook: Hook, site_path: str, block: dict[str, Any]) -> None:
        self.reply: Any = None
        self.error: BaseException | None = None
        self._done = threading.Event()
        self._thread = threading.Thread(
            target=self._run, args=(hook, site_path, block), daemon=True
        )
        self._thread.start()

    def _run(self, hook: Hook, site_path: str, block: dict[str, Any]) -> None:
        try:
            self.reply = hook(site_path, block)
        except BaseException as exc:  # a hook may raise anything; none may escape the thread
            self.error = exc
        finally:
            self._done.set()

    def wait(self, timeout_s: float) -> bool:
        return self._done.wait(timeout_s)


def _inside(path: Path, root: Path) -> bool:
    return Path(os.path.realpath(path)).is_relative_to(root)


def plugin_files(
    lab: Lab,
    sites: list[LabFile],
    hooks: dict[str, Hook],
    *,
    timeout_s: float = 5.0,
) -> tuple[list[PluginFile], dict[str, dict[str, Any]], list[str]]:
    """Call each hook once per site whose ``plugins`` mapping has its block.

    Returns the plugins' files, the block schemas by plugin name (the first site's wins), and
    warnings. A hook that raises, exceeds ``timeout_s`` or replies off-contract yields one warning
    naming the plugin and the site and nothing else from that call. All calls start together, so
    the wait is bounded by about ``timeout_s`` in total, not per call. A file whose resolved path
    leaves the lab has ``inside_lab`` False and is read-only.
    """
    root = Path(os.path.realpath(lab.root))
    calls: list[tuple[str, LabFile, _Call]] = []
    for site in sites:
        for name, block in _blocks(site).items():
            hook = hooks.get(name)
            if hook is None or not isinstance(block, dict):
                continue
            calls.append((name, site, _Call(hook, str(site.path), block)))

    files: list[PluginFile] = []
    schemas: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    deadline = time.monotonic() + timeout_s
    for name, site, call in calls:
        who = f"plugin {name} for {site.rel}"
        if not call.wait(max(0.0, deadline - time.monotonic())):
            warnings.append(f"{who}: timed out after {timeout_s:g}s")
        elif call.error is not None:
            warnings.append(f"{who}: failed ({call.error})")
        elif (problem := site_files_problem(call.reply, name)) is not None:
            warnings.append(f"{who}: reply does not match the contract ({problem})")
        else:
            for item in call.reply["files"]:
                path = Path(item["path"])
                files.append(
                    PluginFile(
                        path=path,
                        kind=item["kind"],
                        label=item["label"],
                        origin=item["origin"],
                        schema=item["schema"],
                        plugin=name,
                        site=site.path,
                        inside_lab=_inside(path, root),
                    )
                )
            if call.reply["block_schema"] is not None:
                schemas.setdefault(name, call.reply["block_schema"])
    return files, schemas, warnings


def site_schema_with_blocks(
    base: dict[str, Any], block_schemas: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """``base`` with each block schema set at ``properties.plugins.properties.<name>``.

    ``base`` is not modified.
    """
    schema = dict(base)
    props = dict(schema.get("properties", {}))
    plugins = dict(props.get(PLUGINS_KEY, {}))
    plugins.setdefault("type", "object")
    plugins["properties"] = {**plugins.get("properties", {}), **block_schemas}
    props[PLUGINS_KEY] = plugins
    schema["properties"] = props
    return schema
