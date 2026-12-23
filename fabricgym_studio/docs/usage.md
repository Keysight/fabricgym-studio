# Using the Dashboard

```bash
fabricgym-studio start
```

`fabricgym-studio start` runs a web dashboard over a results tree and your labs,
at `http://127.0.0.1:8787` by default. It returns once the server answers and
leaves it running in the background. There is no separate command to run it in
the terminal: pass `--foreground` (`-f`) to `start` for that.

[[toc]]

## What It Shows {#shows}

- **Test Runs** lists the runs, newest first, filterable by state, workload
  and fabric. Each row opens a page per run, with tabs of panels, the run's
  files, and a **Reports** tab that renders every installed report that
  applies to the run. Live runs refresh by themselves.
- **Compare**: pick two or more runs and choose **Compare Runs**. Each panel then
  draws one line per run, on seconds since that run's start, so runs from
  different days line up. The **Timeseries** tab charts any metric the runs
  recorded, and the **Reports** tab renders every report that applies over
  the selected runs, in the order selected.
- **Methodologies** lists the installed methodologies, grouped by the plugin
  that contributes them, each with how many experiments were run from it.
  Each links to **Experiments**, filtered to that methodology, and an
  experiment's page shows its slots and the runs that fill them.
- **SQL** runs one `SELECT` over every run. Four schemas, `otel`, `run`,
  `source` and `role`, hold the run's tables, and every table carries a
  `run_id` column. Table functions such as `file()` or `url()` are refused.

The header has a light and dark switch, dark by default.

## Starting and Stopping {#commands}

`fabricgym-studio start`
: Starts the server in the background and returns once it answers, printing
  its address, PID and log. With `--foreground` or `-f` it runs in the
  terminal until Ctrl+C instead.

`fabricgym-studio status`
: Prints the background server's address, results root, PID, start time and
  log. It exits 0 when one is running and 1 when none is.

`fabricgym-studio stop`
: Stops the background server.

