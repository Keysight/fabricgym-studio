// The lab page. htmx does the requests; this only opens a
// command's confirmation as a modal dialog, closes it on Cancel or once the command is sent,
// and keeps its confirm button off while a typed value is not yet in the command it shows. A
// rebuild's preview opens in the same place, its diff drawn by the editor bundle (below).
// The command's output is its task panel's (static/task.js), whose Follow keeps it at its end.
document.addEventListener("htmx:afterSwap", (e) => {
  const target = e.detail && e.detail.target;
  if (!target || target.id !== "command-dialog") return;
  const dialog = target.querySelector("dialog");
  if (dialog && !dialog.open) dialog.showModal();
});

// Cleanup's confirm fetches core's plan, which takes a while (ui-refinement.md#other-waits):
// past --delay-skeleton, the dialog opens at once with a skeleton plan (lab.html's
// #cleanup-skeleton), and the swap above replaces it with the real dialog when the answer
// lands, so only one is ever open. Closing the skeleton (Cancel, Escape) drops the request;
// an answer that never comes takes the skeleton away with it.
let planWait = null; // the cleanup confirm in flight: its XHR, timer and skeleton dialog
let dialogOpener = null; // the button that asked for the dialog, given focus back on close

document.addEventListener("htmx:beforeRequest", (e) => {
  const target = e.detail.target;
  const elt = e.detail.elt;
  if (!target || target.id !== "command-dialog" || !e.detail.xhr) return;
  if (!(elt instanceof Element) || elt.closest("dialog")) return; // Update Command: same dialog
  dialogOpener = elt;
  const template = document.getElementById("cleanup-skeleton");
  if (!template || elt.dataset.action !== "cleanup" || !isUserRequest(e)) return;
  const wait = { xhr: e.detail.xhr, timer: null, dialog: null };
  planWait = wait;
  wait.timer = setTimeout(() => {
    if (planWait !== wait) return;
    target.replaceChildren(template.content.cloneNode(true));
    wait.dialog = target.querySelector("dialog");
    wait.dialog.addEventListener("close", () => {
      if (planWait !== wait) return; // replaced by the real dialog
      planWait = null;
      wait.dialog.remove();
      wait.xhr.abort();
    }, { once: true });
    wait.dialog.showModal();
  }, tokenMs("--delay-skeleton", 300));
  wait.xhr.addEventListener("loadend", () => {
    clearTimeout(wait.timer);
    if (planWait !== wait) return;
    planWait = null;
    if (wait.dialog && wait.dialog.isConnected) {
      wait.dialog.close();
      wait.dialog.remove();
    }
  }, { once: true });
});

// The answer is in: from here the swap owns #command-dialog, and the skeleton goes with it.
document.addEventListener("htmx:beforeSwap", (e) => {
  if (!planWait || e.detail.xhr !== planWait.xhr) return;
  clearTimeout(planWait.timer);
  planWait = null;
});

// A dialog opened after the skeleton was focused there, not on its button, so the browser has
// nothing to give focus back to when it closes: it stays on the closed dialog's control, then
// falls to the page. Give it back to the button that asked.
document.addEventListener("close", (e) => {
  // e.target, read directly: close does not bubble, so this capture listener sees each
  // dialog's own event, and the dialog is its target (there is nothing to closest from).
  const dialog = e.target;
  if (!(dialog instanceof HTMLDialogElement) || !dialog.closest("#command-dialog")) return;
  const focused = document.activeElement;
  const lost = !focused || focused === document.body || dialog.contains(focused);
  if (lost && dialogOpener && dialogOpener.isConnected) dialogOpener.focus();
}, true);

// A successful Move to Workspace redraws the page (lab-changed) without the row its button was
// in, so focus would fall to the page. Once the redraw settles, give it to the row that took the
// moved one's place, else the section's heading, else the page title (lab.html; tabindex -1).
let movePending = null; // the Move in flight: its XHR, its row's place, the page body it saw

const moveButtons = (body) => [...body.querySelectorAll("form[hx-post$='/move'] [type=submit]")];

document.addEventListener("htmx:beforeRequest", (e) => {
  const form = e.detail.elt instanceof Element ? e.detail.elt.closest("form[hx-post$='/move']") : null;
  const body = document.getElementById("lab-body");
  if (!form || !body || !e.detail.xhr) return;
  const index = moveButtons(body).indexOf(form.querySelector("[type=submit]"));
  movePending = { xhr: e.detail.xhr, index, body };
});

// A refused Move, or a redraw that fails, ends the wait: a later redraw (a command ending) is
// not the Move's, and must not move focus.
document.addEventListener("htmx:afterRequest", (e) => {
  if (!movePending || e.detail.successful) return;
  const redraw = e.detail.elt instanceof Element && e.detail.elt.closest("#lab-body") === e.detail.elt;
  if (e.detail.xhr === movePending.xhr || redraw) movePending = null;
});

document.addEventListener("htmx:afterSettle", () => {
  const body = document.getElementById("lab-body");
  if (!movePending || !body || body === movePending.body) return; // not the redraw yet
  const { index } = movePending;
  movePending = null;
  const next = moveButtons(body)[index] || document.getElementById("share-heading")
    || document.querySelector("h1.page-title[tabindex='-1']");
  if (next) next.focus();
});

// The page body's own redraw: its "lab-changed" GET, swapped over #lab-body (lab.html).
function isBodyRedraw(e) {
  const elt = e.detail.elt;
  return elt instanceof Element && elt.id === "lab-body";
}

