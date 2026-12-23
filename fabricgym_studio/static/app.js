// Theme switch: the cookie lets the server paint pages and charts in the chosen
// theme (fabricgym_studio/theme.py). CSS flips at once; charts are drawn
// server-side, so a page showing any reloads to redraw them; the file page's editor is
// told (LabEditor.setTheme) to repaint.
const THEME_COOKIE = "fabricgym-theme";

document.addEventListener("click", (e) => {
  const choice = e.target.closest("[data-theme-choice]");
  if (!choice) return;
  const root = document.documentElement;
  const next = choice.dataset.themeChoice;
  if (root.dataset.theme === next) return;
  document.cookie = `${THEME_COOKIE}=${next}; path=/; max-age=31536000; SameSite=Lax`;
  root.dataset.theme = next;
  document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
    const on = btn.dataset.themeChoice === next;
    btn.classList.toggle("is-active", on);
    btn.setAttribute("aria-pressed", String(on));
  });
  // The lab file page's editor repaints from the new theme's tokens.
  if (window.LabEditor && window.LabEditor.setTheme) window.LabEditor.setTheme(next);
  if (document.querySelector(".js-plotly-plot")) location.reload();
});

// Reports area "Show findings" switch: a cookie like the theme's
// (fabricgym_studio/findings.py). Findings are part of each rendered page, so
// the area is fetched again, rendering (or serving the cached render) the
// reports with or without them.
const FINDINGS_COOKIE = "fabricgym-findings";

document.addEventListener("change", (e) => {
  const box = e.target.closest("[data-findings-toggle]");
  if (!box) return;
  const value = box.checked ? "show" : "hide";
  document.cookie = `${FINDINGS_COOKIE}=${value}; path=/; max-age=31536000; SameSite=Lax`;
  htmx.ajax("GET", box.dataset.url, { target: box.dataset.target, swap: "innerHTML" });
});

// The switch is redrawn with its area twice after a change: by the fetch above, and by the
// render's task panel swapping in the reports when it ends (task.js, which puts back focus
// only inside the panel). A switch that held focus gives it to its replacement, so Space
// toggles again, unless the user has moved focus elsewhere meanwhile. Only a focus that lands
// on something clears the flag: a click on a spot that takes no focus, or Safari's click on
// Retry (which focuses nothing), leaves it set, so the next reports swap focuses the switch
// again. That is harmless: the page does not scroll (preventScroll), and focus moves only when
// the swap has dropped it to the page.
let findingsFocused = false;
document.addEventListener("focusin", (e) => {
  findingsFocused = !!e.target.closest("[data-findings-toggle]");
});
htmx.onLoad((elt) => {
  const active = document.activeElement;
  if (!findingsFocused || (active && active !== document.body)) return;
  const next = elt.closest("[data-findings-toggle]") || elt.querySelector("[data-findings-toggle]");
  if (next) next.focus({ preventScroll: true });
});

// Compare (ui-refinement.md#results): the button is enabled, and counts the picks ("Compare
// 3 Runs"), once two or more runs are checked; until then its hint says why, and is gone
// once it no longer applies. The count is the whole selection, runs picked on another page or
// under other filters included. It lives in a Set because polling replaces the table.
const selectedRuns = new Set();

function syncCompareButton() {
  const btn = document.getElementById("compare-btn");
  if (!btn) return;
  const n = selectedRuns.size;
  const ready = n >= 2;
  btn.disabled = !ready;
  btn.querySelector(".btn-label").textContent = ready ? `Compare ${n} Runs` : "Compare Runs";
  const hint = document.getElementById("compare-hint");
  if (hint) hint.hidden = ready;
  if (ready) btn.removeAttribute("aria-describedby");
  else btn.setAttribute("aria-describedby", "compare-hint");
}

document.addEventListener("change", (e) => {
  if (!e.target.matches("input.run-pick")) return;
  if (e.target.checked) selectedRuns.add(e.target.value);
  else selectedRuns.delete(e.target.value);
  syncCompareButton();
});

// A swap of #runs redraws every row. What the user was doing stays put: the focused control
// and, when the poll redrew the same page, the table's own scroll; a page or filter change
// starts the table at its top. The control is keyed by what holds it, never by an index across
// the list, whose rows hold different numbers of controls: in a row, by its run and its place
// in that row (a new run can shift the rows); in the pager, by its label. A pager button that
// is gone or disabled (the last page's Next) falls to the other one, then to the first pick,
// as does a control whose row has gone.
let runsKept = null;

function runsControls(scope) {
  return Array.from(scope.querySelectorAll("a[href], button, input, [tabindex]"));
}

function runsFocusTarget(target, focus) {
  if (focus.kind === "pager") {
    const pager = target.querySelector("nav.pager");
    const buttons = pager ? Array.from(pager.querySelectorAll("button")) : [];
    const order = [focus.label, focus.label === "Next page" ? "Previous page" : "Next page"];
    const found = order
      .map((label) => buttons.find((b) => b.getAttribute("aria-label") === label))
      .find((b) => b && !b.disabled);
    if (found) return found;
  } else {
    const row = runsRow(target, focus.run);
    const control = row && runsControls(row)[focus.index];
    if (control) return control;
  }
  return target.querySelector("input.run-pick");
}

