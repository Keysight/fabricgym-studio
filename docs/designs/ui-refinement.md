---
date: 2026-11-10
---

# Studio UI Refinement

*Brings every Studio page up to the [Studio Design Language](./design-language.md):
a token-based stylesheet and a shared set of components, real progress for
lab commands and report rendering, and a redesign of the Labs pages, then
the results pages. Progress for report rendering is measured inside Studio;
step-by-step progress for lab commands needs a small addition to core, and
until core ships it those commands show activity and elapsed time. No
behaviour changes: every route keeps doing what it does. Status: designed
2026-11-10; packages A to D built 2026-11-11; package E (command steps from
core, §5.5) waits on core.*

[[toc]]

## 1. Where Studio Is Today {#today}

An audit of the templates, `static/app.css`, `static/app.js` and
`static/lab.js` against the design language. File names are under
`fabricgym_studio/`.

**One shape for everything.** The `.chip` pill is the top bar's page links
(`templates/base.html`), the run and compare tabs, the Tree and Text
switch, the pager, the Raw and Download links, the Retry and Apply buttons
(a `button` with `class="chip"`), and the run and experiment references.
A reader cannot tell a destination from an action from a label.

**No scale.** `app.css` has colour tokens but no spacing, type, radius or
elevation tokens. Padding and gaps are chosen per rule (3, 4, 6, 8, 10, 12,
16, 24 px all appear), controls have no fixed height, and `main` is `90vw`
wide at any window size.

**Rows that do not line up.** On the lab page (`templates/lab.html`) New
Pipeline and each "New site", "New fabric-spec" row is its own flex
container. Each row's label has a different length, so the inputs start at
different places and the buttons after them land wherever they fall. The
Add Lab form on the Labs page stacks a label, an input and a button with
unrelated widths.

**Waiting is a word.** While a lab command runs the output panel says
"running…" (`templates/_command_output.html`). While reports render the
page says "Rendering reports for … 12 s" (`templates/_render_reports.html`).
Panels say "loading…", the out-of-date check says "checking which are out
of date…", and the Labs list shows "…" in each row. The SQL tab's Run
button, Add Lab and Move to Workspace give no feedback at all. Nothing
tells the user how far along a task is.

**Live updates rebuild what the user is reading.** The command output
panel is replaced whole every second. That restarts any animation in it,
drops a text selection in the output, and is why `lab.js` has to restore
the scroll position by hand.

**Emoji as icons.** The theme switch (☀️, 🌙), the four effect marks in
`lab/effects.py` (✎, 👁, ⚠, ✖), warning marks (⚠) and the draft dot
render differently on every platform and ignore the theme.

**A pipeline wider than the window.** Each pipeline is a left-to-right
flow chart of nine columns (`templates/_pipeline.html`). With real file
names it is wider than a normal window and scrolls sideways inside its
card, as the "Share with other labs" table does.

**Loud where it should be quiet.** Every command button on a lab page is a
solid block of saturated colour with two lines of text, so a lab with five
pipelines shows fifteen or more. An out-of-date Build gets a 3 px outline
on top. The state that matters, "out of date", is plain coloured text.

**Unfinished states.** Empty lists are a muted sentence. Status badges show
the raw value (`live`, `incomplete`). Reasons for a failure are in `title`
attributes, which a keyboard cannot reach. The Monaco editor stays light in
the dark theme (already in `TODO.md`). White text on the active chip's
`#3987e5` is below AA contrast. The stylesheet names Inter but Studio ships
no font, so each machine draws a different one. One `style` attribute sizes
the report frames inline.

**What is already right** and is kept: the server-read theme cookie with
no flash; the effect levels and their three cues; `dialog` elements for
confirmations; htmx for partial updates; the vendoring discipline in
`static/vendor/VERSIONS.md`; content-hashed asset links.

## 2. Goals, Non-goals and Anti-goals {#goals}

**Goals**

- Every page conforms to the design language, in both themes.
- One stylesheet built on the language's tokens, and one file of template
  macros through which every button, badge, tag, banner, tab, empty state
  and task panel is drawn.
- Every wait over 300 ms shows feedback, and every task over 2 seconds
  shows a task panel with elapsed time: lab commands, report rendering,
  SQL queries.
- Report rendering shows a true fraction ("3 of 8") and its place in the
  queue.
- Lab commands show a true fraction once core reports steps (§5.5), and
  honest activity until then.
- The Labs list and the lab page are redesigned first and most carefully,
  including the aligned Create card.
- A gallery page shows every component in every state, as the reference a
  person checks the look against.

**Non-goals**

- New features. No route, command, permission or data changes meaning.
  The work package that adds render progress adds a field to an internal
  job; that is the only backend behaviour added in Studio.
- A front-end framework or a JavaScript build step for Studio's own pages.
- Cancelling a running lab command or render from the page. Stopping a
  deploy part-way is a safety design of its own.
- A redesign of report pages. They are core's, drawn in a sandboxed frame.
- Automated screenshot comparison.
- A layout designed for phones. Pages must not break at 768 px; narrower
  is best effort.

**Anti-goals**

- **Fake progress.** A bar that moves on a timer, or a percentage with
  nothing behind it, would make the interface less trustworthy than the
  word "running…" is today.
- **Guessing steps from output.** Studio must not parse a command's
  printed text to infer progress. Core's wording is not a contract, and a
  wrong bar on a deploy is worse than none.