// A failed redraw (a server error, or an answer with no #lab-body in it: an error page) would
// blank the page, as htmx swaps error answers here (base.html's responseHandling) and
// hx-select finds nothing: it is not swapped, and the shell's error banner says so. The
// banner is raised once the request has ended, as app.js clears it after any 2xx answer.
let failedRedraw = null; // the redraw's XHR whose swap was refused

document.addEventListener("htmx:beforeSwap", (e) => {
  if (!isBodyRedraw(e)) return;
  const xhr = e.detail.xhr;
  const answer = xhr.status >= 500 ? null
    : new DOMParser().parseFromString(e.detail.serverResponse || "", "text/html");
  if (answer && answer.getElementById("lab-body")) return;
  e.detail.shouldSwap = false;
  failedRedraw = xhr;
  movePending = null; // the page stays as it was: there is no redraw for a Move to wait on
});

document.addEventListener("htmx:afterRequest", (e) => {
  if (!failedRedraw || e.detail.xhr !== failedRedraw) return;
  failedRedraw = null;
  setFailure("error");
});

// Focus across the lab-changed redraw of #lab-body (a command starting or ending): every
// control in it is replaced, so focus there would fall to the page. Before the swap, a
// focused command button (or the reason host of a disabled one) is remembered by its
// data-action, its pipeline and its place among that pipeline's buttons for the action (a
// stage with several deployed files has a Cleanup each); once the redraw settles, the same
// button in the new body takes focus (its reason host, if it is now disabled), else its
// pipeline's heading (tabindex -1), else focus stays where it is. A Move's redraw is the
// Move's (above): its button is no command and in no pipeline, so nothing is kept for it.
// A button of the setup guide (_lab_guide.html, inside .pipeline-guide) is counted among the
// guide's buttons only, so the stage's Build is never taken for the guide's. The guide is
// loaded after the redraw, so its button is found once #lab-guide settles (below); until
// then focus waits on the pipeline's heading.
let bodyFocus = null; // { body, action, pipeline, index, inGuide } of the redraw on its way
let guideFocus = null; // { action, pipeline, index, placed } waiting for the guide's reload

const commandButtons = (root, action, pipelineId, inGuide = false) =>
  [...root.querySelectorAll("[data-action]")].filter((b) => b.dataset.action === action
    && (pipelineId !== null || !b.closest("section.pipeline"))
    && Boolean(b.closest(".pipeline-guide")) === inGuide);

document.addEventListener("htmx:beforeSwap", (e) => {
  if (!isBodyRedraw(e) || !e.detail.shouldSwap) return;
  bodyFocus = null;
  const body = e.detail.elt;
  const active = document.activeElement;
  if (!active || active === body || !body.contains(active)) return;
  const button = active.closest("[data-action]") || active.querySelector("[data-action]");
  const pipeline = active.closest("section.pipeline");
  if (!button && !pipeline) return;
  const pipelineId = pipeline ? pipeline.id : null;
  const action = button ? button.dataset.action : null;
  const inGuide = Boolean(button && button.closest(".pipeline-guide"));
  const index = button
    ? commandButtons(pipeline || body, action, pipelineId, inGuide).indexOf(button) : -1;
  bodyFocus = { body, action, pipeline: pipelineId, index, inGuide };
});

document.addEventListener("htmx:afterSettle", () => {
  const body = document.getElementById("lab-body");
  if (!bodyFocus || !body || body === bodyFocus.body) return; // not the redraw yet
  const { action, pipeline, index, inGuide } = bodyFocus;
  bodyFocus = null;
  if (body.contains(document.activeElement)) return; // someone has placed it already
  if (inGuide && action) {
    // The guide is not drawn yet: hold the heading (a charted pipeline's), then move on.
    const card = pipeline ? document.getElementById(pipeline) : null;
    const heading = card && body.contains(card) ? card.querySelector(".card-title") : null;
    if (heading) heading.focus({ preventScroll: true });
    guideFocus = { action, pipeline, index, placed: heading };
    return;
  }
  const scope = pipeline ? document.getElementById(pipeline) : body;
  if (!scope || !body.contains(scope)) return;
  let target = action ? commandButtons(scope, action, pipeline)[index] : null;
  if (target && target.disabled) target = target.parentElement.closest(".tip-host[tabindex]");
  if (!target && pipeline) target = scope.querySelector(".card-title");
  if (target) target.focus({ preventScroll: true });
});

// The guide partial has settled into #lab-guide (and its slots): the guide's button that
// had focus before the redraw takes it again (its reason host when now disabled), else its
// pipeline's heading; nothing moves when the user has put focus elsewhere meanwhile.
document.addEventListener("htmx:afterSettle", (e) => {
  const elt = e.detail.elt;
  if (!guideFocus || !(elt instanceof Element) || elt.id !== "lab-guide") return;
  const { action, pipeline, index, placed } = guideFocus;
  guideFocus = null;
  const active = document.activeElement;
  if (active && active !== document.body && active !== placed) return;
  const scope = (pipeline && document.getElementById(pipeline)) || elt;
  let target = commandButtons(scope, action, pipeline, true)[index] || null;
  if (target && target.disabled) target = target.parentElement.closest(".tip-host[tabindex]");
  if (!target && pipeline) target = scope.querySelector(".card-title");
  if (target) target.focus({ preventScroll: true });
});

// First Test's pick (_lab_guide.html's Pick buttons, data-guide-pick): held by this page
// only, never by the studio. A Pick's own
// request names it in its query; every later load of the guide in this page (each redraw of
// #lab-body reloads it) gets the same pick added, so it lasts until the page is left. Once
// the guide settles, the Pick that was pressed takes focus again (its button was replaced).
let guidePick = null; // { pipeline, workload } of the last Pick pressed
let pickFocus = null; // the same, waiting for the guide's redraw

