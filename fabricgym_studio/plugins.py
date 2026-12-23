"""Install and remove Studio plugins by rewriting Studio's own install.

A uv tool install replaces its whole environment on every ``uv tool install``,
so adding one plugin means repeating Studio's spec and every existing
``--with``. The requirements come from the structured ``uv-receipt.toml`` in
the tool environment, never from ``uv tool list`` output."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, Literal

from fabricgym.runs import PluginPackage, installed_plugin_packages
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

InstallKind = Literal["uv-tool", "environment", "clone"]

STUDIO = "fabricgym-studio"
RESTART_HINT = "Restart Studio to load the change: fabricgym-studio stop && fabricgym-studio start"
# A clone's .venv keeps hand-installed packages through `uv run` and the just
# recipes (both sync inexactly) but not through a plain `uv sync`, which removes
# anything off the lockfile.
CLONE_NOTE = (
    "Plugins added in a clone survive `just setup`, `just dev-link` and `just unlink`, "
    "but a plain `uv sync` removes them; add them again afterwards."
)

_SOURCE_KEYS = ("git", "directory", "editable", "path", "url")
_REQUIREMENT_KEYS = {"name", "specifier", "extras", *_SOURCE_KEYS}
# The receipt's [tool] keys; any other is a setting the reinstall would drop.
_TOOL_KEYS = {"requirements", "constraints", "overrides", "python", "entrypoints"}
CORE = "fabricgym"


@dataclass(frozen=True)
class ToolSpec:
    """One requirement of Studio's tool install. ``spec`` is what follows
    ``--with`` (or Studio's own positional spec); when ``editable`` it is a path
    passed with ``--with-editable`` (or ``--editable``)."""

    name: str
    spec: str
    editable: bool = False

    @classmethod
    def parse(cls, spec: str) -> ToolSpec:
        """A spec typed by the user (always a plain ``--with`` spec)."""
        return cls(spec_name(spec), spec)


class PluginsError(Exception):
    """A plugins command that cannot proceed; the message says why and what to do."""


def _receipt_path() -> Path:
    return Path(sys.prefix, "uv-receipt.toml")


def install_kind() -> InstallKind:
    """``uv-tool`` when the interpreter's prefix holds a uv receipt, ``clone`` when it
    is a clone's ``.venv``, else ``environment``."""
    if _receipt_path().exists():
        return "uv-tool"
    prefix = Path(sys.prefix)
    pyproject = prefix.parent / "pyproject.toml"
    if prefix.name == ".venv" and pyproject.is_file():
        try:
            project = tomllib.loads(pyproject.read_text()).get("project", {})
        except (OSError, ValueError):
            return "environment"
        if project.get("name") == STUDIO:
            return "clone"
    return "environment"


def _read_receipt() -> dict[str, Any]:
    path = _receipt_path()
    try:
        tool = tomllib.loads(path.read_text())["tool"]
    except (OSError, ValueError, KeyError) as exc:
        raise _receipt_error(f"cannot read it ({exc})") from exc
    if not isinstance(tool, dict):
        raise _receipt_error("its [tool] table is not a table")
    return tool


def _receipt_error(why: str) -> PluginsError:
    return PluginsError(
        f"Cannot read Studio's install record {_receipt_path()}: {why}. "
        "Run `uv tool list --show-with` to see what is installed."
    )


def _unsupported(entry: Any, why: str) -> PluginsError:
    return PluginsError(
        f"Studio's install record {_receipt_path()} has an unsupported entry {entry!r} ({why}). "
        "Run `uv tool list --show-with` to see what is installed."
    )


def _git_spec(entry: dict[str, Any], git: str) -> str:
    url, _, query = git.partition("?")
    if "#" in url or "#" in query:
        raise _unsupported(entry, "a git url with a fragment")
    if not query:
        return f"git+{url}"
    key, _, rev = query.partition("=")
    if key != "rev" or not rev or "&" in rev:
        raise _unsupported(entry, "a git url with options other than rev")
    return f"git+{url}@{rev}"


def _spec_from_entry(entry: Any) -> ToolSpec:
    """Rebuild one receipt requirement as the spec uv recorded it from."""
    if not isinstance(entry, dict) or "name" not in entry:
        raise _unsupported(entry, "no package name")
    unknown = set(entry) - _REQUIREMENT_KEYS
    if unknown:
        raise _unsupported(entry, f"unknown keys {sorted(unknown)}")
    sources = [k for k in _SOURCE_KEYS if k in entry]
    if len(sources) > 1:
        raise _unsupported(entry, f"several sources {sources}")
    name = str(entry["name"])
    extras = entry.get("extras") or []
    named = f"{name}{'[' + ','.join(extras) + ']' if extras else ''}"
    if not sources:
        return ToolSpec(canonicalize_name(name), f"{named}{entry.get('specifier', '')}")
    if "specifier" in entry:
        raise _unsupported(entry, "a version specifier on a direct source")
    source = sources[0]
    value = str(entry[source])
    if source == "editable":
        if extras:
            raise _unsupported(entry, "extras on an editable install")
        return ToolSpec(canonicalize_name(name), value, editable=True)
    if source == "git":
        url = _git_spec(entry, value)
    elif source in ("directory", "path"):
        url = Path(value).absolute().as_uri()
    else:
        url = value
    return ToolSpec(canonicalize_name(name), f"{named} @ {url}")


def tool_requirements() -> tuple[ToolSpec, list[ToolSpec]]:
    """Studio's own requirement, exactly as the receipt records it, and the
    ``--with`` requirements."""
    entries = _read_receipt().get("requirements")
    if not isinstance(entries, list) or not entries:
        raise _receipt_error("it lists no requirements")
    specs = [_spec_from_entry(e) for e in entries]
    if specs[0].name != STUDIO:
        raise _receipt_error(f"its first requirement is not {STUDIO}")
    return specs[0], specs[1:]


def tool_resolution() -> tuple[list[str], list[str]]:
    """The receipt's constraints and overrides, which every reinstall replays: a
    tool installed with ``--overrides`` (say, core from a local checkout) needs
    them again to resolve."""
    tool = _read_receipt()
    unknown = set(tool) - _TOOL_KEYS
    if unknown:
        raise _receipt_error(
            f"it records settings this command cannot carry over {sorted(unknown)}"
        )
    found: list[list[str]] = []
    for key in ("constraints", "overrides"):
        entries = tool.get(key) or []
        if not isinstance(entries, list):
            raise _receipt_error(f"its {key} is not a list")
        specs = []
        for entry in entries:
            spec = _spec_from_entry(entry)
            if spec.editable:
                raise _unsupported(entry, f"an editable entry in {key}")
            specs.append(spec.spec)
        found.append(specs)
    return found[0], found[1]


def tool_python() -> str | None:
    """The interpreter request recorded in the receipt, if any."""
    python = _read_receipt().get("python")
    return str(python) if python else None


def spec_name(spec: str) -> str:
    """The canonical package name of a spec; a local checkout is named by its
    ``pyproject.toml``, any other bare URL or path by its last path component
    (``.git`` and ``@ref`` dropped)."""
    try:
        return canonicalize_name(Requirement(spec).name)
    except InvalidRequirement:
        try:
            name = tomllib.loads(Path(spec, "pyproject.toml").read_text())["project"]["name"]
            return canonicalize_name(str(name))
        except (OSError, ValueError, KeyError, TypeError):
            pass
        tail = spec.split("#", 1)[0].split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
        return canonicalize_name(tail.split("@", 1)[0].removesuffix(".git"))


def _refuse_studio(specs: list[str]) -> None:
    if any(spec_name(spec) == STUDIO for spec in specs):
        raise PluginsError(
            f"{STUDIO} is Studio itself, not a plugin. "
            f"Run `uv tool upgrade {STUDIO}` to upgrade it; its plugins are kept."
        )


def merged(current: list[ToolSpec], add: list[str]) -> list[ToolSpec]:
    """``current`` with each spec in ``add`` replacing a same-named entry, else
    appended. A spec naming Studio itself is refused, never added as a plugin."""
    _refuse_studio(add)
    out = list(current)
    for spec in add:
        new = ToolSpec.parse(spec)
        for i, have in enumerate(out):
            if have.name == new.name:
                out[i] = new
                break
        else:
            out.append(new)
    return out


def loaded_plugins() -> tuple[str, ...]:
    """The plugins installed in this environment now, as ``"name version (namespace)"``
    entries; the namespace is ``none`` for a package that declares none. Studio's own
    distribution is never one of them. Reads metadata fresh per call."""
    return tuple(_entry(p) for p in _plugin_packages())


def _entry(package: PluginPackage) -> str:
    return f"{package.name} {package.version} ({package.namespace or 'none'})"


def _plugin_packages() -> list[PluginPackage]:
    return [p for p in installed_plugin_packages() if canonicalize_name(p.name) != STUDIO]


def describe_plugins(names: list[str]) -> list[str]:
    """``names`` as installed now, each with its version and namespace (plugin-namespaces.md#d6);
    a name not installed (a tool install not yet visible here) stays as it is."""
    have = {canonicalize_name(p.name): p for p in _plugin_packages()}
    return [_entry(have[n]) if (n := canonicalize_name(name)) in have else name for name in names]


def _plugin_names() -> list[str]:
    return [p.name for p in _plugin_packages()]


def _check_installed(names: list[str], installed: list[str]) -> None:
    have = {canonicalize_name(n) for n in installed}
    missing = [n for n in names if canonicalize_name(n) not in have]
    if missing:
        raise PluginsError(
            f"Not installed as a plugin: {', '.join(missing)}. "
            f"Installed: {', '.join(installed) or 'none'}."
        )


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


@contextmanager
def _requirement_files(**lists: list[str]) -> Iterator[list[str]]:
    """``--<flag> <file>`` arguments for each non-empty list, the files living for
    the duration of the block."""
    with tempfile.TemporaryDirectory(prefix="fabricgym-studio-plugins-") as tmp:
        args: list[str] = []
        for flag, lines in lists.items():
            if lines:
                path = Path(tmp, f"{flag}.txt")
                path.write_text("".join(f"{line}\n" for line in lines))
                args += [f"--{flag}", str(path)]
        yield args


def _held_versions() -> list[str]:
    """Core and Studio pinned to the versions installed now. As uv overrides they
    replace any plugin's own requirement on them (including a git pin in its
    ``[tool.uv.sources]``), and the installed copies satisfy them, so uv leaves
    both as they are, editable or not."""
    held = []
    for name in (CORE, STUDIO):
        try:
            held.append(f"{name}=={metadata.version(name)}")
        except metadata.PackageNotFoundError:
            pass
    return held


def _tool_install(
    studio: ToolSpec, withs: list[ToolSpec], run: Callable[[list[str]], None]
) -> None:
    # Studio's own requirement is always part of the resolve, so a plugin that pins
    # core differently fails with uv's error rather than moving core.
    cmd = ["uv", "tool", "install"]
    python = tool_python()
    if python:
        cmd += ["--python", python]
    cmd += ["--editable", studio.spec] if studio.editable else [studio.spec]
    for w in withs:
        cmd += ["--with-editable" if w.editable else "--with", w.spec]
    constraints, overrides = tool_resolution()
    with _requirement_files(constraints=constraints, overrides=overrides) as args:
        run(cmd + args)  # one command; a failure leaves the existing install as it was


def add_plugins(specs: list[str], run: Callable[[list[str]], None] | None = None) -> list[str]:
    """Install ``specs`` as plugins; returns the resulting plugin names."""
    run = run or _run
    _refuse_studio(specs)
    if install_kind() != "uv-tool":  # an environment or a clone's .venv: install into it
        with _requirement_files(overrides=_held_versions()) as args:
            run(["uv", "pip", "install", "--python", sys.executable, *args, *specs])
        return _plugin_names()
    studio, current = tool_requirements()
    withs = merged(current, specs)
    _tool_install(studio, withs, run)
    return [w.name for w in withs]


def remove_plugins(names: list[str], run: Callable[[list[str]], None] | None = None) -> list[str]:
    """Uninstall the plugins ``names``; returns the remaining plugin names."""
    run = run or _run
    if install_kind() != "uv-tool":  # an environment or a clone's .venv
        _check_installed(names, _plugin_names())
        run(["uv", "pip", "uninstall", "--python", sys.executable, *names])
        return _plugin_names()
    studio, current = tool_requirements()
    _check_installed(names, [w.name for w in current])
    wanted = {canonicalize_name(n) for n in names}
    keep = [w for w in current if w.name not in wanted]
    _tool_install(studio, keep, run)
    return [w.name for w in keep]