function runsRow(root, run) {
  return Array.from(root.querySelectorAll("input.run-pick"))
    .find((box) => box.value === run)?.closest("tr") || null;
}

document.addEventListener("htmx:beforeSwap", (e) => {
  const target = e.detail && e.detail.target;
  if (!target || target.id !== "runs") return;
  const wrap = target.querySelector(".table-wrap");
  const elt = e.detail.requestConfig && e.detail.requestConfig.elt;
  const focused = document.activeElement;
  let focus = null;
  if (focused && focused !== target && target.contains(focused)) {
    const holder = focused.closest("tr, nav.pager");
    const pick = holder && holder.querySelector("input.run-pick");
    if (holder && holder.matches("nav.pager")) {
      focus = { kind: "pager", label: focused.getAttribute("aria-label") };
    } else if (pick) {
      focus = { kind: "row", run: pick.value, index: runsControls(holder).indexOf(focused) };
    }
  }
  const polled = !!elt && elt.parentElement === target; // the partial's own poller
  runsKept = { focus, scroll: polled && wrap ? [wrap.scrollTop, wrap.scrollLeft] : null };
});

document.addEventListener("htmx:afterSwap", (e) => {
  const target = e.detail && e.detail.target;
  if (!target || target.id !== "runs") return;
  target.querySelectorAll("input.run-pick").forEach((box) => {
    box.checked = selectedRuns.has(box.value);
  });
  syncCompareButton();
  const kept = runsKept;
  runsKept = null;
  if (!kept) return;
  const wrap = target.querySelector(".table-wrap");
  if (kept.scroll && wrap) [wrap.scrollTop, wrap.scrollLeft] = kept.scroll;
  if (kept.focus) {
    const control = runsFocusTarget(target, kept.focus);
    if (control) control.focus({ preventScroll: true });
  }
});

// A plain GET form submits only the checkboxes in the DOM; selections made on
// other pages or under other filters ride along as hidden inputs.
// Compare sits in the toolbar and submits this form through its form attribute.
document.addEventListener("submit", (e) => {
  const form = e.target;
  if (!form.matches || !form.matches("form#compare-form")) return;
  form.querySelectorAll("input.run-hidden").forEach((el) => el.remove());
  const shown = new Set(
    Array.from(form.querySelectorAll("input.run-pick:checked")).map((b) => b.value),
  );
  selectedRuns.forEach((id) => {
    if (shown.has(id)) return;
    const hidden = document.createElement("input");
    hidden.type = "hidden";
    hidden.name = "run";
    hidden.className = "run-hidden";
    hidden.value = id;
    form.appendChild(hidden);
  });
});