document.addEventListener("click", (e) => {
  const pick = e.target instanceof Element ? e.target.closest("[data-guide-pick]") : null;
  if (!pick) return;
  guidePick = { pipeline: pick.dataset.guidePipeline, workload: pick.dataset.guidePick };
  pickFocus = guidePick;
});

document.addEventListener("htmx:configRequest", (e) => {
  const path = e.detail.path || "";
  if (!guidePick || !/^\/partials\/labs\/[^/?]+\/guide(\?|$)/.test(path)) return;
  if (/[?&]pick=/.test(path)) return; // a Pick's own request
  e.detail.parameters.pipeline = guidePick.pipeline;
  e.detail.parameters.pick = guidePick.workload;
});

document.addEventListener("htmx:afterSettle", (e) => {
  const elt = e.detail.elt;
  if (!pickFocus || !(elt instanceof Element) || elt.id !== "lab-guide") return;
  const { pipeline, workload } = pickFocus;
  pickFocus = null;
  const target = [...document.querySelectorAll("[data-guide-pick]")].find(
    (b) => b.dataset.guidePick === workload && b.dataset.guidePipeline === pipeline);
  if (target) target.focus({ preventScroll: true });
});

// What was typed and chosen in the Create card across the same redraw: the card is inside
// #lab-body, so a name typed while a command runs would be wiped when it ends. Before the
// swap each Create field's value is kept by its form's id and its name; once the redraw
// settles it is put back into the new field of that form and name (a select's only when the
// new select still offers it: the command may have created or built what it listed), and a
// field that had focus has it again, its caret where it was. Not hx-preserve: a preserved
// select would keep its old options. A name a Create has just made is not put back (R-F2-8):
// the redrawn Create section names that run, its row's form and the name
// (data-created-run, -form, -name), and while the field still holds that name it is left
// empty, once a run, so a name typed since, or into another row, is kept.
let createState = null; // { body, fields: [{ form, name, value }], focus } of the redraw
const createdRuns = new Set(); // the Create runs whose name has been left out already

const createdIn = (root) => {
  const section = root.querySelector(".create-section[data-created-run]");
  return section && {
    run: section.dataset.createdRun, form: section.dataset.createdForm, name: section.dataset.createdName,
  };
};
// A Create that had finished before the page opened has had its redraw.
{
  const body = document.getElementById("lab-body");
  const created = body && createdIn(body);
  if (created) createdRuns.add(created.run);
}

const createFields = (root) =>
  [...root.querySelectorAll(".create-card form[id] :is(input[type=text], select)")];

document.addEventListener("htmx:beforeSwap", (e) => {
  if (!isBodyRedraw(e) || !e.detail.shouldSwap) return;
  const body = e.detail.elt;
  const fields = createFields(body);
  const active = document.activeElement;
  const focused = fields.includes(active) ? active : null;
  createState = {
    body,
    fields: fields.map((f) => ({ form: f.form.id, name: f.name, value: f.value })),
    focus: focused && {
      form: focused.form.id,
      name: focused.name,
      caret: "selectionStart" in focused && focused.selectionStart !== null
        ? [focused.selectionStart, focused.selectionEnd, focused.selectionDirection] : null,
    },
  };
});

document.addEventListener("htmx:afterSettle", () => {
  const body = document.getElementById("lab-body");
  if (!createState || !body || body === createState.body) return; // not the redraw yet
  const { fields, focus } = createState;
  createState = null;
  const fieldOf = ({ form, name }) => {
    const el = document.getElementById(form);
    const field = el && body.contains(el) ? el.elements.namedItem(name) : null;
    return field instanceof HTMLInputElement || field instanceof HTMLSelectElement ? field : null;
  };
  const created = createdIn(body);
  const fresh = created && !createdRuns.has(created.run) ? created : null;
  if (fresh) createdRuns.add(fresh.run);
  for (const kept of fields) {
    if (fresh && kept.form === fresh.form && kept.name === "name" && kept.value === fresh.name) continue;
    const field = fieldOf(kept);
    if (!field || field.value === kept.value) continue;
    if (field instanceof HTMLSelectElement && ![...field.options].some((o) => o.value === kept.value)) continue;
    field.value = kept.value;
  }
  const field = focus && fieldOf(focus);
  if (!field) return;
  const active = document.activeElement;
  if (active !== field && body.contains(active) && active !== body) return; // placed already
  if (active !== field) field.focus({ preventScroll: true });
  if (focus.caret && field instanceof HTMLInputElement) field.setSelectionRange(...focus.caret);
});

// Cancel ([data-close-dialog]) is app.js's, as on every page.
document.addEventListener("click", (e) => {
  // htmx has already sent the request from its own listener on the button. A preview's
  // Accept is the exception: it stays open until the answer (below).
  const send = e.target.closest("dialog .dialog-actions [data-action]");
  if (send && !send.closest(".preview-dialog")) send.closest("dialog").close();
});

// A rebuild's preview (_preview_dialog.html): the
// bound file on disk against the file Build would write, as the editor bundle's diff view.
// The bundle is the file page's, loaded here on the first preview rather than with every lab
// page. A diff is disposed when its dialog closes or is replaced.
let editorLoad = null; // the bundle's load, once started; null again after a failed one
let previewDiff = null; // the diff view now drawn, if any

