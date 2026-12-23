import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fabricgym_studio import daemon, plugins
from fabricgym_studio.cli import app

pytestmark = pytest.mark.unit

STUDIO = "fabricgym-studio @ git+ssh://git@host/g/studio.git"
KAIDCB = "fabricgym-kaidcb @ git+ssh://git@host/g/fabricgym-kaidcb.git@v1"
TRAFFICGEN = "fabricgym-trafficgen @ git+ssh://git@host/g/fabricgym-trafficgen.git@v2"
T = plugins.ToolSpec.parse
_REAL_READ_STATE = daemon.read_state
RESTART = "Restart Studio to load the change: fabricgym-studio stop && fabricgym-studio start"


@pytest.fixture
def runs():
    return []


@pytest.fixture
def tool(monkeypatch, runs):
    """A uv-tool install with Studio and kaidcb; uv is only recorded."""
    monkeypatch.setattr(plugins, "install_kind", lambda: "uv-tool")
    monkeypatch.setattr(plugins, "tool_requirements", lambda: (T(STUDIO), [T(KAIDCB)]))
    monkeypatch.setattr(plugins, "tool_python", lambda: None)
    monkeypatch.setattr(plugins, "tool_resolution", lambda: ([], []))
    return runs


def test_add_keeps_existing_plugins_and_studio_spec(tool):
    names = plugins.add_plugins([TRAFFICGEN], run=tool.append)
    assert tool == [["uv", "tool", "install", STUDIO, "--with", KAIDCB, "--with", TRAFFICGEN]]
    assert names == ["fabricgym-kaidcb", "fabricgym-trafficgen"]


def test_add_carries_receipt_python(tool, monkeypatch):
    monkeypatch.setattr(plugins, "tool_python", lambda: "3.13")
    plugins.add_plugins([TRAFFICGEN], run=tool.append)
    assert tool[0][:5] == ["uv", "tool", "install", "--python", "3.13"]
    assert STUDIO in tool[0]


def test_add_replaces_same_package_spec(tool):
    newer = "fabricgym-kaidcb @ git+ssh://git@host/g/fabricgym-kaidcb.git@v9"
    names = plugins.add_plugins(["Fabricgym_Kaidcb @ git+ssh://git@host/x.git@v9"], run=tool.append)
    assert tool[0].count("--with") == 1
    assert "git+ssh://git@host/x.git@v9" in tool[0][-1]
    assert names == ["fabricgym-kaidcb"]
    assert newer not in tool[0]


def test_merged_bare_url_spec_names_by_repo():
    got = plugins.merged([T(KAIDCB)], ["git+ssh://git@host/g/fabricgym-kaidcb.git@v7"])
    assert got == [T("git+ssh://git@host/g/fabricgym-kaidcb.git@v7")]
    assert got[0].name == "fabricgym-kaidcb"


def test_local_checkout_spec_is_named_by_its_pyproject(tmp_path):
    checkout = tmp_path / "kaidcb-work"
    checkout.mkdir()
    (checkout / "pyproject.toml").write_text('[project]\nname = "Fabricgym_Kaidcb"\n')
    assert plugins.spec_name(str(checkout)) == "fabricgym-kaidcb"
    assert plugins.merged([T(KAIDCB)], [str(checkout)]) == [
        plugins.ToolSpec("fabricgym-kaidcb", str(checkout))
    ]


@pytest.mark.parametrize(
    "spec",
    [
        "fabricgym-studio",
        "Fabricgym_Studio @ git+ssh://h/x.git@v1",
        "git+ssh://h/fabricgym-studio.git",
    ],
)
def test_add_refuses_studio_itself(tool, monkeypatch, spec):
    """Studio is never appended as a ``--with``; the user is pointed to `uv tool upgrade`."""
    with pytest.raises(plugins.PluginsError, match="uv tool upgrade fabricgym-studio"):
        plugins.add_plugins([spec], run=tool.append)
    with pytest.raises(plugins.PluginsError, match="Studio itself"):
        plugins.merged([T(KAIDCB)], [spec])
    monkeypatch.setattr(plugins, "install_kind", lambda: "environment")
    with pytest.raises(plugins.PluginsError, match="Studio itself"):
        plugins.add_plugins([spec], run=tool.append)
    assert tool == []