// SQL tab: CodeMirror on the editor, Ctrl/Cmd-Enter runs, sidebar search, metric click, CSV link.
document.addEventListener("DOMContentLoaded", () => {
  const area = document.getElementById("sql-editor");
  if (!area || !window.CodeMirror) return;
  const form = document.getElementById("sql-form");
  const cm = CodeMirror.fromTextArea(area, { mode: "text/x-sql", lineNumbers: true });
  // A query is its SQL, its scope and its runs (RD6). One sent while a different query runs
  // takes over (ui-refinement.md#other-waits): the one in flight is aborted, whether the form
  // or the pager sent it, so its answer never lands. The same query again (a second Run or
  // Ctrl-Enter) is a repeat, which the busy form swallows (swallowBusy). ``query`` is the
  // wait below: the query in flight, as it was sent, and its request.
  const editorQuery = () => {
    return { sql: cm.getValue(), scope: form.scope.value, runs: form.runs.value };
  };
  const sameQuery = (a, b) => {
    return a.sql === b.sql && a.scope === b.scope && a.runs === b.runs;
  };
  const takeOver = () => {
    if (query && !sameQuery(query, editorQuery())) query.xhr.abort();
  };
  const submit = () => { cm.save(); takeOver(); htmx.trigger(form, "submit"); };
  // Run, by click or by Enter or Space, with the query changed while one runs: in the capture
  // phase on the window, ahead of swallowBusy's on the document, so the aborted request has
  // let go of Run (its busy mark, the form's htmx-request) when the swallow looks. An abort
  // ends the request at once: its loadend, which clears them, fires inside abort().
  window.addEventListener("click", (e) => {
    if (e.target.closest("#sql-form [type=submit]")) takeOver();
  }, true);
  // Space clicks on keyup, so a Space cancelled before its keyup (focus moved away, Escape)
  // aborts the old query without sending a new one: accepted as harmless, since the result
  // it was replacing comes back (endQuery) and Run runs the query again.
  window.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && e.target.closest("#sql-form [type=submit]")) takeOver();
  }, true);
  // Tab and Shift-Tab are left to the browser (false: CodeMirror does not handle them), so
  // focus can leave the editor; indenting stays on Ctrl/Cmd-] and Ctrl/Cmd-[.
  cm.setOption("extraKeys", {
    "Ctrl-Enter": submit, "Cmd-Enter": submit, Tab: false, "Shift-Tab": false,
  });
  // htmx collects the form before this event, so write the editor text into the request itself.
  form.addEventListener("htmx:configRequest", (e) => {
    cm.save();
    e.detail.parameters.sql = cm.getValue();
  });
  document.getElementById("csv-link").addEventListener("click", (e) => {
    cm.save();
    const params = new URLSearchParams({
      sql: area.value,
      scope: form.scope.value,
      runs: form.runs.value,
    });
    // currentTarget: a click lands on the link button's icon or label, not the <a>.
    e.currentTarget.href = "/api/query.csv?" + params.toString();
  });
  // The picked table's columns, grain and build note, from its <template> in the sidebar.
  const showTableInfo = (table) => {
    const info = document.getElementById("table-info");
    const tpl = Array.from(document.querySelectorAll("template.table-info"))
      .find((t) => t.dataset.table === table);
    info.replaceChildren(...(tpl ? [tpl.content.cloneNode(true)] : []));
  };
  // Sidebar picks: a table name runs SELECT * over it, a metric name over its
  // rows; either is highlighted until the next pick. ORDER BY follows the
  // table's time column (data-order), newest first.
  const sqlString = (v) => "'" + v.replace(/\\/g, "\\\\").replace(/'/g, "\\'") + "'";
  document.addEventListener("click", (e) => {
    const pick = e.target.closest("a.table-pick, a.metric-pick");
    if (!pick) return;
    e.preventDefault(); // on a table name: open the node below, don't toggle it
    let table = pick.dataset.table;
    let where = "";
    let order = pick.dataset.order;
    if (pick.matches(".metric-pick")) {
      table = `otel.${table}`;
      where = ` WHERE MetricName = ${sqlString(pick.dataset.metric)}`;
      order = "TimeUnix";
    } else {
      const node = pick.closest("details.schema-table");
      if (node) node.open = true;
    }
    showTableInfo(table);
    document.querySelectorAll("a.table-pick.selected, a.metric-pick.selected")
      .forEach((a) => a.classList.remove("selected"));
    pick.classList.add("selected");
    const orderBy = order ? ` ORDER BY ${order} DESC` : "";
    cm.setValue(`SELECT * FROM ${table}${where}${orderBy} LIMIT 100`);
    submit();
  });
  document.getElementById("table-search").addEventListener("input", (e) => {
    const q = e.target.value.toLowerCase();
    document.querySelectorAll(".sidebar .schema-table[data-name]").forEach((d) => {
      d.style.display = d.dataset.name.toLowerCase().includes(q) ? "" : "none";
    });
  });

  // A query's wait (ui-refinement.md#other-waits). While a query the user started runs (Run,
  // Ctrl/Cmd-Enter, a sidebar pick, the pager), the result is a skeleton table (app.css holds
  // it back --delay-skeleton, so a fast query never flashes one), and once it has run
  // --delay-task the hidden task panel shows, its elapsed time ticked here from the request's
  // start. A query has no server record, so nothing is polled: the panel goes when the
  // request ends. Its activity names a table built on first use (the sidebar's data-pending)
  // that the query names. Both pieces are sql.html's; this only clones, fills and shows them.
  const result = document.getElementById("result");
  const taskBox = document.getElementById("sql-task");
  const skeletonTpl = document.getElementById("sql-skeleton");
  const taskStep = taskBox.querySelector("[data-task-step]");
  const taskElapsed = taskBox.querySelector("[data-task-elapsed]");
  const idleStep = taskStep.textContent;
  let query = null; // the query in flight

  const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  // The first pending table the SQL names, qualified or bare (not as another schema's).
  const pendingNamed = (sql) => Array.from(document.querySelectorAll(".sidebar [data-pending][data-name]"))
    .find((node) => {
      const qualified = node.dataset.name;
      const bare = qualified.slice(qualified.indexOf(".") + 1);
      const names = [qualified, bare].map(escapeRe).join("|");
      return new RegExp(`(^|[^\\w.])(${names})(?!\\w)`, "i").test(sql);
    }) || null;

  const tickQuery = (q) => {
    if (query !== q) return;
    const ms = Date.now() - q.start;
    taskElapsed.textContent = window.FabricGymTask.formatDuration(ms / 1000);
    q.tickTimer = setTimeout(() => tickQuery(q), 1000 - (ms % 1000) + 10);
  };

  const endQuery = (q, restore = true) => {
    if (query !== q) return;
    query = null;
    clearTimeout(q.panelTimer);
    clearTimeout(q.tickTimer);
    taskBox.hidden = true;
    taskStep.textContent = idleStep;
    taskElapsed.textContent = "";
    if (q.skeleton.isConnected) {
      // Nothing was swapped in (no answer, an abort): the result the query replaced returns.
      if (restore) result.replaceChildren(...q.before);
    } else if (q.pending && result.querySelector("table")) {
      delete q.pending.dataset.pending; // built: the next query names it as any other
    }
  };

  document.addEventListener("htmx:beforeRequest", (e) => {
    const target = e.detail.target;
    if (!target || target.id !== "result" || !isUserRequest(e) || !e.detail.xhr) return;
    const before = query ? query.before : Array.from(result.childNodes);
    // A newer query takes over the wait, and the request: one still in flight here was sent
    // by another element (the pager, then Run), which no busy mark held back.
    const older = query;
    if (older) {
      endQuery(older, false);
      older.xhr.abort();
    }
    const skeleton = skeletonTpl.content.firstElementChild.cloneNode(true);
    result.replaceChildren(skeleton);
    // What the request sends, after htmx:configRequest: a pager's is the shown query (the
    // result's echo), not the editor's.
    const params = e.detail.requestConfig.parameters;
    const sent = { sql: params.sql || "", scope: params.scope || "", runs: params.runs || "" };
    const pending = pendingNamed(sent.sql);
    const q = {
      ...sent, xhr: e.detail.xhr, start: Date.now(), before, skeleton, pending, panelTimer: null, tickTimer: null,
    };
    query = q;
    taskStep.textContent = pending ? `Building ${pending.dataset.name}` : idleStep;
    q.panelTimer = setTimeout(() => {
      if (query !== q) return;
      taskBox.hidden = false;
      tickQuery(q);
    }, tokenMs("--delay-task", 2000));
    e.detail.xhr.addEventListener("loadend", () => endQuery(q), { once: true });
  });
});