// ``js`` and ``css`` are the bundle's URLs with their content hash (app.py's asset map), so a
// browser that cached an older bundle, one without the diff view, fetches this one.
function loadEditor(js, css) {
  if (window.LabEditor) return Promise.resolve(window.LabEditor);
  if (editorLoad) return editorLoad;
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = css;
  const script = document.createElement("script");
  script.src = js;
  editorLoad = new Promise((resolve, reject) => {
    script.addEventListener("load", () => {
      if (window.LabEditor && window.LabEditor.createDiff) resolve(window.LabEditor);
      else reject(new Error("the editor bundle has no diff view"));
    });
    script.addEventListener("error", () => reject(new Error(`could not load ${script.src}`)));
    document.head.append(link, script);
  }).catch((err) => {
    editorLoad = null; // the next preview tries again
    link.remove();
    script.remove();
    throw err;
  });
  return editorLoad;
}

function dropDiff() {
  if (!previewDiff) return;
  previewDiff.dispose();
  previewDiff = null;
}

// The dialog was just opened (the first afterSwap listener): draw its diff, unless it has
// none (no changes, an error). A dialog closed or replaced while the bundle loads gets none;
// a bundle that cannot load says so in the diff's place.
function mountPreview(dialog) {
  const mount = dialog.querySelector("[data-preview-diff]");
  const dataEl = dialog.querySelector("#preview-data");
  if (!mount || !dataEl) return;
  const { disk, rebuilt } = JSON.parse(dataEl.textContent);
  const base = mount.dataset.editorBase; // where the bundle's workers live
  loadEditor(mount.dataset.editorJs, mount.dataset.editorCss).then((editor) => {
    if (!mount.isConnected || !dialog.open) return;
    dropDiff();
    previewDiff = editor.createDiff(mount, {
      original: disk,
      modified: rebuilt,
      theme: document.documentElement.dataset.theme,
      workerBase: base,
    });
  }, () => {
    if (!mount.isConnected) return;
    mount.hidden = true;
    const failed = dialog.querySelector("[data-preview-diff-failed]");
    if (failed) failed.hidden = false;
  });
}

document.addEventListener("htmx:afterSwap", (e) => {
  const target = e.detail && e.detail.target;
  if (!target || target.id !== "command-dialog") return;
  const dialog = target.querySelector("dialog.preview-dialog");
  if (dialog) mountPreview(dialog);
});

// A new answer in #command-dialog (another preview, or Accept's refusal with the new diff)
// replaces the dialog that holds the diff; a closed one (Cancel, Escape) needs it no more.
document.addEventListener("htmx:beforeSwap", (e) => {
  const target = e.detail && e.detail.target;
  if (target && target.id === "command-dialog") dropDiff();
});
document.addEventListener("close", (e) => {
  if (e.target instanceof HTMLDialogElement && e.target.matches(".preview-dialog")) dropDiff();
}, true);

// Accept on an adopted file saves nothing yet: it shows the warning and, in its place, the
// button that says the adopted L3 is dropped, which is the form's submit. Focus goes to it.
document.addEventListener("click", (e) => {
  const reveal = e.target.closest(".preview-dialog [data-reveal-adopted]");
  if (!reveal) return;
  const dialog = reveal.closest("dialog");
  const warning = dialog.querySelector("[data-adopted-step]");
  const first = reveal.closest("[data-accept-step]");
  const ack = dialog.querySelector("[data-accept-step='ack']");
  if (!warning || !first || !ack) return;
  warning.hidden = false;
  first.hidden = true;
  ack.hidden = false;
  warning.scrollIntoView({ block: "nearest" });
  const submit = ack.querySelector("[type=submit]");
  if (submit) submit.focus();
});

// Once Accept is pressed the preview cannot be closed until its answer: the server may
// already be starting Build, which closing the dialog would not stop, and a refusal comes
// back into this dialog. While the form's request is out (htmx's htmx-request on it, which
// also keeps Accept busy, app.js), Cancel is held off (aria-disabled, its clicks swallowed),
// and a click on the backdrop and Escape (the dialog's cancel event) do nothing.
function acceptPending(dialog) {
  return !!(dialog && dialog.querySelector("form.preview-accept.htmx-request"));
}
function holdCancel(e, held) {
  const form = e.detail.elt instanceof Element ? e.detail.elt.closest("form.preview-accept") : null;
  const cancel = form && form.closest("dialog")?.querySelector("[data-close-dialog]");
  if (!cancel) return;
  if (held) cancel.setAttribute("aria-disabled", "true");
  else cancel.removeAttribute("aria-disabled");
}
document.addEventListener("htmx:beforeRequest", (e) => holdCancel(e, true));
document.addEventListener("htmx:afterRequest", (e) => holdCancel(e, false));
// Capture phase, so it runs before app.js's close on Cancel and on the backdrop.
document.addEventListener("click", (e) => {
  const dialog = e.target instanceof Element ? e.target.closest("dialog.preview-dialog") : null;
  if (!acceptPending(dialog)) return;
  if (e.target === dialog || e.target.closest("[data-close-dialog]")) {
    e.preventDefault();
    e.stopImmediatePropagation();
  }
}, true);
document.addEventListener("cancel", (e) => {
  if (e.target instanceof HTMLDialogElement && e.target.matches(".preview-dialog") && acceptPending(e.target)) {
    e.preventDefault();
  }
}, true);

// Accept answers with the started Build in the output panel: the preview is done, and closes.
// Any refusal (the texts changed, adopted without the acknowledgement, busy) comes back as
// the preview dialog itself (HX-Retarget #command-dialog, a 409, which base.html's
// responseHandling swaps), replacing this one.
document.addEventListener("htmx:afterRequest", (e) => {
  const form = e.detail.elt instanceof Element ? e.detail.elt.closest("form.preview-accept") : null;
  if (!form || !e.detail.successful) return;
  const dialog = form.closest("dialog");
  if (dialog && dialog.open) dialog.close();
});