def test_editable_requirements_use_editable_flags(tool, monkeypatch):
    studio = plugins.ToolSpec("fabricgym-studio", "/src/studio", editable=True)
    kaidcb = plugins.ToolSpec("fabricgym-kaidcb", "/src/kaidcb", editable=True)
    monkeypatch.setattr(plugins, "tool_requirements", lambda: (studio, [kaidcb]))
    plugins.add_plugins(["/src/fabricgym-trafficgen"], run=tool.append)
    assert tool == [
        [
            "uv",
            "tool",
            "install",
            "--editable",
            "/src/studio",
            "--with-editable",
            "/src/kaidcb",
            "--with",
            "/src/fabricgym-trafficgen",
        ]
    ]


def test_remove_drops_named_plugin(tool, monkeypatch):
    monkeypatch.setattr(
        plugins, "tool_requirements", lambda: (T(STUDIO), [T(KAIDCB), T(TRAFFICGEN)])
    )
    names = plugins.remove_plugins(["fabricgym_trafficgen"], run=tool.append)
    assert tool == [["uv", "tool", "install", STUDIO, "--with", KAIDCB]]
    assert names == ["fabricgym-kaidcb"]


def test_remove_unknown_errors_listing_installed(tool):
    with pytest.raises(plugins.PluginsError, match="fabricgym-kaidcb"):
        plugins.remove_plugins(["nope"], run=tool.append)
    assert tool == []


def test_environment_install_uses_uv_pip(monkeypatch, runs):
    monkeypatch.setattr(plugins, "install_kind", lambda: "environment")
    monkeypatch.setattr(plugins, "_held_versions", lambda: [])
    monkeypatch.setattr(plugins, "_plugin_names", lambda: ["fabricgym-kaidcb"])
    plugins.add_plugins([KAIDCB], run=runs.append)
    plugins.remove_plugins(["fabricgym-kaidcb"], run=runs.append)
    assert runs == [
        ["uv", "pip", "install", "--python", sys.executable, KAIDCB],
        ["uv", "pip", "uninstall", "--python", sys.executable, "fabricgym-kaidcb"],
    ]


def _packages(monkeypatch, *pairs):
    from fabricgym.runs import PluginPackage

    monkeypatch.setattr(
        plugins,
        "installed_plugin_packages",
        lambda: tuple(
            PluginPackage(name=n, version=v, editable=False, namespace=(rest[0] if rest else None))
            for n, v, *rest in pairs
        ),
    )


def test_loaded_plugins_excludes_studio_itself(monkeypatch):
    _packages(monkeypatch, ("fabricgym-kaidcb", "1.0"), ("fabricgym_studio", "0.5"))
    assert plugins.loaded_plugins() == ("fabricgym-kaidcb 1.0 (none)",)


def test_environment_add_and_remove_report_the_resulting_plugins(monkeypatch):
    monkeypatch.setattr(plugins, "install_kind", lambda: "environment")
    _packages(monkeypatch, ("fabricgym-kaidcb", "1.0"), ("fabricgym-studio", "0.5"))
    assert plugins.add_plugins([TRAFFICGEN], run=lambda cmd: None) == ["fabricgym-kaidcb"]

    def uninstalled(cmd):  # the install changes under the command, as uv would
        _packages(monkeypatch, ("fabricgym-trafficgen", "2.0"))

    _packages(monkeypatch, ("fabricgym-kaidcb", "1.0"), ("fabricgym-trafficgen", "2.0"))
    assert plugins.remove_plugins(["fabricgym-kaidcb"], run=uninstalled) == ["fabricgym-trafficgen"]


@pytest.mark.parametrize("name", ["typo", "fabricgym", "fabricgym-studio"])
def test_environment_remove_refuses_names_that_are_not_plugins(monkeypatch, runs, name):
    """Checked against the installed plugins before uv runs, like the tool path."""
    monkeypatch.setattr(plugins, "install_kind", lambda: "environment")
    _packages(monkeypatch, ("fabricgym_kaidcb", "1.0"), ("fabricgym-studio", "0.5"))
    with pytest.raises(
        plugins.PluginsError, match=r"Not installed as a plugin: .*Installed: fabricgym_kaidcb"
    ):
        plugins.remove_plugins(["fabricgym-kaidcb", name], run=runs.append)
    assert runs == []


