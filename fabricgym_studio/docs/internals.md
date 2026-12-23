# How Studio Works

This page is for people working on Studio itself. It says what Studio is built
from, how a request is handled, how Studio fails and protects itself, how it is
tested, and what it does not do yet. [Using the Dashboard](usage.md) covers
using it.

[[toc]]

## What It Is Built From {#parts}

Studio is a FastAPI app that renders pages on the server with Jinja templates
and updates parts of them with htmx. Charts are drawn by Plotly on the server.
There is no JavaScript build step: htmx, CodeMirror 5 (the SQL tab), the Lucide
icons and the lab file editor are vendored, prebuilt, under
`fabricgym_studio/static/vendor/`, so Studio works on a machine with no
internet access. The editor bundle's source is `scripts/editor-bundle/`.

| Part | Where | Does |
|---|---|---|
| App | `app.py` | `create_app()` builds the app, its shared state and the middleware, and registers the route modules |
| Results pages | `routes.py`, `run_routes.py`, `experiment_routes.py` | Test Runs, a run's page and files, Compare, SQL, `/api/query`, Methodologies and Experiments |
| Lab pages | `lab_routes.py`, `lab_page_routes.py`, `lab_file_routes.py` | The Labs list and Add Lab, a lab's page and its commands, a file's editor and Save |
| Lab model | `lab/` | Reading the installation description, listing labs, pairing files into pipelines, drafts, access to files, commands |
| Render jobs | `render_jobs.py`, `render_worker.py`, `compare_cache.py` | Report renders for Compare and a run's Reports tab, in worker processes, cached on disk |
| Charts | `render.py` | Turns a panel's result into HTML; the only module that knows Plotly draws the charts |
| File viewer | `file_view.py` | The Files tab's viewer; knows nothing about runs |
| Security | `security.py` | Host and origin checks, permissions, the sandbox headers |
| Errors | `errors.py` | Shapes every failure as JSON, an HTML card or a page |
| Background server | `daemon.py`, `cli.py` | `start`, `stop`, `status`, `clean` and `plugins` |
| Components | `templates/_ui.html`, `ui.py`, `tasks.py` | Shared macros, and the task panel's view model |

The UI's look and its components are described in the repository's
`docs/designs/design-language.md` and `docs/designs/ui-refinement.md`.
`GET /design`, which is not linked from the top bar, draws every component
macro with sample data, to check them in both themes.

The theme is a cookie that the server reads, so the first frame and every
chart are drawn in the chosen theme with no flash.

## How Studio Reads FabricGym {#core}