// A report section on a Reports tab loads its page only when first opened, so a
// tab of collapsed reports renders none of them. "toggle" does not bubble, so
// listen in the capture phase; that also covers sections htmx swaps in later.
document.addEventListener(
  "toggle",
  (e) => {
    const section = e.target;
    if (!(section instanceof HTMLDetailsElement) || !section.open) return;
    if (!section.classList.contains("report")) return;
    const frame = section.querySelector("iframe[data-src]");
    if (frame && !frame.getAttribute("src")) frame.setAttribute("src", frame.dataset.src);
  },
  true,
);

// File viewer: Expand all / Collapse all open or close every fold in the viewer.
document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-tree-toggle]");
  if (!btn) return;
  const open = btn.dataset.treeToggle === "open";
  const view = btn.closest(".file-view");
  if (view) view.querySelectorAll("details").forEach((d) => { d.open = open; });
});

// data-autosubmit (RD7): a field that applies as soon as it changes (a metric picker)
// submits its form. Delegated, so a field drawn by a swap needs no wiring.
document.addEventListener("change", (e) => {
  const field = e.target.closest("[data-autosubmit]");
  if (field && field.form) field.form.requestSubmit();
});

// File viewer tables: a click anywhere on a header (its type line too) sorts the shown
// rows by that column, numerically when every non-empty cell parses with Number(), else
// as text; the header's button (ui.sort_header) makes Enter and Space a click, so the
// keyboard sorts through the same handler. A second click on the same header reverses it.
document.addEventListener("click", (e) => {
  const th = e.target.closest("table.sortable th[data-col]");
  if (!th) return;
  const table = th.closest("table");
  const col = Number(th.dataset.col);
  const dir = th.getAttribute("aria-sort") === "ascending" ? "descending" : "ascending";
  const tbody = table.tBodies[0];
  const rows = Array.from(tbody.rows);
  const cell = (r) => (r.cells[col] ? r.cells[col].textContent.trim() : "");
  const numeric = rows.every((r) => cell(r) === "" || !Number.isNaN(Number(cell(r))));
  const key = (r) => (numeric ? (cell(r) === "" ? null : Number(cell(r))) : cell(r));
  const sign = dir === "ascending" ? 1 : -1;
  rows.sort((a, b) => {
    const x = key(a);
    const y = key(b);
    if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1; // empty cells last
    return x < y ? -sign : x > y ? sign : 0;
  });
  table.querySelectorAll("th[aria-sort]").forEach((h) => h.removeAttribute("aria-sort"));
  th.setAttribute("aria-sort", dir);
  rows.forEach((r) => tbody.appendChild(r));
});

// Tooltips (app.css, R-F1-2): a .tip-host's .tip is position: fixed and placed against
// the window, so no clipping container cuts it: 4 px above its host, below when that
// would leave under 8 px above, its left kept 8 px inside the window. The host carries
// .tip-hover (CSS delays the reveal) and .tip-focus (keyboard focus, shown at once).
// Escape closes every open tip until the pointer leaves or focus moves. Delegated on
// document, so hosts htmx swaps in later work too.
const openTips = new Set();

// A space token in px, or ``fallback`` (its value today) if it is not written in px:
// parseFloat would misread another unit, and throwing here would leave a revealed tip
// unplaced and untracked. tests/test_design_tokens.py holds the tokens to px.
function tipPx(name, fallback) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value.endsWith("px") ? parseFloat(value) : fallback;
}