`fabricgym-studio clean`
: Prunes the cache of comparison renders ([below](#cache)).

One background server runs at a time.

## Setting Up a Lab {#lab-setup}

The **Labs** tab walks a lab from nothing to a first test that passes. It
works the same for a lab you set up here and one you set up by hand, because
everything it shows is read from the lab's files and the results store.

### Add Lab

**Add Lab** asks for the lab's directory and then for its **lab type**, as one card per
type. Each card says what Add creates (a spec, or a spec and a site), what you fill in
afterwards (or *nothing*), and the first test that fits. The card marked *Start here* is
chosen for you; the rest are under *N more*. The cards are core's: the studio draws them as
`fabricgym lab choices` gives them, and they are read when the dialog opens.

Adding the lab creates its directory and then runs `fabricgym lab init` for the chosen
type, which writes the starter files named after the directory. A type that no installed
workload tests is still offered, with a note saying so. If `lab init` fails, the
installation description predates it (run `fabricgym setup`), or you may not run commands, the lab is
still added and the page says what did not run.

### The Map and the Step List

A lab page shows, for each pipeline (a fabric and a site), a **step list** and
a **map** of the files it needs.

The steps are Lab Type (the kind of lab, chosen in Add Lab), First Test
(which workload to try first), Details (the files and settings that platform
and workload need), Discover, Build, Deploy and Smoke Test. Each shows whether it is done, next or blocked. The next one is
highlighted with a sentence about what to do, and its button is beside it.
Containerlab has no Discover, and Smoke Test deploys the lab itself, so those
steps are left out. The lab header sums up every pipeline in one line, such as
"2 pipelines: 1 smoke passed, 1 at Details". The next step also says what it
does on that pipeline's platform, then *After that:* and what the step after
it does.

A lab with no lab type yet (no spec of its own, such as a directory added by
hand) shows the lab-type cards on its page instead, each with **Use this
type**, which runs `fabricgym lab init` for that type. A spec or site that no
pipeline uses is listed with core's reason, an **Open** link and **Remove**,
which deletes the file after a confirmation. While such a file is there, core
says why above the cards and their buttons are off.

The map starts from the spec and the site. Each field that names another file
is drawn as a labelled line to it: `credentials` to the credential store,
`roles.leaf.profile` to a profile, `where` to the platform. A file that is
there is drawn solid. A missing file is dashed and marked Missing, with a
**Create** button that creates the starter file. A broken one is marked Broken with the
reason, such as a login the inventory names that the credential store does not
hold. A plugin's settings (`plugins.<name>` in the site) hang off the site,
and the ones still to fill in are dashed. Select a file to open it in the
editor, or a plugin block to open the site at that block.

The step list is read again after every command, Create and Save. If it
cannot be read, the lab page shows its pipelines as before, with a warning
naming the command that failed.

### First Test and Smoke Test

**First Test** lists the workloads that fit the lab's shape, with the ready
ones marked and a note on any that have no smoke preset. Nothing is chosen
for you: pick one, and the map shows the settings it still needs, dashed under
the site's plugin block. The pick lives in the open page only. After a reload
First Test asks again, unless a fitting workload is already ready (a workload
that needs no settings, such as iperf3 on containerlab, always is).

**Smoke Test** runs one ready workload, with a small preset, on the deployed
lab (on containerlab, on the one it deploys for you). With several ready it
asks which. It first shows a confirmation with the exact command, because it
drives the lab's equipment. When it finishes it says whether traffic flowed,
or why the run failed or moved nothing, and links to the run. It passes when
the run completed and traffic was measured; the numbers are not judged.

Once a smoke test has passed, the step list folds to one line, "Set up: smoke
passed on" and the date. If the lab has been **deployed again** since, the
line says the pass was **on an earlier deploy**: the lab has changed since it
was proven, and **Run Again** tests the new deploy. A rebuild or a site edit
alone does not undo a pass. A smoke run you started yourself counts, if it is
tagged `smoke=true` and ran on the lab's deployed file.

Only one command runs on a lab at a time. A second is refused, with the
running command's name.

### Editor Suggestions

A lab file's editor suggests what its schema allows as you type: keys, their
values, and each field's description. On an empty line nothing is typed yet,
so press **Ctrl+Space** (on a Mac too) to see the suggestions there.

In a credential store, the suggestions under `credentials:` include a new
entry of each kind (a password login, an SSH key login, an SSH agent login, a
gNMI client certificate). Choosing one inserts the entry with its `method`
and its required fields; Tab moves from the name to each field in turn. A
name you typed first is kept. In an entry with no `method` yet, the
suggestions are the methods. Once it has one, they are that kind's fields.
An entry's `method` has a ▾ of the credential kinds. Choosing another kind
changes the entry's fields to match: fields both kinds have keep their
values, blank fields the new kind does not have go, and the new kind's
required fields are added, blank. A field you have filled in that the new
kind does not have stays, so nothing you typed is lost, and Schema Problems
flags its line ("password is not a field of method ssh_key: remove it"):
core would refuse the store with it. One undo takes the whole change back.

In a credentials file with no `credentials:` yet (empty, or only
`file_kind`), **New credential store** writes the start of the store:
`file_kind: credentials` if the file lacks it, `credentials:` with a comment
on how an entry is written, and a first entry whose `method` is left for you
to fill (Ctrl+Space lists the methods). The entry's name is selected as
`credential-name`: type over it, before the colon. A name typed after the
colon breaks the entry, and Schema Problems says so.
Tab from the method goes to the entry's next line, already indented: type
its fields there (Ctrl+Space lists them). Tab on that line indents it
further, as Tab does anywhere in the editor. A store written as `credentials: {}` works
too: a suggestion taken under it removes the `{}`.

### Pickers in the Editor

In a lab file's editor, a field that holds one of a set of values shows its
value with a ▾: the platform, a NOS, a profile, a credential store, a login,
a chassis kind, a template. Select it (or press Alt+Enter on the value) to
open the choices, each with a description and the current one ticked.
Choosing changes that one value and nothing else, as typing would, so undo,
drafts and Save work as usual, and the file's comments and style are kept. You
can always type a value instead. One outside the set stays as typed and is
flagged by the schema check, or as broken on the map. A file that does not
parse as YAML shows no ▾, and typing works as before.

A choice of a file ends with **Create new…**, prefilled with the name the
field holds when that file is missing. It creates the starter file and then picks
it. It is offered for a credential store, and only where you may run commands.

On a generated file, such as a bound one, the menu opens but its choices
cannot be taken until you press Edit Anyway. Password fields get no ▾.

Add Lab and creating starter files need permission to manage labs and run commands,
and Smoke Test needs permission to change the lab. Where you lack one, the
button is not shown.

## Plugins {#plugins}

Studio draws a run's reports and charts with the plugin that made the run. A
plugin that is not installed next to Studio leaves its runs partly blank, so
Studio names it instead.

Install Studio once:

```bash
uv tool install fabricgym-studio
```

Add plugins with Studio's own command, never by reinstalling Studio: a
reinstall drops any plugin left off its list.

```bash
fabricgym-studio plugins add git+ssh://git@<host>/<group>/<plugin>.git@<tag>
fabricgym-studio plugins add ../<plugin-checkout>
fabricgym-studio plugins list
fabricgym-studio plugins remove <plugin>
```

`plugins add` takes one or more package specs: a git URL pinned with
`@<tag>`, a local path to a plugin's checkout, or a package name. Adding a
plugin that is already installed replaces it, which is how you change its
version. `plugins remove` takes plugin names; a name that isn't an installed
plugin is refused, listing the installed ones. Each command keeps what is
already installed, including the other plugins, and prints the resulting
plugin list, each as `name version (namespace)`. `plugins list` prints the
installed plugins the same way, one per line, or `No plugins installed.` The
namespace is the one the package declares, which every name it registers must
sit under; it reads `none` for a package that declares none, whose
registrations FabricGym then refuses. If the install fails, uv's error is shown and nothing changes.
A plain virtual environment, rather than a `uv tool` install, uses `uv pip`,
and keeps FabricGym core and Studio at the versions installed there even when
a plugin asks for another core. A clone (`bin/fabricgym-studio`) works the
same way, installing into the clone's `.venv`. `just setup`, `just dev-link`
and `just unlink` sync with `--inexact`, so those plugins survive them, but a
plain `uv sync` there removes them; add them again afterwards. `bin/fabricgym-studio` (`uv run`) also
returns locked packages to their lockfile versions, so a plugin that needs
different versions of shared dependencies (grpcio or protobuf, say) may not
fully work from a clone; a `uv tool` install doesn't have this limitation. A
`uv tool` install keeps the constraints and overrides it was installed with.

Studio installed from a git URL without a tag follows the repository's
main branch, so `plugins add` and `plugins remove` may move it to the latest
main while they reinstall it. To upgrade Studio on purpose, keeping its
plugins, run `uv tool upgrade fabricgym-studio`. `plugins add` refuses
`fabricgym-studio` itself, since Studio is not a plugin.

Neither command restarts Studio. While the background server runs, they end
with:

```
Restart Studio to load the change: fabricgym-studio stop && fabricgym-studio start
```

`fabricgym-studio status` prints the plugins the running server loaded as
`Plugins: <names>`, or `none`. A server started by an older Studio prints
`unknown (started by an older Studio)`. When the installed plugins differ from
the loaded ones, it adds `Plugins changed since start; restart to load them.`

### A Changed Namespace

FabricGym records the namespace each plugin package declares the first time it
sees it. If a package later declares a different one, `fabricgym-studio start`
(in either mode) prints the reason and exits without serving. If you expect
the change, accept it in a terminal with `fabricgym plugins accept <package>`
and start again; Studio never accepts it for you. When a `fabricgym` command
that Studio runs for you (a lab command, creating or running an experiment)
stops for the same reason, its panel says "plugin namespace changed", shows
the command's output, and repeats that instruction. A description written by
an older core publishes no such exit code, and the failure then shows as
"exit N".

### The Missing-Plugin Banner

A banner at the top of a run, and on the compare page, says the run needs a
plugin Studio cannot use, followed by the link "How to add a plugin to
Studio". On the runs list a small icon marks such a run. There are three
kinds:

- **Not installed.** The run was made with a plugin package Studio does not
  have: "This run was made with *package version*, which isn't installed in
  Studio."
- **Older version.** The package is installed but a major version behind
  the one that made the run (for `0.x` versions, a minor version behind):
  "This run was made with *package run-version*; Studio has
  *studio-version*." A newer version than the run's never shows a banner.
- **Plugin data only.** An older run does not record its package, only the
  plugin namespace its data lives in: "This run has data from the *namespace*
  plugin, which isn't installed in Studio."

Each ends "Its reports and charts may be missing data." One line appears per
affected plugin. Runs made by FabricGym itself never show a banner, and
neither do runs whose manifest is missing or unreadable. Add the plugin as
above, restart Studio, and the banner disappears.

## Options {#options}

`start` takes these options:

`--results DIR`
: The results root to serve, the directory that holds `runs/`. The default
  is the configured one. If there is no installation and no `--results`,
  `start` exits 1 with the installation error, which says how to fix it. It
  also exits 1 when the root has no `runs/`.

`--host`, `--port`
: Where it listens: `127.0.0.1:8787` by default. The dashboard answers only
  requests addressed to a loopback name or the `--host` value. `--host
  0.0.0.0` exposes every run to the network and answers any host name.

`--render-workers N`
: How many report renders may run at once (default 1). A render over many
  runs can take several GB of memory.

`--foreground`, `-f`
: Run in the terminal until Ctrl+C.

`start` first checks the results root, then the port. If the studio's own
background server is running, `start` exits 1 and says how to stop it. If
something else already listens on the port, which includes FabricGym's own
`results serve` on the same default port, `start` and `start -f` exit 1
naming the port. Stop the other server or pass `--port`.

The background commands (`start`, `status` and `stop`) need an installation,
because the background server keeps its state there. Without one they exit 1
with the installation error. `start -f` runs without an installation when you
give it `--results`.

## Where Its Files Live {#files}

- The background server's state is `<bootstrap_dir>/fabricgym-studio.json`.
  `status` and `stop` read it. All of this needs an installation, so the
  background commands exit 1 without one; `start -f` does not use these
  files.
- Its log is `<bootstrap_dir>/logs/fabricgym-studio.log`. The bootstrap
  directory is the installation's, `~/.fabricgym` for a system install.
- Rendered reports for compare and run pages are cached in
  `<results_root>/.fabricgym-studio/compare/`.

## Cleaning the Cache {#cache}

The cache grows until you prune it. `fabricgym-studio clean` deletes cached
renders only, never a run, and without `--force` it is a dry run that lists
what it would delete and the size.

With no filter, `clean` selects every render. `--unused-for` and `--max-size`
restrict it, and both can be given together. Then it selects:

- renders of runs that no longer exist, and renders it cannot read, always;
- with `--unused-for AGE` (`12h`, `30d`, `2w`), the renders not opened within
  AGE;
- with `--max-size SIZE` (`500MB`, `2GB`, powers of 1000), the least recently
  opened of the rest until what remains fits.

For example:

- `fabricgym-studio clean` lists every render.
- `fabricgym-studio clean --force` deletes every render.
- `fabricgym-studio clean --unused-for 30d --force` deletes the stale ones.

`clean --results DIR` prunes another results root. Before the studio has
rendered anything there is nothing to clean, and `clean` says so.

An older `reports/_compare/` directory, left by `fabricgym results serve`, is
never read or deleted by the studio. Delete it by hand when you no longer
need it.
