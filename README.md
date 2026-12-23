# fabricgym-studio

Results dashboard and lab editor for FabricGym. Built on the public
FabricGym API (`fabricgym` 1.0 or newer).

## Install

```bash
uv tool install fabricgym-studio
fabricgym-studio plugins add git+ssh://git@<host>/<group>/<plugin>.git@<tag>
```

Studio draws a run with the plugin that made it; `plugins list`,
`plugins add` and `plugins remove` manage them (see the Plugins section of the user guide,
`fabricgym_studio/docs/usage.md`). Restart a running server afterwards.

To work on Studio itself, from a clone:

```bash
just setup          # uv sync --inexact
```

Day-to-day development runs against a sibling `../fabricgym` checkout
(`just dev-link`); the pre-commit hooks keep that link out of every commit, so
the committed `pyproject.toml` gets FabricGym from PyPI. After cloning, run
`pre-commit install --hook-type pre-commit --hook-type post-commit --hook-type pre-push`.

## Commands

From a clone, `bin/fabricgym-studio` runs any of these from any directory
(it is `uv run --project <clone> fabricgym-studio`), like core's `bin/fabricgym`.
`plugins add` and `plugins remove` work there too, installing into the
clone's `.venv`. `just setup`, `just dev-link` and `just unlink` sync with
`--inexact`, so those plugins survive them; a plain `uv sync` removes them.

- `fabricgym-studio start` runs the dashboard in the background at
  `http://127.0.0.1:8787` and returns once it answers. `--foreground` (`-f`)
  runs it in the terminal until Ctrl+C. Options: `--results`, `--host`,
  `--port`, `--render-workers`.
- `fabricgym-studio status` shows the background server; it exits 1 when none
  is running.
- `fabricgym-studio stop` stops it.
- `fabricgym-studio clean` lists the cached comparison renders it would
  delete; `--force` deletes them, and `--unused-for` and `--max-size` narrow
  the choice. It never deletes a run.

## Working on Studio

- FabricGym core knows nothing about Studio. Studio reads core through its
  public API and the installation description, `fabricgym-schema.json`;
  `tests/fixtures/lab/fabricgym-schema.json` is a copy of core's, refreshed
  with every core pin bump (`tests/lab/test_fixture_drift.py` fails until it
  is).
- Studio never pins grpcio, protobuf or snappi. A plugin installed beside it
  must work with whatever versions Studio's environment resolves.

## Docs

The user guide is the `fabricgym_studio.docs` bundle, which FabricGym's docs
site mounts through the `fabricgym.docs` entry point. Its source is
`fabricgym_studio/docs/`. Studio's UI design system is in `docs/designs/design-language.md`
and `docs/designs/ui-refinement.md`.