function placeTip(host) {
  const tip = host.querySelector(":scope > .tip");
  if (!tip) return;
  const gap = tipPx("--space-1", 4);
  const margin = tipPx("--space-2", 8);
  const at = host.getBoundingClientRect();
  const { width, height } = tip.getBoundingClientRect();
  let top = at.top - gap - height;
  if (top < margin) top = at.bottom + gap;
  const right = document.documentElement.clientWidth - width - margin;
  const left = Math.max(margin, Math.min(at.left + (at.width - width) / 2, right));
  tip.style.left = `${Math.round(left)}px`;
  tip.style.top = `${Math.round(top)}px`;
}

function setTip(host, cls, on) {
  if (!host.isConnected) {
    openTips.delete(host); // swapped out by htmx while open
    return;
  }
  if (on && host.classList.contains("tip-dismissed")) return;
  host.classList.toggle(cls, on);
  const open = host.classList.contains("tip-hover") || host.classList.contains("tip-focus");
  if (open && !openTips.has(host)) {
    placeTip(host);
    openTips.add(host);
  } else if (!open) {
    openTips.delete(host);
  }
}

document.addEventListener("mouseover", (e) => {
  const host = e.target.closest(".tip-host");
  if (host) setTip(host, "tip-hover", true);
});
document.addEventListener("mouseout", (e) => {
  const host = e.target.closest(".tip-host");
  if (!host || host.contains(e.relatedTarget)) return;
  host.classList.remove("tip-dismissed");
  setTip(host, "tip-hover", false);
});
document.addEventListener("focusin", (e) => {
  const host = e.target.closest(".tip-host");
  // Keyboard focus only: a click's focus would keep the tip up after the pointer left.
  if (host && e.target.matches(":focus-visible")) setTip(host, "tip-focus", true);
});
document.addEventListener("focusout", (e) => {
  const host = e.target.closest(".tip-host");
  if (!host || host.contains(e.relatedTarget)) return;
  host.classList.remove("tip-dismissed");
  setTip(host, "tip-focus", false);
});
// Whether a host's tip is on screen: past its hover delay (visibility turns visible only
// then), and not under an open modal dialog. A dialog's trigger is a tip host too (every
// command button has its phrase tip) and keeps .tip-hover while the cursor rests where
// it clicked, its tip drawn under the backdrop.
function tipShowing(host) {
  const tip = host.querySelector(":scope > .tip");
  if (!tip || getComputedStyle(tip).visibility !== "visible") return false;
  const modal = document.querySelector("dialog:modal");
  return !modal || modal.contains(host);
}

// The first Escape only closes a tip you can see, and nothing else (preventDefault keeps
// an open dialog open). With none showing (one still waiting out its delay, or one under
// the dialog), Escape reaches the dialog as usual; either way it closes every open tip.
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  openTips.forEach((host) => {
    if (!host.isConnected) openTips.delete(host);
  });
  if (!openTips.size) return;
  if ([...openTips].some(tipShowing)) e.preventDefault();
  openTips.forEach((host) => {
    host.classList.remove("tip-hover", "tip-focus");
    host.classList.add("tip-dismissed");
  });
  openTips.clear();
});
// The page or a container scrolling moves the host under a fixed tip: follow it.
const replaceTips = () => {
  openTips.forEach((host) => (host.isConnected ? placeTip(host) : openTips.delete(host)));
};
document.addEventListener("scroll", replaceTips, { capture: true, passive: true });
window.addEventListener("resize", replaceTips);

// Feedback (ui-refinement.md#feedback, design-language.md#progress, #messages): busy
// controls, the page progress line, toasts and the failure banner, for every htmx request.
// The shell (base.html) draws every piece; this only shows, hides and fills them.

// A request the user started, told apart from a timer's by its trigger, never its URL:
// htmx hands its request the event that triggered it. A poll ("every 2s"), "load" and
// "load delay:2s" have none, "revealed" has its own synthetic event, and htmx.ajax() has
// none, so none of those is the user's. A synthetic "submit" (htmx.trigger(form, "submit"),
// the SQL editor's Ctrl-Enter) is: it stands for the user's keystroke. "toggle" (the SQL
// sidebar opening a table's lazy metric list) stays out on purpose: that region draws its
// own skeleton, which is its feedback.
const USER_EVENTS = new Set(["click", "submit", "change", "input", "keydown", "keyup", "search"]);

function isUserRequest(evt) {
  const config = evt.detail && evt.detail.requestConfig;
  const trigger = config && config.triggeringEvent;
  return Boolean(trigger && USER_EVENTS.has(trigger.type));
}

// A duration token in ms ("300ms" or "5s"), or ``fallback`` (its value today).
function tokenMs(name, fallback) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  if (value.endsWith("ms")) return parseFloat(value);
  if (value.endsWith("s")) return parseFloat(value) * 1000;
  return fallback;
}

// The button a user-started request makes busy: the button that issued it, or a form's
// submitter (htmx marks a form's request on the form; app.css styles its submit button).
function busyControl(evt) {
  const elt = evt.detail.elt;
  if (!(elt instanceof Element)) return null;
  if (elt.matches("form")) {
    const trigger = evt.detail.requestConfig.triggeringEvent;
    return (trigger && trigger.submitter) || elt.querySelector("[type=submit]");
  }
  return elt.matches("button, .btn") ? elt : null;
}