// The confirm button runs the command the dialog shows; a value typed since is not in it.
// Until Update Command puts it there, the footer shows the confirm's held twin instead
// (_command_dialog.html): the same command, disabled, its reason a tip that takes focus.
document.addEventListener("input", (e) => {
  const form = e.target.closest("dialog form.user-values");
  if (!form) return;
  const edited = [...form.querySelectorAll("input[type=text]")].some((i) => i.value !== i.defaultValue);
  const footer = form.closest("dialog").querySelector(".dialog-actions");
  const ready = footer && footer.querySelector("[data-confirm='ready']");
  const held = footer && footer.querySelector("[data-confirm='held']");
  if (!ready || !held) return;
  ready.hidden = edited;
  held.hidden = !edited;
  const send = ready.querySelector("[data-action]");
  if (send) send.disabled = edited;
});

// The file page: the schema-aware editor, a draft written
// 800 ms after the last change, the schema's errors as markers (checked once on load too, so a
// file that fails on disk says so), and Save, which stays off until the text differs from the
// file and passes; Cmd or Ctrl+S is Save from anywhere on the page. Every route answers JSON;
// the server decides again.
(() => {
  const dataEl = document.getElementById("file-data");
  if (!dataEl || !window.LabEditor) return;
  const data = JSON.parse(dataEl.textContent);
  const $ = (id) => document.getElementById(id);
  const status = $("file-status");
  const save = $("file-save");
  const banner = $("draft-banner");
  const conflict = $("file-conflict");
  const kinds = $("file-status-kinds");
  const DRAFT_DELAY_MS = 800;
  const SAVED_MS = 2000; // "Saved" shows this long, then the status clears
  // Reload's request, kept across the reload, that the page it opens focus the editor.
  const FOCUS_KEY = "fabricgym-file-focus";

  let baseSha = data.baseSha;
  let savedText = data.text;
  let draftPending = !!banner; // an undecided old draft is not overwritten by new typing
  let timer = null;
  let seq = 0; // the latest check wins; an older answer is dropped
  let overwriteSha = null;
  let savedTimer = null;
  let saving = false;
  let cleanText = null; // the text the last check found no issues in

  // Save is off by aria-disabled, never disabled: a disabled button drops the focus to the
  // page, as it would after every keyboard Save. Its click (Enter and Space make one too)
  // does nothing while it is off.
  const setSaveOff = (off) => {
    if (!save) return;
    if (off) save.setAttribute("aria-disabled", "true");
    else save.removeAttribute("aria-disabled");
  };
  const saveOff = () => save.getAttribute("aria-disabled") === "true";

  // The status beside Save: a clone of one of the page's inline statuses (lab_file.html),
  // picked by ``kind`` (busy, neutral, success, warning, danger), with ``text`` as its words.
  // No kind clears it. The script builds no component markup.
  const setStatus = (kind, text = "") => {
    clearTimeout(savedTimer);
    if (!status) return;
    const proto = kind && kinds ? kinds.content.querySelector(`[data-status="${kind}"]`) : null;
    if (!proto) {
      status.replaceChildren();
      return;
    }
    const shown = proto.cloneNode(true);
    shown.append(text);
    status.replaceChildren(shown);
  };
  const post = (route, fields) =>
    fetch(data.urls[route], {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      // Edit Anyway's page (data.override) sends the override with every write, which the
      // studio honours only for a generated file of a lab (lab_file_routes._writable).
      body: new URLSearchParams({ path: data.path, ...(data.override ? { override: "1" } : {}), ...fields }),
    });
  // The schema's problems: markers in the editor and, in the card under the header, one
  // clone of a server-drawn row each (lab_file.html), the same row either way: a line's
  // problem is a button, its line the leading token, that reveals and focuses that line.
  const issueCard = $("file-issues");
  const issueList = issueCard && issueCard.querySelector("[data-issue-list]");
  const issueNone = issueCard && issueCard.querySelector("[data-issue-none]");
  const issueKinds = $("file-issue-kinds");
  // While typing, new problems wait for a pause (ISSUES_WAIT_MS after the check, itself
  // DRAFT_DELAY_MS after the last key), so a half-typed line does not flash a list; problems
  // going away, and the answers to Save or to opening the page, show at once.
  const ISSUES_WAIT_MS = 1200;
  let issuesTimer = null;
  const showIssues = (issues, { wait = false } = {}) => {
    clearTimeout(issuesTimer);
    if (wait && issues.length) {
      issuesTimer = setTimeout(() => showIssues(issues), ISSUES_WAIT_MS);
      return;
    }
    editor.setMarkers(issues);
    if (!issueList || !issueKinds) return;
    if (issueNone) {
      issueNone.textContent = "No schema problems.";
      issueNone.hidden = issues.length > 0;
    }
    issueList.replaceChildren(
      ...issues.map((i) => {
        const kind = i.line ? "[data-issue-jump]" : "[data-issue-text]";
        const li = issueKinds.content.querySelector(kind).closest("li").cloneNode(true);
        li.querySelector("[data-issue-message]").textContent = i.message;
        if (i.line) {
          const button = li.querySelector("[data-issue-jump]");
          button.dataset.issueLine = String(i.line);
          if (i.column) button.dataset.issueColumn = String(i.column);
          button.querySelector("[data-issue-at]").textContent = `Line ${i.line}`;
        }
        return li;
      }),
    );
  };
  const problems = (n) => `${n} ${n === 1 ? "problem" : "problems"}: Save is off until fixed`;
  if (issueList) {
    issueList.addEventListener("click", (e) => {
      const jump = e.target.closest("[data-issue-jump]");
      if (!jump) return;
      editor.revealLine(Number(jump.dataset.issueLine), Number(jump.dataset.issueColumn) || 1);
    });
  }

  // The schema's check of ``text`` as request ``mine``: its problems shown whether or not
  // the text changed (after a pause in typing when ``wait``), and Save on only for a changed
  // text that passes.
  async function check(text, mine, wait = false) {
    try {
      const r = await post("validate", { text });
      if (!r.ok) throw new Error(`the check was refused (${r.status})`);
      const { issues } = await r.json();
      if (mine !== seq) return;
      showIssues(issues, { wait });
      cleanText = issues.length ? null : text;
      const changed = text !== savedText;
      setSaveOff(issues.length > 0 || !changed);
      if (issues.length) setStatus("warning", problems(issues.length));
      else if (changed) setStatus("neutral", "Unsaved changes (draft kept beside the file)");
      else setStatus(null);
    } catch (err) {
      if (mine === seq) setStatus("danger", `Could not reach the studio: ${err.message}`);
    }
  }

  async function settle(text) {
    const mine = ++seq;
    if (!draftPending) {
      try {
        const r = await post("draft", { text });
        if (!r.ok) throw new Error(`the draft was refused (${r.status})`);
      } catch (err) {
        if (mine === seq) setStatus("danger", `Could not reach the studio: ${err.message}`);
        return;
      }
    }
    await check(text, mine, true);
  }

  function onChange(text) {
    clearTimeout(timer);
    clearTimeout(issuesTimer); // problems found for older text wait for the next check
    seq += 1; // a check still running for older text no longer counts
    setSaveOff(true);
    if (text === savedText) setStatus(null);
    else setStatus("busy", "Checking…");
    timer = setTimeout(() => settle(text), DRAFT_DELAY_MS);
  }

  const editor = window.LabEditor.create($("file-editor"), {
    value: data.text,
    schemaUri: data.schemaUri,
    schema: data.schema,
    readOnly: data.readOnly,
    secrets: data.secrets,
    workerBase: data.workerBase,
    theme: document.documentElement.dataset.theme,
    onChange: data.readOnly ? undefined : onChange,
  });
  // The field a link opened the page at (``at``, a slash path): scrolled to, cursor on it.
  if (data.at) editor.revealPath(data.at);

  // Pickers: core's lab choices for this file,
  // loaded after the page (a command of up to 30 s), then drawn as chips in the editor. No
  // answer, or a failure, draws none: typing and the schema's completion work as before.
  const CREATE_POLL_MS = 400;
  const CREATE_WAIT_MS = 60000;
  const loadChoices = async () => {
    if (!data.choicesUrl) return;
    try {
      const r = await fetch(data.choicesUrl, { headers: { Accept: "application/json" } });
      if (!r.ok) return;
      const body = await r.json();
      editor.setChoices(body.choices ? { ...body.choices, onCreate } : null);
    } catch {
      // the studio unreachable: no pickers, as when lab choices fails
    }
  };
  // The words of a refused run (its reply is the command panel's HTML, with a banner).
  const refusal = async (r) => {
    const html = await r.text().catch(() => "");
    const doc = new DOMParser().parseFromString(html, "text/html");
    const words = doc.querySelector(".banner-text, .banner");
    return (words && words.textContent.trim()) || `Create was refused (${r.status})`;
  };
  // Create new… in a files:<kind> menu: the kind's scaffold, through the lab's /run as the lab
  // page's Create posts it, then waits for it to end and loads the choices again. Rejects with
  // the reason when the run is refused or fails; the menu shows it.
  async function onCreate(source, name) {
    const kind = source.replace(/^files:/, "");
    const r = await fetch(data.urls.run, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ action: "scaffold", kind, name }),
    });
    if (!r.ok) throw new Error(await refusal(r));
    const until = Date.now() + CREATE_WAIT_MS;
    for (;;) {
      await new Promise((done) => setTimeout(done, CREATE_POLL_MS));
      const p = await fetch(data.urls.runProgress).catch(() => null);
      const doc = p && p.ok ? await p.json().catch(() => null) : null;
      if (doc && doc.done) {
        if (doc.state !== "finished") {
          throw new Error(`Create ${doc.state}${doc.reason ? `: ${doc.reason}` : ""}; the lab page has its output`);
        }
        break;
      }
      if (Date.now() > until) throw new Error("Create is still running; the lab page shows its progress");
    }
    await loadChoices();
  }
  loadChoices();

  // A read-only page's draft can only be discarded (lab_file.html): the file is untouched.
  if (data.readOnly && banner) {
    const discard = $("draft-discard");
    discard.addEventListener("click", async () => {
      if (discard.disabled) return;
      const r = await post("discard", {}).catch(() => null);
      if (r && r.ok) banner.hidden = true;
    });
  }
  if (data.readOnly || !save) return;

  // The editor's own input: the four banner actions below hand the focus back to it when
  // their banner goes, rather than leave it on the page.
  const editorEl = $("file-editor");
  const focusEditor = () => {
    const input = editorEl.querySelector("textarea");
    if (input) input.focus();
  };

  // Save is busy while its request runs, as an htmx request's control is (app.js): it keeps
  // its focus and its width, and data-busy has app.js ignore its clicks and keys. It is off
  // again once the save ends, until the text changes, or, after a save that failed (the
  // studio unreachable, a server error), at once if the text it checked clean is unsaved.
  function setSaving(on) {
    saving = on;
    save.classList.toggle("is-busy", on);
    if (on) {
      save.setAttribute("aria-busy", "true");
      save.dataset.busy = "";
    } else {
      save.removeAttribute("aria-busy");
      delete save.dataset.busy;
      setSaveOff(true);
    }
  }

  // Whether the last save wrote the file (Save and Stop leaves only then).
  let lastSaveOk = false;
  async function doSave(sha) {
    lastSaveOk = false;
    if (saving) return;
    const text = editor.getValue();
    clearTimeout(timer);
    seq += 1;
    setStatus("busy", "Saving…");
    setSaving(true);
    let r;
    let body;
    // Save again is offered for the text the last check found clean, if it is still unsaved.
    const retry = () => {
      const now = editor.getValue();
      setSaveOff(!(now === cleanText && now !== savedText));
    };
    try {
      r = await post("save", { text, base_sha: sha });
      body = await r.json().catch(() => ({}));
    } catch (err) {
      setSaving(false);
      setStatus("danger", `Could not reach the studio: ${err.message}`);
      retry();
      return;
    }
    setSaving(false);
    if (r.status === 200) {
      lastSaveOk = true;
      baseSha = body.sha;
      savedText = text;
      cleanText = text;
      conflict.hidden = true;
      if (banner) banner.hidden = true;
      draftPending = false;
      // An experiment's record: Save also ran `experiment validate` (lab_file_routes._save).
      const check = body.check;
      if (check && check.ok === false) {
        showIssues(check.problems.map((message) => ({ line: null, column: null, message })));
        setStatus("warning", "Saved; experiment validate found problems");
      } else if (check && check.ok === null) {
        showIssues([]);
        setStatus("warning", `Saved; not validated: ${check.problems.join(" ")}`);
      } else {
        showIssues([]);
        setStatus("success", check ? "Saved and validated" : "Saved");
        savedTimer = setTimeout(() => setStatus(null), SAVED_MS);
      }
      if (editor.getValue() !== text) onChange(editor.getValue());
    } else if (r.status === 409) {
      overwriteSha = body.sha;
      $("conflict-disk").textContent = body.disk_text;
      conflict.hidden = false;
      setStatus("warning", "Not saved: the file changed on disk");
    } else if (r.status === 422) {
      showIssues(body.issues || []);
      cleanText = null;
      setStatus("danger", "Not saved: the text does not pass its schema");
    } else {
      setStatus("danger", `Not saved: ${body.detail || r.status}`);
      retry();
    }
  }

  save.addEventListener("click", () => { if (saveOff()) return; doSave(baseSha); });
  $("conflict-overwrite").addEventListener("click", async () => {
    await doSave(overwriteSha);
    if (conflict.hidden) focusEditor(); // saved; a refusal keeps the banner and its focus
  });
  $("conflict-reload").addEventListener("click", () => {
    try {
      sessionStorage.setItem(FOCUS_KEY, data.path);
    } catch {
      // no storage: the reloaded page opens with the focus on the page, as any page does
    }
    location.reload();
  });
  if (banner) {
    $("draft-restore").addEventListener("click", () => {
      draftPending = false;
      banner.hidden = true;
      editor.setValue(data.draft);
      focusEditor();
    });
    $("draft-discard").addEventListener("click", async () => {
      draftPending = false;
      banner.hidden = true;
      focusEditor();
      await post("discard", {});
      if (editor.getValue() !== savedText) onChange(editor.getValue());
    });
  }

  // Edit Anyway's Stop Editing (lab_file.html): with changes not saved, its dialog asks first:
  // Save and Stop leaves only when the save wrote the file (a schema problem or a conflict
  // stays, shown as Save shows them); Discard Changes removes the draft, then leaves.
  const stop = $("override-stop");
  const stopDialog = $("stop-editing");
  if (stop && stopDialog) {
    const leave = () => {
      window.location.href = stop.href;
    };
    stop.addEventListener("click", (e) => {
      if (editor.getValue() === savedText) return;
      e.preventDefault();
      stopDialog.showModal();
    });
    $("stop-save").addEventListener("click", async () => {
      stopDialog.close();
      await doSave(baseSha);
      if (lastSaveOk) leave();
    });
    $("stop-discard").addEventListener("click", async () => {
      clearTimeout(timer);
      seq += 1; // a draft write still to come for this text no longer counts
      await post("discard", {}).catch(() => null);
      leave();
    });
  }

  // Cmd or Ctrl+S is Save's click from anywhere on the page, editor included (R-F2-5). The
  // capture phase hears it before the editor does, and the browser's own Save dialog is held
  // back even while Save is off (nothing to save, a problem, a check or save under way).
  const onSaveKey = (e) => {
    if (!(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey) return;
    // The S key by its character, or by its place, for a layout without a Latin S.
    const isS = (e.key || "").toLowerCase() === "s" || e.code === "KeyS";
    if (!isS) return;
    e.preventDefault();
    if (saveOff() || saving) return;
    doSave(baseSha);
  };
  document.addEventListener("keydown", onSaveKey, true);

  // Escape in the editor leaves it for Save: the editor takes Tab, so this is the keyboard's
  // way out. Monaco stops an Escape it acts on (closing its suggest or find widget, dropping a
  // selection), so the document hears it on the way up only when the editor did not want it;
  // an open widget is checked too, in case one lets the key through.
  const widgetOpen = () => !!editorEl.querySelector(".suggest-widget.visible, .find-widget.visible");
  const onEscape = (e) => {
    if (e.key !== "Escape" || !editorEl.contains(e.target) || widgetOpen()) return;
    save.focus();
  };
  document.addEventListener("keydown", onEscape);

  // Reload's page: the focus goes to the editor once, then the request is spent.
  try {
    if (sessionStorage.getItem(FOCUS_KEY) === data.path) {
      sessionStorage.removeItem(FOCUS_KEY);
      focusEditor();
    }
  } catch {
    // no storage: nothing was asked
  }

  // The file as it is on disk is checked once now, so a file that fails its schema shows its
  // problems before any edit (no draft is written for it).
  check(data.text, ++seq);
})();