def test_clone_installs_into_its_venv_with_uv_pip(monkeypatch, runs):
    """`uv run` syncs a clone's .venv inexactly, so a plugin installed there
    survives it; the clone takes the environment path."""
    monkeypatch.setattr(plugins, "install_kind", lambda: "clone")
    _packages(monkeypatch, ("fabricgym-kaidcb", "1.0"))
    seen = []

    def run(cmd):
        runs.append(cmd)
        if "--overrides" in cmd:
            seen.append(Path(cmd[cmd.index("--overrides") + 1]).read_text())

    assert plugins.add_plugins([KAIDCB], run=run) == ["fabricgym-kaidcb"]
    plugins.remove_plugins(["fabricgym-kaidcb"], run=run)
    assert runs[0][:4] == ["uv", "pip", "install", "--python"]
    assert runs[0][4] == sys.executable and runs[0][-1] == KAIDCB
    assert runs[1] == ["uv", "pip", "uninstall", "--python", sys.executable, "fabricgym-kaidcb"]
    assert seen == [  # core and Studio held at the installed versions, as in an environment
        f"fabricgym=={metadata.version('fabricgym')}\n"
        f"fabricgym-studio=={metadata.version('fabricgym-studio')}\n"
    ]


def test_clone_remove_refuses_names_that_are_not_plugins(monkeypatch, runs):
    monkeypatch.setattr(plugins, "install_kind", lambda: "clone")
    _packages(monkeypatch, ("fabricgym-kaidcb", "1.0"))
    with pytest.raises(plugins.PluginsError, match="Not installed as a plugin: fabricgym"):
        plugins.remove_plugins(["fabricgym"], run=runs.append)
    assert runs == []


@pytest.mark.parametrize("kind", ["clone", "environment"])
def test_plugins_add_notes_uv_sync_removes_clone_plugins(monkeypatch, kind):
    monkeypatch.setattr(plugins, "install_kind", lambda: kind)
    monkeypatch.setattr(plugins, "add_plugins", lambda specs: ["fabricgym-kaidcb"])
    monkeypatch.setattr(plugins, "remove_plugins", lambda names: [])
    from fabricgym_studio import cli

    monkeypatch.setattr(cli, "_server_running", lambda: False)
    added = CliRunner().invoke(app, ["plugins", "add", KAIDCB])
    removed = CliRunner().invoke(app, ["plugins", "remove", "fabricgym-kaidcb"])
    assert added.exit_code == 0 and removed.exit_code == 0
    assert "Plugins: fabricgym-kaidcb" in added.output
    assert (plugins.CLONE_NOTE in added.output) == (kind == "clone")
    assert "uv sync" not in removed.output


def test_failed_uv_leaves_nothing_uninstalled(tool):
    def boom(cmd):
        tool.append(cmd)
        raise subprocess.CalledProcessError(1, cmd)

    with pytest.raises(subprocess.CalledProcessError):
        plugins.add_plugins(["no-such-pkg"], run=boom)
    assert len(tool) == 1 and tool[0][:3] == ["uv", "tool", "install"]


# --- install_kind and the receipt ---------------------------------------------------------


def test_install_kind(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "prefix", str(tmp_path / ".venv"))
    assert plugins.install_kind() == "environment"
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fabricgym-studio"\n')
    assert plugins.install_kind() == "clone"
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "uv-receipt.toml").write_text("[tool]\n")
    assert plugins.install_kind() == "uv-tool"


RECEIPT = """\
[tool]
requirements = [
    { name = "fabricgym-studio", git = "ssh://git@host/g/studio.git" },
    { name = "fabricgym-kaidcb", git = "ssh://git@host/g/fabricgym-kaidcb.git?rev=v0.11.0" },
    { name = "pkg", specifier = ">=1,<2" },
    { name = "extra-pkg", extras = ["a", "b"] },
]
python = "3.13"
entrypoints = []
"""


def _receipt(tmp_path, monkeypatch, text=RECEIPT):
    (tmp_path / "uv-receipt.toml").write_text(text)
    monkeypatch.setattr(sys, "prefix", str(tmp_path))