// Each outstanding user-started request (its XHR) and the control it made busy, if any.
const userRequests = new Map();
let progressTimer = null;

function setPageProgress(on) {
  const line = document.getElementById("page-progress");
  if (line && line.hidden === on) line.hidden = !on;
}

document.addEventListener("htmx:beforeRequest", (e) => {
  if (!isUserRequest(e) || !e.detail.xhr) return;
  let control = busyControl(e);
  // Busy: aria-disabled, not disabled, so the control keeps its focus and its width.
  if (control && !control.hasAttribute("aria-disabled")) {
    control.setAttribute("aria-disabled", "true");
    control.dataset.busy = "";
  } else {
    control = null; // disabled by someone else: theirs to clear
  }
  const xhr = e.detail.xhr;
  userRequests.set(xhr, control);
  // The XHR's own loadend, not htmx:afterRequest: it fires however the request ends (a
  // response, an error, an abort, a timeout) and wherever its element went. htmx sends
  // afterRequest only to the element (and, after a response, to an ancestor it noted), so
  // an element an unrelated swap removed mid-request (a pager click racing a poll's swap
  // of its table) would leave the line and the busy state on for good. loadend comes after
  // load, so after htmx has swapped the response in.
  xhr.addEventListener("loadend", () => endUserRequest(xhr), { once: true });
  if (userRequests.size === 1 && progressTimer === null) {
    progressTimer = setTimeout(() => setPageProgress(true), tokenMs("--delay-progress", 300));
  }
});

function endUserRequest(xhr) {
  if (!userRequests.has(xhr)) return;
  const control = userRequests.get(xhr);
  userRequests.delete(xhr);
  if (control) {
    control.removeAttribute("aria-disabled");
    delete control.dataset.busy;
  }
  if (!userRequests.size) {
    clearTimeout(progressTimer);
    progressTimer = null;
    setPageProgress(false);
  }
}

// A request that succeeded (2xx, 3xx) clears a failure banner; a 4xx is the request's own
// fault and leaves it as it is.
document.addEventListener("htmx:afterRequest", (e) => {
  const xhr = e.detail.xhr;
  if (xhr && xhr.status >= 200 && xhr.status < 400) setFailure(null);
});

// A busy control ignores activation until its request ends: pointer clicks (app.css also
// stops them), the click Enter or Space makes, and a busy form's submit (Enter in a field).
// In the capture phase, so the control's own htmx listener never hears it.
function swallowBusy(e) {
  e.preventDefault();
  e.stopImmediatePropagation();
}
document.addEventListener("click", (e) => {
  if (e.target.closest("[data-busy], form.htmx-request [type=submit]")) swallowBusy(e);
}, true);
document.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === " ") && e.target.closest("[data-busy]")) swallowBusy(e);
}, true);
document.addEventListener("submit", (e) => {
  if (e.target.closest("form.htmx-request")) swallowBusy(e);
}, true);

// Toasts: a response's HX-Trigger header {"toast": {"tone", "text"}} (feedback.py) fires a
// "toast" event; its toast is cloned from the shell's template (one per tone, so there is
// none for danger), at most three shown, each gone after --dur-toast or when dismissed.
// Holding a toast while it is pointed at or focused, its time starting again once both
// leave, is a deliberate extension of design-language.md#messages (WCAG 2.2.1, timing
// adjustable): it never vanishes under the pointer or from under the keyboard.
const MAX_TOASTS = 3;

function armToast(toast) {
  const wait = tokenMs("--dur-toast", 5000);
  const held = () => toast.matches(":hover") || toast.contains(document.activeElement);
  const arm = () => {
    clearTimeout(toast.toastTimer);
    toast.toastTimer = setTimeout(() => {
      if (held()) return; // pointed at or focused when it fell due: leaving re-arms it
      toast.remove();
    }, wait);
  };
  const hold = () => clearTimeout(toast.toastTimer);
  const release = (e) => {
    if (e.relatedTarget && toast.contains(e.relatedTarget)) return;
    arm();
  };
  toast.addEventListener("mouseenter", hold);
  toast.addEventListener("focusin", hold);
  toast.addEventListener("mouseleave", release);
  toast.addEventListener("focusout", release);
  arm();
}

function showToast(detail) {
  const region = document.getElementById("toasts");
  const template = document.getElementById("toast-template");
  if (!region || !template || !detail) return;
  const proto = Array.from(template.content.querySelectorAll(".toast"))
    .find((t) => t.dataset.tone === detail.tone);
  if (!proto) return;
  const toast = proto.cloneNode(true);
  toast.querySelector("[data-toast-text]").textContent = String(detail.text || "");
  region.append(toast);
  while (region.children.length > MAX_TOASTS) region.firstElementChild.remove();
  armToast(toast);
}

document.addEventListener("toast", (e) => showToast(e.detail));
document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-toast-dismiss]");
  if (!btn) return;
  const toast = btn.closest(".toast");
  if (toast && toast.closest("#toasts")) toast.remove();
});