- **Losing the safety cues.** A calmer lab page must not make it easier to
  mistake Deploy or Cleanup for something harmless. The effect cues and
  the confirmations stay.
- **Restyling by exception.** A page-specific override that bypasses a
  token or a macro is how the current state came about.

## 3. Foundations {#foundations}

### 3.1 Stylesheet {#stylesheet}

`static/app.css` is rewritten on the language's tokens
([Foundations](./design-language.md#foundations)): surfaces, text, accent,
status tones, effects, syntax, the type scale, the spacing scale, radii,
elevation, motion. The old names (`--bg`, `--bg-elevated`, `--chip-active`,
`--field-bg`, `--live-bg` and the rest) go; nothing outside Studio's own
stylesheet reads them (the editor bundle and the plugins were checked).

Rules the stylesheet keeps:

- A literal colour, length off the scale, radius, shadow or duration
  appears only where a token is defined.
- Component styles select on the component's class, never on a page or an
  element id. Page-specific rules are layout only (grid areas, widths).
- The file may be split (tokens, base, components, pages) and served as
  several hashed files; the asset map in `app.py` lists them. There is
  still no build step.

The dark `--surface-raised` stays `#1f2229`, the value core's
`FABRICGYM_DARK_TEMPLATE` draws charts on. The CodeMirror dark overrides
and the `--tok-*` palette carry over, re-pointed at the new surface and
text tokens.

### 3.2 Font and Icons {#assets}

Both are vendored under `static/vendor/` with a row and a hash each in
`VERSIONS.md`, as the other assets are.

- **Inter**, the variable `woff2` (roman only), with its OFL licence file.
  Loaded with `font-display: swap`; the system stack stays as the
  fallback.
- **Lucide**, as one SVG sprite of only the icons Studio uses, with its ISC
  licence. A script under `scripts/` assembles the sprite from a pinned
  Lucide release so the set can be extended and regenerated; the sprite is
  committed, as the editor bundle is.

`lab/effects.py` changes from a glyph and a phrase per effect to an icon
name and a phrase. The phrases do not change.

### 3.3 Template Macros {#macros}

A new `templates/_ui.html` holds one macro per component in the language:
icon, button, command button, link button, status badge, tag, chip, banner,
empty state, page header, section header, tabs, segmented control,
skeleton, well, field and form grid, pager, and task panel. Pages call the
macros; they do not write the markup. `_pipeline.html`'s `cmd_button` moves
there and gains the quiet and solid strengths.

One macro also owns the mapping from a raw state to its badge (tone, icon,
label), following the table in
[Status, Tags and Chips](./design-language.md#status). A state it does not
know is drawn neutral with its own text.

### 3.4 The Shell {#shell}

`templates/base.html` becomes the language's
[shell](./design-language.md#shell): a sticky 48 px top bar with text
links, the theme switch as an icon segmented control, the page progress
line under it, and a content column of at most 1440 px. SQL, time series
and compare opt into full width through a block. CodeMirror and Plotly
stop loading on pages that use neither (today every page loads both).

A toast region and one polite live region sit at the end of `body` for
every page.

### 3.5 The Gallery {#gallery}

A page at `/design` renders every macro in every variant and state (each
button variant at rest, disabled and busy; each badge; a task panel
queued, indeterminate, determinate, finished and failed; a form grid; a
table; banners; an empty state; a dialog) from fixed sample data. It has
no link in the top bar. It is the reference a person checks the look
against in both themes, and the page a new component is added to first.

## 4. Feedback Plumbing {#feedback}

Small, general mechanisms, built once in `app.js` and the stylesheet.

- **Busy controls.** htmx marks the element that issued a request with
  `htmx-request` for the request's duration. The stylesheet turns that
  class on a button into the busy state, so no page writes script for it.
  The two plain form posts (Add Lab, Move to Workspace) become htmx
  requests or get the same class on submit.
- **Page progress line.** Shown when a request the user started has run
  for 300 ms, hidden when the last such request ends.
- **Polling is silent.** Requests fired by a timer (`every 1s`,
  `every 5s`, `load delay`) trigger neither the busy state nor the page
  line. They are told apart by their trigger, not by their address.
- **Skeletons.** Each region filled on load is given a skeleton shaped
  like its content in place of "loading…": panel cards (a title bar and a
  chart-height block), the runs table (rows), the Labs status column, the
  lab page's pipeline status, the SQL sidebar's metric lists. The skeleton
  has the height of typical content so the page does not jump when the
  content arrives.
- **Toasts.** Fired by a response header from the server, so the template
  that did the work also words the confirmation. Used for Add Lab, Move to
  Workspace and Copy.
- **Failures.** A request that fails with no place to show its error (a
  network failure, a 5xx on a polling request) raises a danger banner at
  the top of the content column saying the studio could not be reached,
  cleared by the next request that succeeds. Today such a failure shows
  nothing.

## 5. Task Progress {#tasks}

### 5.1 One Component {#task-component}

The `task_panel` macro draws the language's
[task panel](./design-language.md#task-panel) from one small view model,
whatever the task:

| Field | Meaning |
|---|---|
| `title`, `icon` | What the task is and what it acts on |
| `state` | `queued`, `running`, `finished`, `failed`, `unfinished` |
| `started_at` | Server time the task began; the page ticks elapsed time from it |
| `duration` | Set when the task has ended |
| `steps` | Optional `done`, `total` and `label`; absent means indeterminate |
| `activity` | Optional line of text shown when there are no steps |
| `queue_ahead` | Optional count, when queued |
| `reason` | Why it failed, when it did |
| `detail` | Optional output well |

Elapsed time is computed in the page from `started_at`, corrected for the
difference between the server's clock and the browser's (the server sends
its current time with the panel). It does not depend on how often the page
polls.

The panel has a stable element for the bar and the step line that a poll
updates in place; how (narrower swap targets, out-of-band swaps of
attributes, htmx's preserve, or a morphing swap) is the builder's choice.
The requirement is the language's: the animation does not restart, the
elapsed time does not flicker, and a selection in the output survives.

While any task panel on the page is running, the document title is
prefixed with the task and state, and restored when it ends.

### 5.2 Report Rendering {#render-progress}

The render worker (`render_worker.py`) already loops over every registered
report. It gains a progress record:

- Before each report, the worker writes `progress.json` into its staging
  directory, atomically (write a temporary file, then replace): the number
  of reports finished, the total, and the title of the one starting.
- `RenderJobs` reads that file when it takes a job's snapshot and exposes
  it on the job. A missing or unreadable file means "no steps yet", never
  an error.
- For a waiting job, `RenderJobs` reports how many renders are ahead of it
  (those running plus those earlier in the queue).

`templates/_render_reports.html` draws a task panel in place of the two
muted sentences:

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ ▤ Rendering Reports · 4 runs                           ◌ Running   0:12  │
│ ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░ │
│ Report 3 of 8 · Link Utilisation                                         │
└──────────────────────────────────────────────────────────────────────────┘
```

Queued, it reads "Queued · 1 render ahead" with an empty track. A render
served from the cache shows no panel at all. On failure the panel stays,
in the danger tone, with the failure text in a well and Retry as its
action. The 2-second reload stays as the transport but updates the panel
in place. Because the steps are reports of very different cost, the bar is
a count of reports, and says so; it is not presented as time.

This applies wherever the partial is used: a run's Reports tab, compare
reports, and an experiment's report.

### 5.3 Lab Commands, Now {#command-progress}

Until core reports steps, a lab command's panel is indeterminate and
honest:

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ ⚠ Deploy leaf-spine @ lab1               ◌ Running   0:42  [Hide Output] │
│ ░░░░░░▓▓▓▓▓▓▓▓░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░ │
│ Configuring BGP on leaf2                                                 │
│ ┌──────────────────────────────────────────────────── Copy  Wrap ─────┐  │
│ │ …output…                                                            │  │
│ └─────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────┘
```

- The title is the action and the pipeline or file it acts on, with the
  effect's icon. The exact command line moves into the well's header,
  with Copy.
- The step line is the last non-empty line of output, cut to one line.
  This is display of the output, not inference from it: nothing is parsed.
- The states map from what the page already knows: running; exit 0 is
  finished; any other exit is failed, with "exit N" as the reason; a run
  restored after a restart with no exit status is `unfinished` ("did not
  finish while the studio ran"), in the warning tone.
- The acceptance step becomes the panel's footer: a warning banner with
  the solid command button. The banner's title is the warning's own last
  line of output, falling back to "Deploy stopped on the warning above"
  when there is none; its body asks "Run it again, accepting the
  warning?". The button names the command and its target as the first
  confirmation did: "Deploy leaf-spine@lab1 Anyway". The panel above it
  stays failed.

### 5.4 Appended Output {#output}

The output well stops being re-sent whole. Each poll asks for the output
after the position it already has and appends what comes back; the state,
step line and bar are updated beside it. The position is absolute in the
run's output, so it stays right when the run's buffer (1 MiB) drops its
oldest text; a poll whose position has been dropped gets a marker line
saying earlier output was trimmed, then the rest.

The well's toolbar has Copy (the whole output so far), Wrap, and Follow.
Wrap starts on: the runner starts every command with `COLUMNS` too wide
for Rich to break a line (its stdout is a pipe, so it would break at 80),
and the well wraps the output in the browser at the window's width when it
is read, so it reflows on a resize; Wrap off scrolls long lines instead.
Follow is on while the well is scrolled to its end and turns off when the
reader scrolls up, which is the rule `lab.js` implements today by
restoring the scroll after each swap; that code goes.

### 5.5 Lab Commands, With Steps From Core {#core-progress}

Real fractions for build, discover, deploy and cleanup need the command to
say what step it is on. Lab Browser already
lists "Build, discover and deploy as calls, with structured progress and
errors" as something Studio would take from core. Core owns that format,
as it owns the installation description. What Studio needs from it:

1. **Opt-in through the installation description.** A command that can
   report progress declares it there, with how Studio asks for it (an
   added argument or an environment variable naming a file). A command
   that declares nothing keeps §5.3's panel. Studio passes nothing a
   description did not declare, as with every other argument.
2. **A side channel, not the output.** Progress is written somewhere other
   than the command's standard output and error, which remain the text a
   person reads.
3. **Core's existing progress model.** Each record carries what
   `fabricgym.workloads` progress events already carry: levels, outermost
   first, each with a label, a current position, a total and an optional
   detail. Studio shows the outermost level as the bar and the levels as
   the step line ("Node 3 of 7 · leaf2 · Step 2 of 5 · BGP").
4. **Append-only, one record per line**, so Studio can read it while it
   is written, and so a half-written last line is simply not read yet.
5. **Optional estimate.** If core's records carry its estimate of time
   remaining, the panel shows it; without one, it shows none.

Studio treats an unreadable record as absent, never as a failure of the
command. This part ships after core does and Studio pins that core
release; nothing else in this spec waits for it.

### 5.6 Other Waits {#other-waits}

| Where | Today | Becomes |
|---|---|---|
| SQL, Run | Nothing | Run goes busy; the result region shows a skeleton table; after 2 s a task panel with elapsed time, and "Building `<table>`" as its activity when the query names a table built on first use. The result's footer states rows and time taken |
| Labs list, out-of-date counts | "…" per row | A skeleton badge per row |
| Lab page, out-of-date check | "checking which are out of date…" | A skeleton badge on each pipeline, and a spinner badge beside the Pipelines heading |
| Run and compare panels | "loading…" | A chart panel reserves the chart's height with a skeleton chart, and a table panel loads as skeleton rows; a failed panel shows a danger banner in the card with Retry |
| File page, checking and saving | "Checking…", "Saving…" text | Inline status with a spinner; Save goes busy; "Saved" with a check for 2 s |
| Cleanup's dialog, getting the plan | The dialog appears when the plan is ready | The button goes busy; past 300 ms the dialog opens at once with a skeleton plan |
| Add Lab, Move to Workspace | Full page reload | Busy button, then a toast and an in-place refresh |

## 6. The Labs Pages {#labs}

### 6.1 Labs {#labs-list}

```text
Labs                                                           [ + Add Lab ]
3 labs · ~/fabricgym

┌──────────────────────────────────────────────────────────────────────────┐
│ LAB                                    PIPELINES   STATUS                │
├──────────────────────────────────────────────────────────────────────────┤
│ Workspace                                      2   ● Up to date          │
│ ~/fabricgym/fabric                                                       │
│ lab1                                           3   ● 1 out of date       │
│ ~/labs/lab1                                                              │
│ rack-b                                         2   ◌ Deploy running 42 s │
│ ~/labs/rack-b                                                            │
│ old-lab                                        –   ⚠ Directory missing   │
│ ~/labs/old-lab                                                           │
└──────────────────────────────────────────────────────────────────────────┘

Installation
┌──────────────────────────────────────────────────────────────────────────┐
│ config/labs.yaml                                                         │
│ config/…                                                 Not created yet │
└──────────────────────────────────────────────────────────────────────────┘
```

- **Add Lab** is the page's primary action, in the page header. It opens a
  480 px dialog with the path field, its help text and the error beside
  the field. The always-open form at the foot of the page goes. On a
  read-only studio the button is disabled and says why.
- The table is in a card. The lab's name and, under it, its path in muted
  monospace share the first column, so a long path no longer pushes the
  other columns around. The path is one line, with the server's home
  directory shown as `~`. A path too long for its cell is cut in the
  middle: the last segment stays whole. Its full path is the tip, on
  hover and focus. The page's meta line shows the workspace the same way.
  The whole row opens the lab.
- **Pipelines** is a right-aligned number.
- **Status** replaces "Out of date": one badge per lab, in this order of
  precedence:
  1. a problem with the lab (danger or warning, with the reason written
     out under the badge);
  2. a command running in it (info, with the action and elapsed time:
     "Deploy running 42 s");
  3. "Check failed" (danger, reason beside it);
  4. an out-of-date count (warning, "1 out of date");
  5. "No pipelines" for a lab with none, as muted words, not a badge;
  6. a dash for a lab with no check, with a tip saying why;
  7. "Up to date" (quiet success).

  A failed check outranks a count, because a count from the deployed
  files alone is not the whole answer. A lab with no pipelines never
  reads "Up to date". Which labs have a command running is added to the
  existing counts partial.
- Version and labs-file problems are banners above the table, with the
  link to the file as the banner's action.
- **Installation** is a card listing the files as rows, each a link, with
  a "Not created yet" tag where that applies.
- With only the Workspace lab listed, an empty state under the table says
  what a lab is and offers Add Lab.

### 6.2 A Lab {#lab-page}

```text
Labs / lab1
lab1   ● 1 out of date
~/labs/lab1  ⧉

┌ task panel: the running or last command (§5.3) ──────────────────────────┐
└──────────────────────────────────────────────────────────────────────────┘

Pipelines (2)
┌──────────────────────────────────────────────────────────────────────────┐
│ leaf-spine @ lab1                                        ● Out of date   │
│ ──────────────────────────────────────────────────────────────────────── │
│ ○ Inputs    specs/leaf-spine.yaml   sites/lab1.yaml          [ Discover ] │
│ │           sites/lab1.discovered.yaml                                   │
│ ● Bound     bound/leaf-spine.lab1.yaml                       [ Build •  ] │
│ │           The spec changed since this was built                        │
│ ○ Deployed  deployed/leaf-spine.lab1.yaml          [ Deploy ] [ Cleanup ] │
│ ──────────────────────────────────────────────────────────────────────── │
│ Uses  profiles/…   credentials/…                                         │
└──────────────────────────────────────────────────────────────────────────┘
Legend: (pen) writes a local file · (eye) reads the lab · (triangle) changes the lab · (trash) tears down the lab

Create
┌──────────────────────────────────────────────────────────────────────────┐
│ Pipeline       [ Spec  leaf-spine  ▾ ] [ Site  lab1  ▾ ]   [ ✎ Build   ] │
│ Site           [ name                                  ]   [ ✎ Create  ] │
│ Fabric Spec    [ name                                  ]   [ ✎ Create  ] │
└──────────────────────────────────────────────────────────────────────────┘

Files
  Not in a Pipeline (2) · Deployed Files Not Linked (1) · Other Files (4)
```

**Page header.** Breadcrumb, the lab's name, a status badge summarising
the pipelines, and the root path in monospace with a Copy button. The
header's badge is the lab's Labs list status, in the same precedence
(§6.1). A lab with no pipelines, or with no check, has no badge in its
header; an empty lab's Pipelines state says so. The read-only notice,
version warning and lab problem are banners under it.

**A lab with a problem.** The header's badge is the list's ("Directory
missing"), without the reason, which is the banner's body. The banner is
danger, with a title naming the problem ("This lab's directory is
missing") and "Open the Labs File" as its action, the link the Labs page
uses. Nothing is drawn below it: no task panel, pipelines or files.

**Task panel.** Under the header. While a command runs it is open and
stays in view at the top of the window when the page scrolls, so the user
can look through the pipelines without losing sight of it. When nothing
has run it is not drawn (today: "No command has run in this lab yet").
After a command ends it is one summary row with Show Output. It replaces
the "This lab is running …; its commands are disabled" notice: the
disabled command buttons say that on hover and focus instead.

While the panel is stuck at the top of the window, its open output folds
to the head, the bar and the step line, so it covers little of the window.
The output opens again once the panel is back in its place. The page
under the panel does not move: the panel keeps the folded height as its
margin. Show Output while stuck is the user's call, and the output stays
open until the panel is next stuck. An output holding the focus is never
folded.

**Pipelines.** Each pipeline is a card: a header row with the pipeline's
name on the left and its status badge on the right; its stages; a
footer row for the files it uses and its plugin files.

A pipeline is drawn as **vertical stages**, one row each, joined by a rail
down the left: Inputs (the spec, the site and the discovered file), Bound,
and Deployed. Each row has the stage's name, its files, and on the right
the command that produces that stage: Discover on Inputs, Build on Bound,
Deploy on Deployed, with Cleanup beside Deploy. Today's left-to-right flow
chart (`templates/_pipeline.html`) is wider than a normal window once file
names are real, and scrolls sideways inside its card; that chart and its
`overflow-x` go. In the stages:

- Files wrap within their row, and a name too long for the row is cut
  with an ellipsis and shown in full on hover and focus. A pipeline never
  scrolls sideways at any width; under 768 px a row's label, files and
  commands stack.
- The command column is the same width in every pipeline on the page, so
  all the lab's commands line up down the page
  ([Alignment](./design-language.md#alignment)). Within it, the flow
  commands (Discover, Build, Deploy) share one column and Cleanup has its
  own at the right edge, so a stage with one flow command stops short of
  that edge (§10).
- A stage with several files of the same kind (several deployed files)
  lists them one per line, each with its own Cleanup on the right; Deploy
  stays on the stage's first line.
- A stage with no file yet shows the missing-file text ("not built yet")
  in the files column, and its command is still offered.
- A pipeline whose spec file is missing reads a "Spec missing" warning
  badge where it would otherwise have no badge or "Not checked" (an
  out-of-date, adopted or unresolvable pipeline, or one whose own check
  row is an error, keeps its own), and its Inputs
  stage has a filled warning dot on the rail. Its Build is
  off, and its tip says why: "Build: writes a local file. No spec file to
  build from." Discover and Deploy stay on.

- Command buttons are the quiet strength at 28 px, one line, icon and
  name. One legend line under the last pipeline gives each effect's icon
  and phrase, and each button's tooltip and accessible name carry the
  phrase.
- File nodes follow the language's
  [file node](./design-language.md#data): the file-kind icon carries the
  origin (written or generated), and a generated node keeps its dashed
  edge. A missing file is muted text with no edge. In the Files tables a
  node has no box at all, and its icon alone carries the origin.
- "Out of date" is a warning badge on the pipeline's header; the stage it
  applies to has a filled warning dot on the rail and the reason in words
  beside its file, and the Build or Deploy that would fix it gets the
  attention mark. The 3 px outlines and 2 px warning borders go.
- The button of the command now running is busy; the others are disabled.
- When the lab's out-of-date check fails, each pipeline reads a neutral
  "Not checked", and the one "Check failed", with its reason, is the
  header's.
- The rail is drawn in the stylesheet; the inline SVG connectors go.

**Create.** One section, with a Create heading over one untitled card,
replaces the separate "New Pipeline" and "New" sections. The card is one
form grid ([Forms](./design-language.md#forms)): a
label column, a field column of one width, and an action column of equal
width buttons. Each row is still its own form posting what it posts today;
the rows share the card's column tracks (CSS subgrid), which is what makes
the fields and buttons line up whatever the labels' lengths. The Pipeline
row's two selects divide the field column. Row labels are the kind's name
in Title Case; the buttons read Build and Create. They are quiet, at
32 px here, the height of the fields beside them. A name the server
refuses is reported under its field, not in the output panel.

The card is at the page's foot, under the pipelines, so the Pipelines
header's action is a **Create** link to it: it scrolls the Create section
into view below the top bar and focuses the card's first field. A viewer
who may not run commands gets no link, as they get no card.

A Create keeps the page where it was. While it runs its task panel sticks
under the top bar, and when it ends the lab body is redrawn and the guide
reloads above the card; the browser's scroll anchoring does not hold the
card through that, so lab.js pins the Create card's heading where it was on
screen when the Create was sent, until a few seconds after the redraw or
until the user scrolls. The row the Create was typed in then names the file
it made with an **Edit** link to its editor, and the finished task panel
(above, out of view by then) has the same link. The page does not go to the
editor by itself: several files are often created in a row.

**Pipelines collapse.** Each pipeline card (charted, or the guide's own) is a
details whose summary is its header: a chevron, its name and its status
badge, so a closed pipeline still says how it stands. With one pipeline in
the lab it is open; with more they start closed. What the user opens or
closes is kept across the redraws commands cause, and for the session. The
guide updates only the Pipelines count (`#pipelines-count`), so the header
keeps its Create link.

**Files.** The four loose lists (not in a pipeline, deployed files not
linked, other files, share with other labs) become one Files section of
compact tables with the same columns: file node, kind, a note, and
right-aligned row actions (Cleanup; Move to Workspace as a quiet button
with a toast on success). Each list keeps its heading and count and is
omitted when empty. Plugin warnings are banners at the top of the page,
not a section at its foot.

**The Workspace lab** uses the same header, without a pipeline summary,
with its explanatory paragraph as the page's meta text. It draws no
pipelines: its Pipelines section is a card saying
pipelines belong in a lab, with a Go to Labs link, then a Files That Belong
in a Lab list (the files there that are neither shared setup nor shipped,
a live deployment with its Cleanup). It has no Create card and no New; its
Files section is one table of the rest, with a shipped tag where setup put
the file there.

### 6.3 Command Dialogs {#dialogs}

The dialog keeps its content and its order. It takes the language's
[dialog](./design-language.md#dialogs) anatomy: the effect band as its
header (solid, with icon, action, target and phrase), a scrolling body, and
a footer that stays in view with Cancel and the solid command button. The
subject list becomes a key and value list on the form grid; the command
line is a well with Copy; user-supplied values are a form grid whose
"Update Command" is secondary; the cleanup plan's steps are a list with
tags, refusals first as danger banners. Width 640 px, 880 px for cleanup.
Focus starts on Cancel for `changes-lab` and `tears-down` commands.

### 6.4 The File Page {#file-page}

- The page header carries the file's name, its kind as a tag, and on the
  right the Save button (primary) with its inline status to its left. The
  header row stays in view above the editor.
- Cmd+S or Ctrl+S saves from anywhere on the page, and Save's tip names
  the key in the platform's words ("Save · Cmd+S"). Escape in the editor
  moves the focus to Save, unless one of the editor's own widgets
  (suggestions, find) is open, which Escape closes first.
- The draft, read-only, shipped and masked notes are banners, the draft's
  Restore and Discard and the conflict's Reload and Overwrite being their
  actions, in that order: the way out first. Overwrite is a danger button.
- A read-only file has one note. When the reason is routine (the file is
  generated, or is not one the studio writes), the note is info and says
  what to do instead ("Edit the files it is built from, then build it
  again."); any other reason keeps the warning tone. A shipped file's
  sentence joins that note rather than standing as a second banner.
- Schema problems are listed in a card under the header; each line jumps
  to its place in the editor. An unchanged file is checked once when the
  page opens, so a file that fails its schema shows its problems before
  any edit.
- The editor fills the remaining height of the window and follows the
  theme (the open item in `TODO.md`).
- The read-only file viewer's toolbar uses a segmented control for Tree
  and Text and quiet buttons for Expand All, Collapse All, Raw and
  Download, right-aligned, with the size as meta text.

## 7. The Results Pages {#results}

The same foundations applied; fewer decisions.

- **Test Runs.** A toolbar above the table: the three filters on the left
  with visible labels, and on the right the compare action, disabled until
  two runs are picked and then primary and counted ("Compare 3 Runs"). The
  table sits in a card with a sticky header; State is a status badge;
  durations and report counts are right-aligned; experiment references are
  chips. The refresh, every 10 s while a run is live and every 60 s
  otherwise, as now, updates rows in place with no flicker and keeps the
  selection. "Serving `<path>`" moves to the page
  header's meta line. No runs, and no runs matching, are two different
  empty states.
- **Run.** The page header carries the run id (monospace, with Copy), its
  state badge, name, duration and experiment chips. Tabs are tabs. Panel
  cards have a header row (title on the left, the severity filter and
  "Show SQL" as quiet controls on the right) and reserve their chart's
  height. The Overview's sections are key and value lists in cards.
- **Reports** (run, compare, experiment). The task panel of §5.2. When
  done, each report is a collapsible card with its title, id and verdict
  badge on the header row and "Open Full Page" as a quiet action there;
  reports that do not apply stay folded into one muted card. "Show
  findings" is a switch in the section header. The frame's size comes from
  the stylesheet.
- **Compare.** The page header carries the count, the experiment link and
  the span; the compared runs are chips; "Open in SQL" is a secondary
  action in the header, not a tab.
- **Experiments, Experiment, Methodologies.** Tables in cards with status
  badges. On an experiment, "Open Report" is the page's primary action in
  the header, with the reason beside it when it is not yet available;
  "Apply Choices" is a secondary button right-aligned under the slots
  table.
- **SQL.** The sidebar is a panel with a sticky search field; the editor's
  toolbar puts scope and runs on the left and Download CSV (secondary) and
  Run (primary, with its shortcut as a hint) on the right; the result is a
  dense table in a card with rows and time in its footer.
- **Errors.** `error.html` and `not_found.html` use the page header and one
  banner with the way back.

## 8. Order of Work {#phases}

Each package leaves Studio shippable and is reviewed against the gallery.

| Package | Contains | Depends on |
|---|---|---|
| **A. Foundations** | Tokens and stylesheet, font, icon sprite, `_ui.html`, the shell, the gallery. Every template moved onto the macros with no layout redesign | – |
| **B. Feedback** | §4, the task panel, render progress (§5.2), command panel and appended output (§5.3, §5.4), the other waits (§5.6) | A |
| **C. Labs** | §6: Labs list, lab page, dialogs, file page | A, B |
| **D. Results** | §7 | A, B |
| **E. Command steps** | §5.5: core's progress records, then Studio reading them | B, and a core release |

A alone already fixes the fonts, icons, contrast, spacing and control
sizes everywhere. C and D can run in parallel. E has no date of its own:
it follows core.

When built, the design documents that describe the old look are brought
up to date in the same change: the "Look" paragraph of
Results Dashboard and the "Colours" item
of Lab Browser point here, and Studio's usage
documentation (`fabricgym_studio/docs/usage.md`) is checked for the words
it uses for controls.

## 9. How It Is Verified {#verify}

The look itself is judged by a person, on the gallery and the real pages,
in both themes. Tests hold the rules that can be stated as data.

- **Contrast.** A test reads the token values from the stylesheet and
  checks every text and surface pair the language pairs, in both themes,
  against 4.5:1, and control edges and icons against 3:1. It must fail
  when one token is nudged below the line.
- **Token discipline.** A test fails on a literal colour outside the token
  definitions, on a `style` attribute in a template, and on an emoji or
  pictograph character in a template or in `lab/effects.py`.
- **Macro discipline.** A test fails on a raw `button` element or a
  `class="chip"`, `class="badge"` or `class="card"` written in any
  template other than `_ui.html`.
- **Vendoring.** The existing vendor test covers the font and sprite
  hashes; a test checks every icon name a template or macro uses is in
  the sprite.
- **Render progress.** With a stand-in worker (the `command` parameter
  `RenderJobs` already takes), a job's snapshot reports the steps the
  worker wrote, a missing or malformed file reports none, a waiting job
  reports its place in the queue, and the partial renders a progress bar
  whose value is the count.
- **Command panel.** The states of §5.3 each render their badge and
  reason; a poll with a position returns only the output after it; a
  position older than the buffer returns the trimmed marker.
- **Pages.** The existing page tests are updated for the new markup. They
  assert on roles, labels and text a user sees (a progress bar, a button
  named "Add Lab", a badge reading "Out of date"), not on class names, so
  they do not break on the next restyle. About 76 test lines touch class
  names or the pill today.
- **By hand, per package**: both themes; keyboard only through Add Lab,
  Build, a Deploy confirmation and a Save; 768 px wide; reduced motion; a
  command watched from start to finish while selecting text in its
  output; a render watched with a second one queued behind it.

Each discipline test is shown to fail on a seeded violation before it is
trusted.

## 10. Calls I Made {#calls}

The user asked for the design language and this spec, named progress bars
for slow tasks and aligned buttons on adjacent lines (the lab page's "New
site" and "New fabric-spec"), set the bar at the best enterprise products,
and left the rest to my judgement. The language's own calls are in
[its table](./design-language.md#calls). The calls below are this spec's.

| Call | Rationale | To reverse |
|---|---|---|
| Lab commands get an honest indeterminate bar now, and a real one only when core reports steps | Fake progress and parsing output are both anti-goals; core already has a progress model for workloads | Accept a heuristic bar (not recommended) |
| Render progress counts reports, written by the worker to a file | The worker already loops over reports and already writes its results to that directory; no new channel | Keep it indeterminate |
| The step line of a command without steps is its last output line | It shows the task is alive and what it is doing with no interpretation | Show only elapsed time |
| Output is appended, not re-sent | The only way a selection and the bar's animation survive a poll; also less data each second | Keep whole-panel swaps and accept both losses |
| Add Lab becomes a dialog opened from the page header | The page's main action belongs at the top; a form at the foot of a list is rarely seen | Keep the inline form, on the form grid |
| Pipelines are vertical stages, not a left-to-right flow chart | The user's decision, after seeing the chart scroll sideways in the lookbook: a pipeline must fit a normal window, using vertical steps. That every pipeline is drawn this way at every width (not only when it would overflow), and the three stage names, are my calls: one layout is simpler than two, and it puts every command in one column. Lab Browser left how the chart is drawn to the builder | Keep the horizontal chart for wide windows and switch to stages when it would overflow |
| One Create card on the form grid, rows kept as separate forms | It is the alignment fix asked for, with no change to what is posted | One form with a kind selector |
| The task panel stays in view while a command runs, its output folded to the head, bar and step line while it is stuck | A deploy can take minutes and the pipelines are below it; an open output stuck at the top would cover most of a short window. The folded height is kept as the panel's margin, so the page never moves | Leave it in the flow, or stick it with a capped well |
| "Out of date" on the Labs list becomes a Status column | A lab has one most important state at a time: broken, busy, stale or fine | Keep the single count |
| A failed check outranks an out-of-date count in the Status column (§6.1) | A count from the deployed files alone is not the whole answer when the check itself failed; showing it would read as the lab's state | Put the count first and the failure after it |
| A lab with no pipelines reads a muted "No pipelines" in the list and has no badge in its header | "Up to date" on an empty lab is a green mark for nothing checked. The header and the list share one precedence | Show "Up to date" for an empty lab |
| Within the command column, the flow commands share one column and Cleanup has its own | The safer layout: Discover, Build and Deploy line up in one column and every teardown in another, so Cleanup never sits where a flow command sits on another row. It departs from the drawing, which right-aligns a stage's single command, and from the language's shared right edge | A stage line with one command puts it in the right slot, so Build and Cleanup share a column on different rows |
| The effect phrase leaves the quiet buttons for a legend line, tooltips and accessible names | Kept from the language; here it is what lets chart buttons be one line | Solid, two-line buttons as today |
| A gallery page rather than screenshot tests | A person judges the look; screenshot tests are brittle across fonts and machines | Add screenshot comparison later |
| Tests assert on roles and visible text | Dozens of assertions tied to class names are what make a restyle expensive today | Keep class assertions |
| No cancel button | Out of scope and a safety question for deploys | A follow-up design |
| Five packages, foundations first | Each ships alone; the Labs pages depend on the first two | Do Labs first on the old stylesheet and convert twice |
| Test Runs keeps its refresh of every 10 s while a run is live (60 s otherwise) | §7 described today's refresh, "as now", and today's is 10 s; a 5 s poll would be a behaviour change | Poll every 5 s |
| Compare's run chips wrap; Test Runs' and the Run header's truncate, the whole name in a tip | The end of a long run name is often what tells compared runs apart, and the language wraps what the user must read in full; elsewhere a chip names one experiment and must not push the page sideways | Truncate Compare's chips too |
| A report card's Open Full Page stays inside its summary, which is named by the title alone (`aria-labelledby`) | A scripted disclosure would lose the native `<details>` behaviour and the hook that loads the report as it opens; keyboard order and clicks already work | Move the link out of the summary, or script the disclosure |
| Tab leaves the SQL editor; Ctrl/Cmd-] and Ctrl/Cmd-[ indent | An editor that keeps Tab is a keyboard trap ([Accessibility](./design-language.md#accessibility)) | Let Tab indent again |
| The compare Timeseries chart's Show SQL is bound by the SQL page (`?metric=`) | The chart is no registered panel, and a header link drawn once cannot carry the query each poll binds; the SQL page binds it as it binds a run panel's | Write the bound SQL into the link |
| Download CSV exports the editor's current query | The pager pages the query that is shown; a CSV is a new export of what the editor holds | Export the shown query |
| On an experiment, Open Report is drawn disabled with its reason until the report can open, and is absent when the methodology names no report | A disabled primary action with its reason says what is missing; a report that never opens needs no control, only the note "This methodology names no report." | Hide Open Report until it can open |
| htmx's console errors for a request that an SQL take-over aborts are accepted | They come from the vendored htmx 2.0.4 and predate this work; the take-over itself is right | Silence htmx's abort logging |

## 11. Left to the Builder {#builder}

- The stylesheet's file split and class names.
- The exact Lucide icons beyond the four effect icons, and the sprite
  script.
- How the task panel is updated in place (§5.1) and the route shape for
  appended output.
- The skeletons' exact shapes.
- How toasts are triggered from a response.
- Tooltip mechanics, provided they open on focus as well as hover.
- The wording of empty states and banners, within the language's
  [Words](./design-language.md#words).
- The mechanism core uses to deliver progress records (§5.5), which is
  core's to choose.

## 12. Risks to Check First {#risks}

- **Light charts on a white card.** The light theme's raised surface
  becomes white. The light report template is used unchanged; confirm its
  paper colour sits well on white before the token is fixed, or the light
  chart surface becomes its own token.
- **Subgrid and `color-mix`.** The Create card and the quiet command
  buttons rely on them. Both are in every current browser; confirm the
  oldest browser Studio is expected to run in.
- **Preserving elements across htmx swaps.** The in-place task panel is
  the one piece with real front-end risk. Prove it on the gallery with a
  fake task before building on it.
- **Sticky task panel and the sticky top bar** on a short window: the two
  together must leave room to read the pipelines. A cap on the open well
  could not do it (its toolbar alone is most of the room), so the stuck
  panel folds its output (§6.2). The fold is script, not CSS: in a browser
  without scroll anchoring, a task that ends while folded and stuck can
  shift the page once by the folded height.
- **Brand.** The palette was not checked against Keysight's brand
  guidelines (see the language's calls). If it must be, do it before
  package A fixes the tokens.
- **Core's step granularity.** A deploy that reports one step per node is
  useful; one that reports two steps in ten minutes is not. Agree the
  grain with core before package E is planned.