// The Pipelines header's Create (lab.html): the Create card is at the page's foot, so the
// link scrolls its section into view (below the sticky top bar: app.css's scroll-margin)
// and puts focus in the card's first field, ready to type a name or pick a pair.
document.addEventListener("click", (e) => {
  const jump = e.target.closest("[data-jump-create]");
  const section = jump && document.querySelector(".create-section");
  if (!section) return; // no card: the link's own #create-heading does nothing worse
  e.preventDefault();
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  section.scrollIntoView({ block: "start", behavior: still ? "auto" : "smooth" });
  const field = section.querySelector(
    ".create-card input:not([type=hidden]):not([disabled]), .create-card select:not([disabled])",
  );
  if (field) field.focus({ preventScroll: true });
});

// The guide partial lands seconds after the page and grows it above the card: a jump made
// before then is left short. When a swap settles with focus in the card but the field out
// of view, the section is brought back into view.
document.addEventListener("htmx:afterSettle", () => {
  const field = document.activeElement;
  const section = field && field.closest(".create-card") && field.closest(".create-section");
  if (!section) return;
  const box = field.getBoundingClientRect();
  if (box.top >= 0 && box.bottom <= window.innerHeight) return;
  section.scrollIntoView({ block: "start" });
});

// A Create keeps the page where it was. While it runs the task panel sticks under the top bar,
// and when it ends #lab-body is redrawn and the guide reloads above the card: each moves the
// content, and the browser's scroll anchoring does not hold the card in place. So the Create
// card's heading is pinned where it was on screen when the Create was sent, and put back
// after every swap that settles, until a few seconds after the redraw that ends the run, or
// until the user scrolls (wheel or touch). Its row then names the file made, with Edit.
let createAnchor = null; // { top, until } while pinned
const PIN_AFTER_REDRAW_MS = 4000;
const createHeadingTop = () => {
  const heading = document.getElementById("create-heading");
  return heading ? heading.getBoundingClientRect().top : null;
};
document.addEventListener("htmx:beforeRequest", (e) => {
  const elt = e.detail && e.detail.elt;
  if (!(elt instanceof Element) || !elt.closest(".create-card form")) return;
  const top = createHeadingTop();
  createAnchor = top === null ? null : { top, until: null };
});
document.addEventListener("htmx:afterSettle", (e) => {
  if (!createAnchor) return;
  if (createAnchor.until !== null && Date.now() > createAnchor.until) {
    createAnchor = null;
    return;
  }
  // The body's redraw ends the run: hold a little longer, for the guide's load after it.
  const target = e.detail && e.detail.elt;
  if (createAnchor.until === null && target instanceof Element && target.id === "lab-body") {
    createAnchor.until = Date.now() + PIN_AFTER_REDRAW_MS;
  }
  const top = createHeadingTop();
  if (top !== null && Math.abs(top - createAnchor.top) > 1) window.scrollBy(0, top - createAnchor.top);
});
for (const type of ["wheel", "touchmove"]) {
  addEventListener(type, () => { createAnchor = null; }, { passive: true });
}