// The failure banners: a request that failed with no place to show its error. No answer
// at all (a network error, a timeout) shows #studio-unreachable; a server error on a
// request that swaps nothing (hx-swap="none", as polls for side effects are) shows
// #studio-error. A server error with a target shows its error card there instead. Both
// are drawn by base.html with their words; this picks one ("unreachable", "error") or
// none, and the next request that succeeds clears it.
function setFailure(which) {
  for (const kind of ["unreachable", "error"]) {
    const banner = document.getElementById(`studio-${kind}`);
    const on = kind === which;
    if (banner && banner.hidden === on) banner.hidden = !on;
  }
}

function swapsSomewhere(detail) {
  if (!detail.target) return false;
  const host = detail.elt instanceof Element ? detail.elt.closest("[hx-swap], [data-hx-swap]") : null;
  const swap = host ? host.getAttribute("hx-swap") || host.getAttribute("data-hx-swap") : "";
  return !/^\s*none\b/.test(swap || htmx.config.defaultSwapStyle);
}

document.addEventListener("htmx:sendError", () => setFailure("unreachable"));
document.addEventListener("htmx:timeout", () => setFailure("unreachable"));
document.addEventListener("htmx:responseError", (e) => {
  const xhr = e.detail.xhr;
  if (xhr && xhr.status >= 500 && !swapsSomewhere(e.detail)) setFailure("error");
});
document.addEventListener("click", (e) => {
  if (e.target.closest("[data-reload-page]")) location.reload();
});

// A copyable's Copy (_ui.html copyable): its text goes to the clipboard and "Copied" shows
// for a moment beside it. Without the clipboard API (a page not served over https or
// localhost) the text is selected and copied the old way; if that fails too, the note says
// Copy can't work here. The same notes as a task panel's Copy (static/task.js).
document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-copy]");
  const host = btn && btn.closest("[data-copy-host]");
  const source = host && host.querySelector("[data-copy-source]");
  if (!source) return;
  const flash = (ok) => {
    const note = host.querySelector(ok ? "[data-copied]" : "[data-copy-failed]");
    const other = host.querySelector(ok ? "[data-copy-failed]" : "[data-copied]");
    if (other) other.hidden = true;
    if (!note) return;
    note.hidden = false;
    clearTimeout(note.hideTimer);
    note.hideTimer = setTimeout(() => { note.hidden = true; }, 2000);
  };
  const fallback = () => {
    const range = document.createRange();
    range.selectNodeContents(source);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
    flash(ok);
  };
  if (!navigator.clipboard) return fallback();
  navigator.clipboard.writeText(source.textContent).then(() => flash(true), fallback);
});

// Dialogs a button opens (data-open-dialog, the dialog's id; design-language.md#dialogs): shown
// modal, focus on its first field. Cancel (data-close-dialog, on any page's dialog), Escape and
// a click on the backdrop close it, and focus goes back to the button that opened it. A
// data-modal dialog drawn open (Add Lab's refused plain post) is reopened modal once the
// script runs.
let modalOpener = null; // the button that opened the data-modal dialog showing now

document.addEventListener("click", (e) => {
  const opener = e.target.closest("[data-open-dialog]");
  if (!opener) return;
  const dialog = document.getElementById(opener.dataset.openDialog);
  if (!(dialog instanceof HTMLDialogElement) || dialog.open) return;
  modalOpener = opener;
  dialog.showModal();
});

// The modal dialog a press began on its backdrop, if it did: a click there closes it only
// then, not when a text selection dragged out of a field ends past the dialog's edge.
let backdropPress = null;
document.addEventListener("pointerdown", (e) => {
  const dialog = e.target instanceof Element ? e.target.closest("dialog[data-modal]") : null;
  backdropPress = dialog && e.target === dialog ? dialog : null;
}, true);

document.addEventListener("click", (e) => {
  const close = e.target.closest("[data-close-dialog]");
  if (close) {
    close.closest("dialog")?.close();
    return;
  }
  // The dialog element itself is only hit outside its content: its backdrop.
  const dialog = e.target.closest("dialog[data-modal]");
  if (!dialog || e.target !== dialog || backdropPress !== dialog) return;
  const box = dialog.getBoundingClientRect();
  const inside = e.clientX >= box.left && e.clientX <= box.right
    && e.clientY >= box.top && e.clientY <= box.bottom;
  if (!inside) dialog.close();
});

// close does not bubble: in the capture phase this sees each dialog's own, its target the dialog.
document.addEventListener("close", (e) => {
  const dialog = e.target;
  if (!(dialog instanceof HTMLDialogElement) || !dialog.matches("[data-modal]")) return;
  const focused = document.activeElement;
  const lost = !focused || focused === document.body || dialog.contains(focused);
  if (lost && modalOpener && modalOpener.isConnected) modalOpener.focus();
  modalOpener = null;
}, true);

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("dialog[data-modal][open]").forEach((dialog) => {
    dialog.close();
    dialog.showModal();
  });
});