Studio uses only FabricGym's public API
([Public API](https://keysight.github.io/fabricgym/contributing/public-api.html)).
Ruff's `banned-api` rule refuses an import of any private `fabricgym` module,
and `tests/test_public_imports.py` also refuses private names in strings and
the names of core's own run files. Studio has no data logic of its own:

- Queries go through core's `QueryService` (`fabricgym.runs`), which owns the
  process's one chDB session on a worker thread. The SQL guard that refuses
  writes and table functions is core's, not Studio's.
- Panels, their eligibility and their SQL come from core's panel registry
  ([Panels](https://keysight.github.io/fabricgym/seams/panels.html)). Reports
  and methodologies come from core's registries, which include every
  installed plugin's.
- Everything Studio knows about a lab's layout (file kinds, path patterns,
  which command produces each file, which files are secret, the commands'
  argument lists and effect levels) comes from the installation description,
  `fabricgym-schema.json` in the workspace
  ([Installation Description](https://keysight.github.io/fabricgym/reference/installation-description.html)).
  `lab/description.py` reads it and refuses any format other than the one it
  supports. No Studio module spells a lab path.
- Files a site's plugin block names come from core's `fabricgym.site_files`
  entry points ([Site Files](https://keysight.github.io/fabricgym/seams/site_files.html)).
  `lab/plugins.py` calls each hook on a worker thread and stops waiting after
  a timeout.

Plugins live in the same environment as Studio. `fabricgym-studio plugins add`
and `remove` (`plugins.py`) rerun Studio's install with the full list of
plugins, so adding one never drops another
([Plugins](usage.md#plugins)). Studio never pins grpcio, protobuf or snappi: a
plugin must work with what Studio's environment resolves.

## How a Request Flows {#requests}

Every request first passes the middleware in `security.py`
([below](#security)). A route then reads what it needs through core and
renders a template. Pages load slow parts after the page itself: a panel, the
Reports tab, a lab's status and out-of-date counts are htmx partials under
`/partials/`, fetched once the page is shown and polled while they change.

### Report Renders {#renders}

Rendering reports can take seconds and several GB of memory, so it never runs
in the server. `RenderJobs` starts one worker process
(`python -m fabricgym_studio.render_worker`) per ordered set of runs, at most
`--render-workers` at once, and queues the rest. A request for a set already
rendering joins that job. The worker loads the runs once, renders every
registered report into a staging directory, and the job promotes it into the
cache when it succeeds.

The cache is `<results root>/.fabricgym-studio/compare/`. A render is keyed by
the ordered run ids, each run's catalog fingerprint, the FabricGym version,
the registered report ids, the loaded plugin packages and the viewer's *Show
findings* choice. Nothing is cached when a run is live, when a fingerprint
changes during the render, or when any report fails. A worker that exits
nonzero, is killed or runs past 10 minutes fails the job. Studio clears
staging when it starts. Only `compare_cache.py` writes to the cache, and no
Studio code writes into a run directory.

### Lab Commands {#commands}

Studio changes a lab by running core's CLI, never by calling core's lab code.
`lab/actions.py` picks the description's command for a button and builds its
argument list from the form on every request. The browser never sends an
argument list. Every value comes from a declared source (the lab's file names,
a field of an input file, the lab path, or a user value that matches its
declared pattern), and none may start with `-`. The command runs as
`python -m fabricgym` with Studio's own interpreter, never through a shell.

The description gives each command an effect level, defined in
`lab/effects.py`: *writes a local file*, *reads the lab*, *changes the lab* or
*tears down the lab*. Each button shows its effect's icon and words. Build,
a scaffold and `lab init` run at once when their effect is *writes a local
file*. Everything else opens a confirmation dialog first. The dialog carries a
hash of the argument list it showed, and `/run` rebuilds the list and refuses
it (409) when the hash names another list, so a stale dialog cannot run a
changed command.

`lab/commands.py` runs one command per lab at a time. A second command for the
same lab is refused while the first runs, and the page names the one running.
Each command runs in its own process group. Its output streams to the page and
to a log under the installation's bootstrap directory, so the last output
survives a restart. `fabricgym-studio stop` refuses while commands run;
`stop --force` kills them, but signals only a process it can prove it started
(by process group and start time), so a reused process id is never signalled.

Short commands whose output Studio reads, such as `lab status`, `lab choices`,
`build-status` and a rebuild preview, run outside the runner with a timeout of
30 seconds.

## Errors {#errors}

`errors.py` shapes every failure for the path it happened on:

- `/api/` answers JSON, `{"detail": ...}`.
- An htmx partial under `/partials/` answers an error card that htmx swaps in
  where the content would have gone, so one failing panel leaves its siblings
  working.
- A page answers an error page with the status, or the not-found page for 404.

A failed query answers by its kind: 400 when the guard refuses it, 504 when it
times out, 503 when the query service is unavailable. It is never a 500.

Lab pages have failures of their own:

- With no installation, or a description Studio cannot read, the Labs tab says
  what is wrong and names `fabricgym setup`. The results pages still work.
- A description written by another FabricGym version shows a warning, and the
  page works.
- A failing command leaves its output and exit code on the page. Files are as
  the command left them.
- A failing plugin hook shows a warning on the lab page; the rest works.
- When `lab status` or `lab choices` fails, the page falls back to what it can
  draw without it and names the command and its error.
- Save refuses a file that fails its schema, and shows the change when the
  file changed on disk since it was opened.

## Access and Security {#security}

Studio has no logins. These checks keep other web pages and other machines
from using it.

**Host check.** A request must name a loopback name or the `--host` value in
`Host`, or it gets a 400. This defeats DNS rebinding. A wildcard bind
(`0.0.0.0` or `::`) answers to any `Host`, so it has no such defence.

**Cross-site refusal.** Every request that is not a GET, and every GET that
does work (the CSV download, a Reports partial, a lab's status, preview, guide
and choices), is refused with 403 when the browser marks it as coming from
another origin: an `Origin` that is not this scheme and host, or
`Sec-Fetch-Site: cross-site`. A request with neither header, from `curl` or a
script, is admitted. `/api/query` also refuses a body not sent as
`application/json` (415), which a plain HTML form cannot send.

**Served HTML is sandboxed.** HTML a run or report wrote, and a lab file served
raw, is sent with `Content-Security-Policy: sandbox allow-scripts`. Its
scripts run in an opaque origin, so their requests to Studio are cross-origin
and are refused.

**Permissions.** Every route that changes something asks
`security.access(request)` for one permission: `edit_files`, `run_commands`,
`change_lab` or `manage_labs`. `lab/actions.py` maps each action to one; an
action not in the map needs `change_lab`. Pages draw a button only when the
permission is granted, and the route refuses anyway (403) before it reads
anything. The policy is `create_app(access_policy=)`. Today it is the bind:
on a loopback bind everything is granted, and on any other bind nothing is,
so Studio is read-only there and says why.

**Secrets.** The editor masks the values of fields the description marks as
secret, and so do messages that would quote them. Masking happens in the
browser, so a file with secret fields is not served at all (403) unless the
channel is secure, which today means a loopback bind
(`security.secure_channel`).

**File access.** Every file route goes through `lab/access.py`, which turns
the requested path into its real path once and decides on that. Writes are
allowed only to files of an authored kind inside a listed lab or the
workspace's `config/`, their drafts, a new lab, and an experiment's record
while the experiment has never run. Generated files and plugin files outside
the lab are read-only.

## Testing {#testing}

Run the checks from a clone, as the justfile says:

- `just test` runs the unit tests with coverage (at least 90%), after the
  editor bundle's Node tests. Without Node or the bundle's `node_modules`,
  the Node tests are skipped locally and fail in CI.
- `just check` adds lint, the format check and the check that `pyproject.toml`
  is not left pointing at a local FabricGym checkout.
- `just typecheck` runs mypy.
- `uv run pytest tests/ -m browser` runs the browser tests (`tests/browser/`),
  which serve the app on a free port and drive each page in Chromium with
  Playwright, failing on any script error. They need the browser that the
  pinned `playwright` version drives (`uv run playwright install chromium`).
  The unit run leaves them out.

Tests build runs with core's public fixtures in `fabricgym.testing`. Tests
marked `slow` run the installed `fabricgym` CLI for real. CI sets
`FABRICGYM_TEST_FORBID_SKIPS=1`, which fails the run on any skip not on the
list in `tests/_skip_gate.py`.

The lab tests use a fixture installation in `tests/fixtures/lab/`:

- `fabricgym-schema.json` and the schemas it names are copies of core's.
  `tests/lab/test_fixture_drift.py` fails when the installed core's copies
  differ, and says how to refresh them. Refresh them with every bump of
  Studio's FabricGym requirement.
- `tests/lab/test_core_contract.py` runs `fabricgym setup` for real and checks
  that core's description still has what Studio relies on.
- `fake_fabricgym.py` stands in for `python -m fabricgym`, so command tests
  never touch a lab. The `guide/` files are canned `lab status` and
  `lab choices` answers.

## Known Limitations {#limitations}

- **No logins.** Bound to a non-loopback address, Studio is read-only, but
  anyone who can reach it can read every run and run SQL over them.
- **A wildcard bind has no DNS-rebinding defence.** With `--host 0.0.0.0`, a
  hostile web page whose name is rebound to this machine is same-origin with
  Studio and can read every run. Bind to loopback and tunnel, or bind to a
  named address, to keep the host check.
- **CSV downloads are not formula-safe.** A cell that begins with `=`, `+`,
  `-` or `@` is written as it is, so opening the file in a spreadsheet can
  evaluate a formula that came from telemetry.
- **A render holds all its runs in memory.** Ten large runs can take about
  7 GB, so `--render-workers` defaults to 1. The system may kill a render over
  many runs; the Reports tab then says so.
- **The render cache grows until cleaned.** Nothing prunes it on its own;
  `fabricgym-studio clean` does ([Cleaning the Cache](usage.md#cache)).
- **The file viewer's table sort covers only the rows shown,** the first 100.
  The viewer also reports an unreadable file as not found.
- **Masked secrets are hidden on screen only.** Copying or searching the
  editor's text can still reveal them.
- **A plugin can hang Studio.** A site-files hook that runs too long is
  abandoned and its result discarded, but its thread keeps running. A plugin
  that hangs while it is imported hangs Studio.
