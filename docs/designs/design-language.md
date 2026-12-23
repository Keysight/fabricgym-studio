---
date: 2026-11-10
---

# Studio Design Language

*The rules every Studio page is drawn by: the colour, type and spacing tokens,
how a page is laid out, which component is used for what, how waiting is
shown, and how the interface is worded. It is a reference, kept current as
Studio changes. The work that brought Studio's pages up to it is specified
in [Studio UI Refinement](./ui-refinement.md). Status: designed 2026-11-10,
built 2026-11-11.*

[[toc]]

## 1. What This Is For {#purpose}

Studio grew page by page. Each page is sound, but they do not add up to one
product: the same pill shape is a page link, a tab, a button, a pager and a
tag; spacing is chosen per rule; icons are emoji; a wait shows as the word
"loading…"; two forms on adjacent lines do not line up. None of that is a
bug, and all of it is what separates a working tool from a finished one.

This document is the standard to draw against. A builder adding a page, a
plugin author adding a panel and a reviewer reading a diff should all be able
to answer "what should this look like?" from here without asking. It names
tokens and components, and it gives the rule and the reason. It does not
give CSS; the stylesheet implements it.

The bar is the best operational products: Linear, Stripe's dashboard, GitHub,
Grafana, Datadog. What those share is restraint. They are dense without being
crowded, nearly monochrome with colour reserved for meaning, aligned to a
grid in every direction, and they never leave the user wondering whether
something is happening.

## 2. Principles {#principles}

1. **The data is the interface.** Studio is an instrument. Chrome (borders,
   fills, headings) is kept quiet so runs, files and charts stand out.
   When in doubt, remove a border before adding one.
2. **One look, one meaning.** A shape tells the user what a thing is before
   they read it. A button looks like a button and nothing else does. A
   status badge is never clickable; a link is never a pill.
3. **Colour is information.** The page is neutral. Colour appears for
   status (success, warning, danger), for the one primary action in a
   region, and for a command's effect on the lab. Colour is never the only
   cue: an icon or words always say the same thing.
4. **Everything sits on the grid.** Spacing comes from one scale and
   controls from two heights. Things on adjacent lines share left edges,
   right edges and baselines. Alignment is designed into the layout, never
   patched per element.
5. **Every wait is shown, honestly.** Anything slower than 300 ms gives
   feedback where the user is looking. A bar shows a fraction only when the
   fraction is real; otherwise it shows activity and elapsed time.
6. **Nothing jumps.** Content that arrives later reserves its space first.
   A live page updates values in place; it never rebuilds what the user is
   reading, selecting or scrolling.
7. **Calm by default, loud by exception.** Routine success is quiet.
   Warnings are visible. Only danger and irreversible actions are loud.
8. **Keyboard and screen reader are first-class.** Every action is
   reachable and visibly focused from the keyboard, and every state change
   is announced.

Two constraints stand behind all of it, both already recorded in
Lab Browser and
Results Dashboard: Studio works with no internet
access, so every font, icon and script is vendored and pinned; and Studio
has no JavaScript build step for its own pages.

## 3. Foundations {#foundations}

Every value below is a CSS custom property. Nothing outside the token
definitions writes a literal colour, size, radius, shadow or duration.

### 3.1 Colour {#colour}

Colours are named by role, not by hue. Each has a light and a dark value;
the theme is chosen by the cookie the server reads, as today.

**Surfaces and lines**

| Token | Light | Dark | Used for |
|---|---|---|---|
| `--surface-page` | `#f5f6f8` | `#16181d` | The page behind everything |
| `--surface-raised` | `#ffffff` | `#1f2229` | Cards, tables, panels, the top bar |
| `--surface-sunken` | `#eceef2` | `#111318` | Wells: code, command output, table headers |
| `--surface-overlay` | `#ffffff` | `#262a33` | Dialogs, menus, toasts, tooltips |
| `--surface-hover` | `#eef0f4` | `#282c35` | A row or quiet control under the pointer |
| `--border` | `#d9dce3` | `#333844` | Card and table edges, dividers |
| `--border-subtle` | `#e8eaef` | `#262a33` | Row separators inside a card |
| `--border-strong` | `#868d9b` | `#6b7385` | Input edges (3:1 against its surface) |