// Add Lab (ui-refinement.md#labs-list). A refusal redraws only the dialog's field row, so focus
// goes back into the field. Success redraws #labs-body, the open dialog with it (a removed
// dialog sends no close event), so focus goes to the page's new Add Lab button. The XHR's own
// loadend comes after htmx has swapped the answer in.
document.addEventListener("htmx:beforeRequest", (e) => {
  const form = e.detail.elt instanceof Element ? e.detail.elt.closest("form#add-lab") : null;
  if (!form || !e.detail.xhr) return;
  const xhr = e.detail.xhr;
  xhr.addEventListener("loadend", () => {
    let next = null;
    if (xhr.status >= 200 && xhr.status < 300) {
      next = document.getElementById("add-lab-open");
      modalOpener = null;
    } else if (xhr.status === 400) {
      next = document.getElementById("add-lab-path");
    }
    if (next) next.focus();
  }, { once: true });
});

// A refused field in a form that is its own form-grid row (form[data-refocus-invalid], the lab
// page's Create rows, ui-refinement.md#lab-page): the 400 answer replaces the row with its error
// under the field, so focus goes back into the invalid field, the caret after what was typed.
// The row is found again by id, as the form that sent the request is gone. The XHR's own
// loadend comes after htmx has swapped the answer in. Any other answer (a refusal for the
// output panel, a command started) is not the row's: a name error it still shows from
// before is stale, so it is cleared, and a later refusal never focuses that field again.
function clearInvalid(row) {
  row.classList.remove("is-invalid");
  row.querySelectorAll(".form-error").forEach((p) => p.remove());
  row.querySelectorAll('[aria-invalid="true"]').forEach((field) => {
    field.removeAttribute("aria-invalid");
    const ids = (field.getAttribute("aria-describedby") || "").split(/\s+/)
      .filter((ref) => ref && document.getElementById(ref));
    if (ids.length) field.setAttribute("aria-describedby", ids.join(" "));
    else field.removeAttribute("aria-describedby");
  });
}

document.addEventListener("htmx:beforeRequest", (e) => {
  const form = e.detail.elt instanceof Element ? e.detail.elt.closest("form[data-refocus-invalid]") : null;
  if (!form || !form.id || !e.detail.xhr) return;
  const id = form.id;
  const xhr = e.detail.xhr;
  xhr.addEventListener("loadend", () => {
    const row = document.getElementById(id);
    if (!row) return;
    if (xhr.getResponseHeader("HX-Retarget") !== `#${id}`) {
      clearInvalid(row);
      return;
    }
    if (xhr.status !== 400) return;
    const field = row.querySelector('[aria-invalid="true"]');
    if (!field) return;
    field.focus();
    if (typeof field.setSelectionRange === "function") {
      field.setSelectionRange(field.value.length, field.value.length);
    }
  }, { once: true });
});

// Whole-row links (design-language.md#data): a click anywhere in a [data-row-link] row follows
// its a[data-row-target], except on another control in the row or when it ends a text
// selection. The link stays the way in for the keyboard and assistive technology. A
// focusable truncated text (ui.truncated without a link: a lab's path) takes focus only to
// show its tip, so it is no control; a disabled control's tip host still is.
document.addEventListener("click", (e) => {
  const row = e.target.closest("[data-row-link]");
  if (!row || e.defaultPrevented || e.button !== 0) return;
  const control = e.target.closest("a[href], button, input, select, textarea, label, summary, [tabindex]:not(.truncate-host)");
  if (control && row.contains(control)) return;
  const selection = window.getSelection();
  if (selection && !selection.isCollapsed && row.contains(selection.anchorNode)) return;
  const link = row.querySelector("a[data-row-target]");
  if (!link) return;
  if (e.metaKey || e.ctrlKey || e.shiftKey) window.open(link.href, "_blank", "noopener");
  else location.assign(link.href);
});

// A running lab's elapsed time on the Labs list (templates/_labs_status_cell.html): each
// [data-elapsed] ticks from data-started-at on the server's clock (data-now, when it was
// drawn), in the task panel's words (task.js). Nothing is polled: the timer only reads the
// clock, and stops when no running lab is shown.
const elapsedOffsets = new WeakMap(); // clock element -> server time less this browser's, in ms
let elapsedTimer = null;

function tickElapsed() {
  elapsedTimer = null;
  const clocks = document.querySelectorAll("[data-elapsed][data-started-at]");
  if (!clocks.length || !window.FabricGymTask) return;
  clocks.forEach((clock) => {
    if (!elapsedOffsets.has(clock)) {
      elapsedOffsets.set(clock, Number(clock.dataset.now) * 1000 - Date.now());
    }
    const seconds = (Date.now() + elapsedOffsets.get(clock)) / 1000 - Number(clock.dataset.startedAt);
    const text = window.FabricGymTask.formatDuration(seconds);
    if (clock.textContent !== text) clock.textContent = text;
  });
  elapsedTimer = setTimeout(tickElapsed, 1000);
}

const startElapsed = () => {
  if (elapsedTimer === null) tickElapsed();
};
document.addEventListener("DOMContentLoaded", startElapsed);
document.addEventListener("htmx:afterSettle", startElapsed);
document.addEventListener("htmx:oobAfterSwap", startElapsed);