def test_receipt_shape(tmp_path, monkeypatch):
    """Studio's spec is carried over exactly as recorded: an unpinned git spec stays
    unpinned (no commit pin from direct_url.json)."""
    _receipt(tmp_path, monkeypatch)
    studio, withs = plugins.tool_requirements()
    assert studio == plugins.ToolSpec(
        "fabricgym-studio", "fabricgym-studio @ git+ssh://git@host/g/studio.git"
    )
    assert [w.spec for w in withs] == [
        "fabricgym-kaidcb @ git+ssh://git@host/g/fabricgym-kaidcb.git@v0.11.0",
        "pkg>=1,<2",
        "extra-pkg[a,b]",
    ]
    assert [w.name for w in withs] == ["fabricgym-kaidcb", "pkg", "extra-pkg"]
    assert not any(w.editable for w in withs)
    assert plugins.tool_python() == "3.13"


# Shapes uv 0.11.21 wrote for local and URL sources (see design §9.1).
LOCAL_RECEIPT = """\
[tool]
requirements = [
    { name = "fabricgym-studio", editable = "/src/fabricgym-studio" },
    { name = "fabricgym-trafficgen", url = "https://host/fabricgym_trafficgen-0.3.0-py3-none-any.whl" },
    { name = "fabricgym-kaidcb", directory = "/src/fabricgym-kaidcb" },
    { name = "plugtwo", editable = "/src/plugtwo" },
    { name = "plugthree", path = "/wheels/plugthree-0.1.0-py3-none-any.whl" },
    { name = "plugone", extras = ["x"], directory = "/src/plugone" },
]
entrypoints = []
"""


def test_local_and_url_receipt_shapes(tmp_path, monkeypatch):
    _receipt(tmp_path, monkeypatch, text=LOCAL_RECEIPT)
    studio, withs = plugins.tool_requirements()
    assert studio == plugins.ToolSpec("fabricgym-studio", "/src/fabricgym-studio", editable=True)
    assert withs == [
        plugins.ToolSpec(
            "fabricgym-trafficgen",
            "fabricgym-trafficgen @ https://host/fabricgym_trafficgen-0.3.0-py3-none-any.whl",
        ),
        plugins.ToolSpec("fabricgym-kaidcb", "fabricgym-kaidcb @ file:///src/fabricgym-kaidcb"),
        plugins.ToolSpec("plugtwo", "/src/plugtwo", editable=True),
        plugins.ToolSpec(
            "plugthree", "plugthree @ file:///wheels/plugthree-0.1.0-py3-none-any.whl"
        ),
        plugins.ToolSpec("plugone", "plugone[x] @ file:///src/plugone"),
    ]


def test_add_after_a_local_plugin_rebuilds_the_full_command(tmp_path, monkeypatch, runs):
    """The I1 regression: a second plugins command after adding a local path."""
    _receipt(tmp_path, monkeypatch, text=LOCAL_RECEIPT)
    monkeypatch.setattr(plugins, "install_kind", lambda: "uv-tool")
    assert plugins.remove_plugins(["plugtwo", "plugthree"], run=runs.append) == [
        "fabricgym-trafficgen",
        "fabricgym-kaidcb",
        "plugone",
    ]
    assert runs == [
        [
            "uv",
            "tool",
            "install",
            "--editable",
            "/src/fabricgym-studio",
            "--with",
            "fabricgym-trafficgen @ https://host/fabricgym_trafficgen-0.3.0-py3-none-any.whl",
            "--with",
            "fabricgym-kaidcb @ file:///src/fabricgym-kaidcb",
            "--with",
            "plugone[x] @ file:///src/plugone",
        ]
    ]


def test_reinstall_replays_receipt_constraints_and_overrides(tmp_path, monkeypatch):
    """A tool installed with ``--overrides`` (core from a local checkout) needs them
    again on every reinstall, or uv hits the same conflicting-URL error."""
    text = RECEIPT.replace(
        "python =",
        'constraints = [{ name = "pkg", specifier = "<2" }]\n'
        'overrides = [{ name = "fabricgym", directory = "/src/fabricgym" }]\n'
        "python =",
    )
    _receipt(tmp_path, monkeypatch, text=text)
    monkeypatch.setattr(plugins, "install_kind", lambda: "uv-tool")
    assert plugins.tool_resolution() == (["pkg<2"], ["fabricgym @ file:///src/fabricgym"])
    seen = {}

    def run(cmd):
        for flag in ("--constraints", "--overrides"):
            seen[flag] = Path(cmd[cmd.index(flag) + 1]).read_text()

    plugins.add_plugins([TRAFFICGEN], run=run)
    assert seen == {
        "--constraints": "pkg<2\n",
        "--overrides": "fabricgym @ file:///src/fabricgym\n",
    }