In both themes a raised surface is lighter than the page. The dark raised
value is fixed: it is the surface core draws dark charts on
(`FABRICGYM_DARK_TEMPLATE`), so a chart and its card are one colour.

**Text**

| Token | Light | Dark | Used for |
|---|---|---|---|
| `--text` | `#1a1d23` | `#e8eaed` | Body, headings, values |
| `--text-muted` | `#5c6370` | `#a0a7b4` | Labels, captions, secondary lines |
| `--text-subtle` | `#737a89` | `#808898` | Placeholders, disabled text only |
| `--link` | `#1f5fc4` | `#7ab0f5` | Links |

**Accent.** One blue, for the primary action, the selected state, focus and
progress: `--accent` `#2468d0` light, `#2f6fd6` dark, with `--on-accent`
`#ffffff`. Focus rings take `--focus-ring`: the accent in light, and
`#7ab0f5` in dark, where the accent falls under 3:1 on `--surface-overlay`.
Brand red appears only in the Keysight wordmark; it is too close
to danger to carry anything else.

**Status.** Four tones plus neutral. Each has a foreground for text and
icons and a tint for fills.

| Tone | Light fg / tint | Dark fg / tint | Means |
|---|---|---|---|
| `success` | `#1a7f37` / `#e6f6ea` | `#5fd08a` / `#14301f` | Finished well, up to date, live |
| `warning` | `#8a5a00` / `#fff4d1` | `#e0a63a` / `#3a2e0e` | Needs attention: out of date, incomplete |
| `danger` | `#b3261e` / `#fdecec` | `#f0857d` / `#3a1c1a` | Failed, refused, destructive |
| `info` | `#1f5fc4` / `#e7f0fd` | `#7ab0f5` / `#172a45` | In progress, informational |
| `neutral` | `--text-muted` / `--surface-sunken` | same roles | No judgement: finished, pending, unknown |

**Effect.** What a lab command does to the lab, unchanged from
Lab Browser: `local`, `reads-lab`,
`changes-lab`, `tears-down`, each with a solid colour and the ink that sits
on it. The existing `--effect-*` values stay.

**Syntax.** The `--tok-*` palette for highlighted text and trees stays as
it is.