// Pipelines collapse (_pipeline.html, _lab_guide.html: each card's header is a details'
// summary). The server draws them open only when the lab charts one; the guide may add cards
// of its own after, so the rule is applied again here: open only when the page has one
// pipeline card. What the user opens or closes (a click on a summary; Enter and Space on it
// click too) wins over the rule, and is put back after every redraw (a command redraws
// #lab-body) and kept for the session. Not the toggle event: it fires for the rule's own
// changes too, a task later, so it cannot tell the user's from them.
const PIPELINES_KEY = `lab-pipelines:${location.pathname}`;
let pipelineOpen = {};
try {
  pipelineOpen = JSON.parse(sessionStorage.getItem(PIPELINES_KEY) || "{}") || {};
} catch (err) {
  pipelineOpen = {}; // no storage: the rule alone, and the user's choices for this page only
}
const pipelineCards = () =>
  [...document.querySelectorAll("#lab-body section.pipeline")].filter((card) => card.querySelector("details.pipeline-details"));
function applyPipelineOpen() {
  const cards = pipelineCards();
  const lone = cards.length === 1;
  for (const card of cards) {
    const details = card.querySelector("details.pipeline-details");
    const want = Object.prototype.hasOwnProperty.call(pipelineOpen, card.id) ? pipelineOpen[card.id] : lone;
    if (details.open !== want) details.open = want;
  }
}
document.addEventListener("click", (e) => {
  const summary = e.target.closest("details.pipeline-details > summary.pipeline-header");
  const card = summary && summary.closest("section.pipeline");
  if (!card || !card.id) return;
  const details = summary.parentElement;
  setTimeout(() => {
    pipelineOpen[card.id] = details.open; // the click's own toggle has happened by now
    try {
      sessionStorage.setItem(PIPELINES_KEY, JSON.stringify(pipelineOpen));
    } catch (err) {
      // no storage: kept for this page only
    }
  }, 0);
});
document.addEventListener("htmx:afterSettle", applyPipelineOpen);
applyPipelineOpen();