def test_reinstall_without_constraints_passes_no_files(tmp_path, monkeypatch, runs):
    _receipt(tmp_path, monkeypatch)
    monkeypatch.setattr(plugins, "install_kind", lambda: "uv-tool")
    plugins.add_plugins([TRAFFICGEN], run=runs.append)
    assert "--constraints" not in runs[0] and "--overrides" not in runs[0]


def test_receipt_with_a_setting_the_reinstall_would_drop_is_refused(tmp_path, monkeypatch, runs):
    _receipt(
        tmp_path,
        monkeypatch,
        text=RECEIPT.replace("python =", "build-constraint-dependencies = []\npython ="),
    )
    monkeypatch.setattr(plugins, "install_kind", lambda: "uv-tool")
    with pytest.raises(plugins.PluginsError, match="build-constraint-dependencies"):
        plugins.add_plugins([TRAFFICGEN], run=runs.append)
    assert runs == []


def test_environment_add_holds_core_and_studio_at_installed_versions(monkeypatch):
    """A plugin's own pin on core (say a git tag in its [tool.uv.sources]) must
    never move the installed core or Studio."""
    monkeypatch.setattr(plugins, "install_kind", lambda: "environment")
    _packages(monkeypatch)
    seen = []

    def run(cmd):
        seen.append(cmd)
        seen.append(Path(cmd[cmd.index("--overrides") + 1]).read_text())

    plugins.add_plugins([KAIDCB], run=run)
    assert seen[0][-1] == KAIDCB
    assert seen[1] == (
        f"fabricgym=={metadata.version('fabricgym')}\n"
        f"fabricgym-studio=={metadata.version('fabricgym-studio')}\n"
    )


def test_receipt_without_python(tmp_path, monkeypatch):
    _receipt(tmp_path, monkeypatch, text=RECEIPT.replace('python = "3.13"\n', ""))
    assert plugins.tool_python() is None


@pytest.mark.parametrize(
    "entry",
    [
        '{ name = "x", git = "ssh://h/x.git?branch=main" }',
        '{ name = "x", weird = 1 }',
        '{ name = "x", directory = "/a", url = "https://h/x.whl" }',
        '{ name = "x", extras = ["y"], editable = "/a" }',
    ],
)
def test_unsupported_receipt_entry_fails_naming_receipt(tmp_path, monkeypatch, entry):
    text = f'[tool]\nrequirements = [{{ name = "fabricgym-studio" }}, {entry}]\n'
    _receipt(tmp_path, monkeypatch, text=text)
    with pytest.raises(plugins.PluginsError, match=r"uv-receipt.toml has an unsupported entry"):
        plugins.tool_requirements()


# --- the command --------------------------------------------------------------------------


def _stub(monkeypatch, *, running):
    monkeypatch.setattr(plugins, "install_kind", lambda: "uv-tool")
    monkeypatch.setattr(plugins, "tool_requirements", lambda: (T(STUDIO), [T(KAIDCB)]))
    monkeypatch.setattr(plugins, "tool_python", lambda: None)
    monkeypatch.setattr(plugins, "tool_resolution", lambda: ([], []))
    monkeypatch.setattr(plugins, "_run", lambda cmd: None)
    state = daemon.ServerState(pid=1, host="h", port=1, results="r", log="l", started="s")
    monkeypatch.setattr(daemon, "read_state", lambda *a: state if running is not None else None)
    monkeypatch.setattr(daemon, "is_running", lambda s: bool(running))


def test_restart_hint_only_when_server_running(monkeypatch):
    runner = CliRunner()
    _stub(monkeypatch, running=True)
    res = runner.invoke(app, ["plugins", "add", TRAFFICGEN])
    assert res.exit_code == 0, res.output
    assert "fabricgym-trafficgen" in res.output
    assert " ".join(res.output.split()).count(RESTART) == 1
    _stub(monkeypatch, running=False)
    assert RESTART not in " ".join(
        runner.invoke(app, ["plugins", "add", TRAFFICGEN]).output.split()
    )
    _stub(monkeypatch, running=None)
    assert RESTART not in " ".join(
        runner.invoke(app, ["plugins", "remove", "fabricgym-kaidcb"]).output.split()
    )