**Contrast.** Text meets WCAG AA (4.5:1) on every surface it is used on,
and control edges, icons and focus rings meet 3:1. The values above were
checked pair by pair: the lowest text pair is success on its own tint in
light (4.53:1). A test holds the palette to this (see
[the spec](./ui-refinement.md#verify)).

### 3.2 Typography {#type}

One family for the interface, Inter, vendored as a variable font, with the
system stack behind it. One for code and identifiers:
`ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`.

| Style | Size / line | Weight | Used for |
|---|---|---|---|
| Title | 20 / 28 | 600 | The page's one `h1` |
| Heading | 16 / 24 | 600 | Section headings |
| Subheading | 14 / 20 | 600 | Card and panel titles |
| Body | 14 / 20 | 400 | Prose, descriptions |
| Small | 13 / 18 | 400 | Table cells, controls |
| Caption | 12 / 16 | 500 | Field labels, table headers, tags, meta lines |
| Code | 13 / 20 | 400 | Inline code, file text |
| Output | 12 / 18 | 400 | Command output wells |

Rules:

- Three weights only: 400, 500, 600. Emphasis is weight or colour, never
  both, and never size inside a line.
- Numbers that are compared down a column use tabular figures and are
  right-aligned. Durations, counts and timestamps always use tabular
  figures so they do not shift as they tick.
- Identifiers the user may copy (run ids, paths, commands, file names) are
  monospace. Names the user gave things are not.
- Text never truncates silently. A truncated value has an ellipsis and its
  full text on hover and focus, and anything the user must be able to read
  in full wraps.

### 3.3 Space and Size {#space}

One scale, in pixels: **4, 8, 12, 16, 24, 32, 48** (`--space-1` to
`--space-7`). Every margin, padding and gap is a step of it.

| Distance | Step |
|---|---|
| Icon to its label; between tags | 4 or 8 |
| Between controls in a row | 8 |
| Inside a control (left and right) | 12 |
| Inside a card; between a heading and its content | 16 |
| Between cards or blocks in a section | 16 |
| Page gutter; page header to first section | 24 |
| Between sections | 32 |

Controls come in two heights. **32 px** is the default for buttons, inputs,
selects and segmented controls. **28 px** is for dense places: inside table
rows, toolbars and pipeline stages. Controls in one row are one height,
so their text shares a baseline. Icons are 16 px (14 px in a 28 px
control). A clickable target is never smaller than 28 by 28.

Table rows are 36 px with 12 px cell padding; dense tables (SQL results,
key and value lists) are 28 px.

### 3.4 Shape and Elevation {#shape}

| Radius | Value | Used for |
|---|---|---|
| `--radius-sm` | 4 px | Tags, checkboxes, inline code |
| `--radius-md` | 6 px | Buttons, inputs, wells, file nodes |
| `--radius-lg` | 8 px | Cards, panels, banners |
| `--radius-xl` | 12 px | Dialogs |
| `--radius-full` | 999 px | Status badges, chips, progress bars |

Depth is three steps. Most of the page is flat.

| Level | Look | Used for |
|---|---|---|
| Flat | 1 px `--border`, no shadow | Cards, tables, panels |
| Floating | `--surface-overlay`, soft shadow | Menus, tooltips, toasts, the sticky task panel |
| Modal | `--surface-overlay`, deep shadow, dimmed backdrop | Dialogs |

Cards do not nest. A block inside a card is separated by a
`--border-subtle` line or sits in a well, never in a second card.

**Focus.** Every interactive element shows a 2 px `--focus-ring` ring, offset
2 px, when focused from the keyboard. Nothing removes it.

### 3.5 Motion {#motion}

Motion explains a change; it is never decoration.

| Token | Value | Used for |
|---|---|---|
| `--dur-fast` | 120 ms | Hover, press, focus |
| `--dur-base` | 200 ms | Things appearing: menus, toasts, a bar's fill advancing |
| `--dur-slow` | 320 ms | Dialogs, panels expanding |

One easing, `cubic-bezier(0.2, 0, 0, 1)`. Things fade and move at most 8 px.
With `prefers-reduced-motion`, movement is removed: transitions become
instant, and an indeterminate bar becomes a slow opacity pulse.

### 3.6 Icons {#icons}

One outline icon set (Lucide), vendored as a single SVG sprite holding only
the icons Studio uses, drawn in `currentColor` at a 1.5 px stroke. No emoji
and no Unicode pictographs anywhere in the interface: they render
differently on every platform and ignore the theme.

- An icon accompanies words; it replaces them only for a universally known
  action in a tight space (copy, close, expand), and then it has an
  accessible name and a tooltip.
- An icon means one thing everywhere. The four effect icons, the four
  status icons and the file-kind icons are fixed in the stylesheet's
  companion macro file and are not reused for anything else. The
  file-kind icons are `file-text` for a written file and `file` for a
  generated one, drawn by the file node alone; `file-pen` is the `local`
  effect's icon, never a file's.

## 4. Layout {#layout}

### 4.1 The Shell {#shell}

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ KEYSIGHT FabricGym   Test Runs  Methodologies  Labs  SQL      [☀ | ☾]    │  48 px, sticky
├──────────────────────────────────────────────────────────────────────────┤  page progress line
│   Labs / lab1                                  breadcrumb (Caption)      │
│   lab1  ● 1 out of date                        [Secondary] [Primary]     │  title row
│   ~/labs/lab1                                  meta line (muted)         │
│   Overview   Files   Reports                   tabs, when the page has   │
│  ──────────────────────────────────────────    them                      │
│                                                                          │
│   Section Heading (3)                          [section action]          │
│   ┌────────────────────────────────────────────────────────────────┐     │
│   │ card                                                           │     │
│   └────────────────────────────────────────────────────────────────┘     │
└──────────────────────────────────────────────────────────────────────────┘
```

- The **top bar** is 48 px, on `--surface-raised`, and stays at the top when
  the page scrolls. Page links are plain text; the current page is in
  `--text` with a 2 px accent line on the bar's lower edge.
- **Content** is centred, at most 1440 px wide, with 24 px gutters (16 px
  under 768 px wide). Pages whose content wants the width (SQL, time
  series, comparisons) use the full window.
- Every page starts with the same **page header**: breadcrumb when the page
  has a parent; a title row with the `h1`, its status badge, and the page's
  actions right-aligned on the same baseline; one muted meta line; tabs.
- A **section** is a Heading with an optional count, an optional
  right-aligned action, and its content 12 px below. Sections are 32 px
  apart.
- Under 768 px the top bar's links scroll sideways, the page actions wrap
  under the title, and every table scrolls inside its own container. The
  page itself never scrolls sideways.
- **A sequence goes down the page, not across it.** Steps, stages and
  flows are drawn as rows joined by a rail on the left, each with its
  content in the middle and its action on the right. A row's content
  wraps. Only data tables, code and charts may scroll sideways, each in
  its own container; a layout never does.

### 4.2 Alignment {#alignment}

These are the rules that make a page look designed.

1. **Shared edges.** Everything in the content column starts at the same
   left edge. Page and section actions end at the same right edge.
2. **Rows that belong together share columns.** Two or more forms, or key
   and value lines, on adjacent lines are laid out as one grid, so labels,
   fields and buttons each form a column. A row is never its own
   free-flowing line.
3. **Buttons in a column are one width**, set by the widest, and one
   height.
4. **Actions go right, in a fixed order.** In a row, a dialog or a page
   header, actions are right-aligned; the primary action is rightmost and
   the way out (Cancel, Close) is immediately left of it.
5. **Text aligns left, numbers right, actions right.** A table column
   follows its content, and the header follows the column.
6. **Baselines match.** A label beside a control, a badge beside a title
   and an icon beside text are centred on the text's line, not on the box.

### 4.3 Forms {#forms}

The form grid has three columns: label, field, action.

```text
Create
┌──────────────────────────────────────────────────────────────────────────┐
│ Pipeline       [ Spec  leaf-spine  ▾ ] [ Site  lab1  ▾ ]   [ ✎ Build   ] │
│ Site           [ name                                  ]   [ ✎ Create  ] │
│ Fabric Spec    [ name                                  ]   [ ✎ Create  ] │
│                A name of letters, digits and dashes.                     │
└──────────────────────────────────────────────────────────────────────────┘
```

- Labels are Caption style, in the first column, on the field's baseline.
  A form with one or two fields in a dialog puts labels above the fields
  instead.
- The field column is one width for all rows. A row with several fields
  divides that width; it does not widen it.
- Help text sits under its field in `--text-muted`. An error replaces the
  help text in the danger tone, with an icon, and the field takes a danger
  edge. Errors appear beside the field that caused them, never only at the
  top of the form.
- A required field is not marked; an optional one says "(optional)".
- Enter submits the row or form it is typed in.

## 5. Components {#components}

Each component has one job. The right column is what today's pages use the
pill "chip" or an ad hoc style for.

| Component | Use it for | Never for |
|---|---|---|
| **Button** | Doing something | Going somewhere (that is a link) |
| **Command button** | Running a lab command, with its effect | Anything else |
| **Link** | Going somewhere | Changing something |
| **Top bar link, Tabs** | Switching page, or view within a page | Filters, actions |
| **Segmented control** | Choosing one of two to four views of the same thing (Tree or Text, Light or Dark) | Navigation between pages |
| **Status badge** | The state of a thing | Anything clickable |
| **Tag** | A fixed property of a thing (shipped, read-only, destroyed) | State that changes while watching |
| **Chip** | A reference to an object (a run, an experiment), clickable to open it | Buttons, tabs, status |
| **Banner** | A message about the page or section that stays until resolved | Transient confirmations |
| **Toast** | Confirming an action whose result is not otherwise visible | Errors, anything the user must read |
| **Empty state** | A list or region with nothing in it yet | Loading (that is a skeleton) |
| **Card** | Grouping one object's content | Nesting, decoration |
| **Well** | Code, output, raw text | Prose |
| **Dialog** | A decision that must be made before continuing | Showing information that could sit on the page |
| **Skeleton** | Reserving the shape of content that is loading | Tasks with progress (that is a task panel) |
| **Task panel** | A task of two seconds or more | Short requests |

### 5.1 Buttons {#buttons}

| Variant | Look | Use |
|---|---|---|
| Primary | Accent fill, `--on-accent` text | The one main action of a page, dialog or card. At most one per region |
| Secondary | `--surface-raised`, `--border-strong` edge | Every other action. The default |
| Quiet | No edge or fill until hovered | Low-emphasis and icon-only actions in toolbars and rows |
| Danger | Danger fill | The confirm of a destructive decision that is not a lab command |

States, the same for every variant: hover (one step darker or the hover
surface), pressed, focused (the ring), disabled (55% opacity, no pointer
change, and a tooltip saying why when the reason is not obvious), and
**busy**: the button's icon becomes a spinner, the label stays, the width
does not change, and it ignores clicks until the request ends. A button
without an icon keeps its label too, with the spinner before it, so it
grows by one icon while it is busy.

A label is a verb and its object in Title Case: "Add Lab", "Create Site",
"Compare 3 Runs". Never "OK", "Submit" or a bare "New".

### 5.2 Command Buttons {#command-buttons}

A lab command's button carries its effect by three cues: colour, icon and
phrase. That rule is from Lab Browser and
stands. What this language adds is two strengths, so a lab page with a
dozen commands is not a wall of saturated colour:

| Strength | Look | Where |
|---|---|---|
| **Quiet** | Effect-coloured edge and icon, a 14% effect tint, label in `--text` | On the page: pipeline stages, the Create card, file rows |
| **Solid** | Effect fill with its ink, icon, label and phrase | Where the command is actually launched: the confirm button of its dialog, the dialog's band, and "run anyway" |

The label stays in `--text` on a quiet button because the effect colours
are not all readable as text on their own tint. The phrase ("changes the
lab") is always in the button's accessible name and tooltip; it is written
out on solid buttons and wherever a quiet button stands alone, and a
section that groups quiet buttons shows one legend line of icon and phrase
for the effects present. A disabled or busy button's tooltip is the
command and its phrase, then its reason, so the phrase is never read as
the reason's: `<Label>: <phrase>. <reason>.`, for example "Deploy:
changes the lab. Off while Build runs in this lab."

| Effect | Icon | Phrase |
|---|---|---|
| `local` | file with pen | writes a local file |
| `reads-lab` | eye | reads the lab |
| `changes-lab` | warning triangle | changes the lab |
| `tears-down` | trash | tears down the lab |

A command button that needs attention (Build on an out-of-date pipeline)
gets a warning dot on its corner and the warning tone on its edge. It does
not get a thicker outline. A changes-lab button's edge is already the
effect's orange, so on it the dot is the cue.

### 5.3 Navigation {#navigation}

- **Top bar links** and **tabs** share one idiom: text, with the current
  one in `--text` and underlined by a 2 px accent line. Tabs sit on a full
  width `--border` hairline. Hover darkens the text; the pointer and the
  underline on hover say "clickable".
- **Breadcrumb**: Caption style, parents as links separated by "/", the
  current page as plain text.
- **Pager**: quiet icon buttons for previous and next around "Page 2 of 9",
  right-aligned under its table.

### 5.4 Status, Tags and Chips {#status}

A **status badge** is a coloured dot (or a spinner when in progress) and a
label on a tint, fully rounded, Caption style. The label is words in
sentence case, not the raw value from the data.

| Thing | State | Badge |
|---|---|---|
| Run | live | success, pulsing dot, "Live" |
| Run | finished | neutral, "Finished" |
| Run | incomplete | warning, "Incomplete" |
| Pipeline | current | none (quiet is the default) |
| Pipeline | stale | warning, "Out of date" |
| Pipeline | spec file missing | warning, "Spec missing" |
| Pipeline | the lab's check failed | neutral, "Not checked" |
| Lab | check failed | danger, "Check failed", with the reason beside it |
| Lab | no pipelines | no badge: muted words, "No pipelines" |
| Command, render | waiting | neutral, "Queued" |
| Command, render | running | info, spinner, "Running" |
| Command, render | ended well | success, "Finished" |
| Command, render | failed | danger, "Failed" with the exit status |
| Report verdict | pass / fail | success / danger |

A state with a reason shows the reason in reach of the keyboard: beside
the badge, or in a tooltip that also opens on focus. A value this table
does not list is drawn neutral with its text unchanged, so a new state
from core or a plugin is never hidden.

A **tag** is a small neutral outline label: no dot, no tint.
A **chip** is the pill, kept for one job: naming an object the user can
open.

### 5.5 Messages {#messages}

- **Banner**: full width of its container, an icon in the tone's colour, a
  one-line title in 600, an optional body, and its actions right-aligned.
  Tones: info, warning, danger, success. A banner states what happened,
  why, and what to do, in that order.
- **Toast**: bottom right, one line with an icon, gone after 5 seconds or
  when dismissed, stacked at most three deep. A failure is never only a
  toast.
- **Empty state**: centred in the region it stands in for: an icon, one
  sentence saying what will appear here, and the action that makes the
  first one, if the user can take it here.
- **Inline status** (beside a Save button, under a field): an icon and a
  few words in the tone's colour.

### 5.6 Data {#data}

- **Table**: sits in a card. The header is Caption style in `--text-muted`
  on `--surface-sunken` and stays in view while its table scrolls. Rows are
  separated by `--border-subtle`; the hovered row takes `--surface-hover`.
  When a row has one obvious destination the whole row is the link. Sortable
  headers show a sort icon on hover and when active. Row actions are quiet
  buttons in a right-aligned last column. An empty table shows an empty
  state inside the card, not a bare sentence.
- **Key and value list**: two columns, keys in `--text-muted`, on the form
  grid.
- **File node**: a file-kind icon and the file's name in monospace, in
  `--text` and underlined on hover only, on a `--radius-md` outline. The
  icon carries the origin: `file-text` is a written file and `file` a
  generated one. Generated files keep the dashed edge, a missing file is
  muted text with no edge and no icon (except on the setup guide's map,
  §10), and an unsaved draft shows a warning dot. In a dense table row the node drops its outline and box,
  and the icon alone carries the origin.
- **Well**: `--surface-sunken`, monospace, with a quiet toolbar on its top
  edge when it has actions (Copy, Wrap, Follow). Copy answers with a
  toast-free inline "Copied" for two seconds.

### 5.7 Dialogs {#dialogs}

A header with an icon and title, a body that scrolls when long, and a
footer of right-aligned actions that stays in view. Widths: 480, 640 and
880 px. Escape and the backdrop cancel, focus starts on the first field or
on Cancel when the action is destructive, and focus returns to the control
that opened the dialog. A command's dialog keeps its effect band as the
header.

## 6. Waiting and Progress {#progress}

The user should always be able to tell, without thinking, that something is
happening, what it is, how far along it is, and how it ended.

| The wait | What shows |
|---|---|
| Under 300 ms | Nothing. Feedback that flashes is worse than none |
| Any request the user started | The control they pressed goes busy (§5.1) |
| A request that changes the page, over 300 ms | The **page progress line**: a 2 px accent line under the top bar |
| A region loading its first content | A **skeleton**: grey blocks in the shape of what is coming, shimmering, shown after 300 ms |
| A task of 2 seconds or more | A **task panel** |
| A background refresh the user did not ask for | Nothing. Polling is silent, and updates values in place |

### 6.1 The Task Panel {#task-panel}

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ ⚠ Deploy leaf-spine @ lab1                 ◌ Running   0:42  [Hide Output]│
│ ▓▓▓▓▓▓▓▓▓▓▓░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░ │
│ Step 3 of 7 · Configuring leaf2                                          │
│ ┌──────────────────────────────────────────────────────── Copy  Wrap ─┐  │
│ │ output …                                                            │  │
│ └─────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────┘
```

Its parts, in order:

1. **What**: the task's icon and name, with what it acts on.
2. **State**: a status badge (§5.4), and **elapsed time** in tabular
   figures, ticking every second.
3. **Bar**: 4 px, fully rounded, accent on a `--border-subtle` track.
4. **Step line**: what is happening now, in words.
5. **Detail**, collapsible: the output well, for tasks that have output.

Rules:

- **Determinate only when true.** The bar shows a fraction when the task
  reports real steps ("3 of 8"). Otherwise it is indeterminate: a segment
  travelling along the track. No invented percentages, and no bar that
  creeps toward 90% and waits.
- **A bar never goes backward**, and never sits full while work continues.
- **The step line always says something.** With real steps, the count and
  the step's name. Without them, the last line the task printed. In a
  queue, the position: "Queued · 2 renders ahead".
- **No time remaining unless it is measured.** Elapsed time is always
  shown; an estimate appears only when the task supplies one.
- **The end is a state, not a disappearance.** On success the bar fills,
  turns to the success tone, and the panel settles into one summary row:
  name, "Finished", duration, when. On failure it turns to the danger tone
  and stays open, with the reason and the output's end in view.
- **Progress survives the page.** The panel is drawn from the server's
  record of the task, so reloading, or opening the page in another tab,
  shows the same task at the same point. While a task runs, the browser
  tab's title leads with it ("Deploy running · lab1").
- **The panel is not rebuilt while it runs.** Updates change the bar's
  width, the step line and the appended output; the animation does not
  restart and a text selection in the output is kept.
- **What the task blocks is visibly blocked.** Controls the running task
  disables look disabled and say why on hover and focus.
- A screen reader gets a progress bar with its value (or none, when
  indeterminate), and hears the task start and end, not every step.

## 7. Words {#words}

- **Title Case** for page titles, top bar links, tabs, section headings and
  button labels. **Sentence case** for everything else: descriptions,
  field labels' help, status, messages, table headers.
- Say what happened, then why, then what to do. "Could not save: the file
  changed on disk. Reload it, or overwrite it."
- Use the product's own nouns, the same one each time: lab, pipeline,
  spec, site, bound file, deployed file, run, experiment, methodology,
  report.
- Three dots mean "still going" and nothing else. Prefer a spinner or bar
  to the dots.
- Counts agree in number ("1 run", "3 runs"). Durations read as people say
  them: "42 s", "3 min 05 s", "1 h 12 min". Times say their zone.
- No exclamation marks, no "please", no "successfully".

## 8. Accessibility {#accessibility}

- Contrast as in §3.1, in both themes.
- Everything works from the keyboard, in reading order, with a visible
  focus ring. Dialogs hold focus and give it back.
- Colour is never the only cue (§2). Status has a label; effect has an
  icon and a phrase.
- Information needed to act is never only in a hover tooltip. Tooltips are
  placed by script; without it, a tip's text is still the control's
  description (`aria-describedby`).
- Regions that update announce it politely; failures announce it
  assertively. A loading region is marked busy.
- Motion respects `prefers-reduced-motion` (§3.5).
- The page is usable at 200% zoom and at 768 px wide.

## 9. Review Checklist {#checklist}

A change to a page is checked against these:

1. Are all colours, sizes, radii and durations tokens?
2. Is every action a button, every destination a link, and every state a
   badge, each drawn through its shared component?
3. Is there at most one primary button per region?
4. Do adjacent rows share label, field and action columns, with equal
   button widths?
5. Does anything slower than 300 ms show feedback, and does anything of 2
   seconds or more show a task panel?
6. Does content that arrives late reserve its space?
7. Does it read correctly in light and dark, and with the keyboard alone?
8. Is every empty, loading, failed and read-only state designed, not just
   the full one?
9. Are the words in the product's vocabulary and the right case?

## 10. Calls I Made {#calls}

The user asked for a design language that brings Studio to the level of the
best enterprise products, named progress bars for slow tasks and aligned
buttons on adjacent lines, and left the rest to my judgement. Everything
here is my call.

| Call | Rationale | To reverse |
|---|---|---|
| Pills stop being navigation, tabs and buttons; they remain only as chips that name an object | Results Dashboard drew "every page or tab switch … as a pill so it reads as clickable". The aim holds, but one shape for five jobs means the shape says nothing. Underlined tabs, bordered buttons and hover states each read as clickable and also say what kind of thing they are | Restyle tabs and top bar links as pills in the stylesheet; the components stay separate |
| The light theme's page becomes grey with white cards (today: white page, grey cards) | Matches the dark theme, where raised surfaces are lighter than the page, and puts light charts on a white card | Swap the two light surface values |
| Quiet and solid strengths for command buttons, with the phrase written out only on solid and stand-alone buttons | Requirement 16 of Lab Browser (colour-coded buttons) and its three-cue rule are kept; a page of a dozen saturated two-line buttons is the loudest thing in Studio and competes with the status marks that matter | Use the solid strength everywhere |
| Accent stays blue and a little darker than today's | Today's `#3987e5` under white text is below AA. Blue keeps red for danger | Change `--accent` |
| The palette was not checked against Keysight's brand guidelines | No brand source was consulted; only the wordmark is brand-defined here | Remap the accent and neutral tokens to brand values and rerun the contrast test |
| Inter is vendored | The stylesheet already names Inter, but nothing ships it, so each machine draws a different font | Drop the font files; the system stack takes over |
| Lucide as the icon set, as a vendored sprite | Open licence (ISC), complete, consistent stroke, usable without a build step | Any outline set with the same icon names in the macro |
| On the Lab Setup Guide's map (Lab Browser), a missing file or setting is drawn with a dashed edge in the warning tone and a "Missing" badge, a broken one with a danger edge and a "Broken" badge; a generated file keeps its neutral dashed edge | The map's job is to show what is still to make, with its Create beside it (the spec asks for missing files dashed); the warning tone and the badge's words keep it apart from a generated file's neutral dash. Elsewhere a missing file stays muted words, where it is a fact, not a step | Draw the map's missing files as muted words too, and let the badge alone carry the state |
| Title Case for titles, headings and buttons | It is what most of Studio and the documentation site already do | Sentence case throughout, the more common enterprise convention |
| 300 ms and 2 s as the feedback thresholds | The usual figures: under about 300 ms a response feels immediate, and past a couple of seconds people want to know how far along it is | Change the two numbers in §6 |