def test_plugins_change_without_an_installation_finishes_cleanly(monkeypatch):
    """No installation means no background server: the result prints, exit 0."""
    from fabricgym import installation

    _stub(monkeypatch, running=None)
    monkeypatch.setattr(daemon, "read_state", _REAL_READ_STATE)

    def no_installation():
        raise installation.NoInstallationError("no installation")

    monkeypatch.setattr(daemon, "default_state_file", no_installation)
    for args in (["add", TRAFFICGEN], ["remove", "fabricgym-kaidcb"]):
        res = CliRunner().invoke(app, ["plugins", *args])
        assert res.exit_code == 0, res.output
        assert "Plugins: " in res.output and RESTART not in " ".join(res.output.split())


def test_cli_failure_exits_nonzero(monkeypatch):
    _stub(monkeypatch, running=False)

    def boom(cmd):
        raise subprocess.CalledProcessError(2, cmd)

    monkeypatch.setattr(plugins, "_run", boom)
    res = CliRunner().invoke(app, ["plugins", "add", "bad"])
    assert res.exit_code != 0
    out = " ".join(res.output.split())
    assert "uv failed (exit 2); the existing install is unchanged." in out
    assert "uv tool install" not in out  # uv already printed its error; the command isn't repeated


def test_cli_remove_unknown_exit_1(monkeypatch):
    _stub(monkeypatch, running=False)
    res = CliRunner().invoke(app, ["plugins", "remove", "nope"])
    assert res.exit_code == 1
    assert "fabricgym-kaidcb" in res.output


def test_plugins_list_prints_installed_plugins(monkeypatch):
    _packages(monkeypatch, ("fabricgym-kaidcb", "1.0"), ("fabricgym-studio", "0.5"))
    result = CliRunner().invoke(app, ["plugins", "list"])
    assert result.exit_code == 0
    assert result.output.splitlines() == ["fabricgym-kaidcb 1.0 (none)"]


def test_plugins_list_with_none_installed(monkeypatch):
    _packages(monkeypatch, ("fabricgym-studio", "0.5"))
    result = CliRunner().invoke(app, ["plugins", "list"])
    assert result.exit_code == 0
    assert result.output.strip() == "No plugins installed."


def test_plugins_help_names_no_plugin():
    result = CliRunner().invoke(app, ["plugins", "--help"])
    assert result.exit_code == 0
    assert "list" in result.output
    for name in ("kaidcb", "trafficgen"):
        assert name not in result.output


def test_loaded_plugins_carry_each_packages_namespace(monkeypatch):
    _packages(monkeypatch, ("fabricgym-otg", "1.0", "otg"), ("fabricgym-kaidcb", "2.0"))
    assert plugins.loaded_plugins() == ("fabricgym-otg 1.0 (otg)", "fabricgym-kaidcb 2.0 (none)")


def test_plugin_names_ignore_the_namespace(monkeypatch):
    _packages(monkeypatch, ("fabricgym-otg", "1.0", "otg"))
    assert plugins._plugin_names() == ["fabricgym-otg"]


def test_plugins_list_shows_the_namespace(monkeypatch):
    _packages(monkeypatch, ("fabricgym-otg", "1.0", "otg"))
    result = CliRunner().invoke(app, ["plugins", "list"])
    assert result.exit_code == 0 and "fabricgym-otg 1.0 (otg)" in result.output


def test_plugins_add_prints_each_package_with_version_and_namespace(monkeypatch):
    from fabricgym_studio import cli

    _packages(monkeypatch, ("fabricgym-otg", "1.0", "otg"), ("fabricgym-kaidcb", "2.0"))
    monkeypatch.setattr(plugins, "install_kind", lambda: "environment")
    monkeypatch.setattr(plugins, "add_plugins", lambda specs: ["fabricgym-otg", "fabricgym-kaidcb"])
    monkeypatch.setattr(cli, "_server_running", lambda: False)
    result = CliRunner().invoke(app, ["plugins", "add", "fabricgym-otg"])
    assert result.exit_code == 0
    assert "fabricgym-otg 1.0 (otg)" in result.output
    assert "fabricgym-kaidcb 2.0 (none)" in result.output
