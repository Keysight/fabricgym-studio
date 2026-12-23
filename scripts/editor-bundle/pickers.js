// The editor's pickers: every scalar at
// one of the description's choice paths is drawn as a chip with a ▾; the ▾ (or Alt+Enter, or
// the context menu's "Choose a Value") opens a menu of the values core's `lab choices`
// returned, each with its description and origin, the current one ticked. A `files:<kind>`
// menu the page may scaffold for ends with Create new…. Choosing replaces exactly that one
// scalar through the editor's own edit (executeEdits), so undo, the draft and Save work as for
// typing, and the comments, layout and flow style around it stay as they are. The same values
// feed completion for those fields.
//
// choices: {paths: [{path, source}], values: {source: [{value, description, origin}]},
//           entries: {kind: [{value, description, origin}]}, create: [source], readOnly,
//           onCreate: (source, name) => Promise<void>}
// A source with no values entry draws no picker. Text that does not parse draws no chips
// (findPaths gives []), and nothing here throws into the editor's typing.
import * as monaco from "monaco-editor/esm/vs/editor/edcore.main.js";
import { findPaths, scalarEdit } from "./paths.mjs";

const FILES = "files:";
const ENTRIES = "entries:";
let menuSeq = 0;

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}

// ``extraEdits(text, hit, value)``, when given, returns more edits ({start, end, text}) that go
// with choosing ``value`` at ``hit``, in the same undo step: a credential entry's other fields,
// when its method changes (entries.mjs retypeEdits).
export function attachPickers(editor, model, { readOnly = false, onCreate: topCreate, extraEdits = null } = {}) {
  let choices = null; // normalised: {bySource: Map(pattern -> source), rows(source), ...}
  let hits = [];
  const decorations = editor.createDecorationsCollection([]);
  let menu = null; // {widget, node, hit}

  const rowsFor = (source) => {
    if (!choices) return null;
    if (source.startsWith(ENTRIES)) {
      const rows = (choices.entries || {})[source.slice(ENTRIES.length)];
      return Array.isArray(rows) ? rows : null;
    }
    const rows = (choices.values || {})[source];
    return Array.isArray(rows) ? rows : null;
  };
  const sourceOf = (pattern) => {
    const p = choices && (choices.paths || []).find((x) => x.path === pattern && rowsFor(x.source));
    return p ? p.source : null;
  };
  const menusReadOnly = () => readOnly || !!(choices && choices.readOnly);
  const canCreate = (source) =>
    !menusReadOnly() &&
    source.startsWith(FILES) &&
    !!(choices && (choices.create || []).includes(source)) &&
    typeof (choices.onCreate || topCreate) === "function";

  // The chips of the text as it is now: one per scalar at a choice path with a known source.
  const find = () => {
    if (!choices) return [];
    try {
      const patterns = [...new Set((choices.paths || []).map((p) => p.path))];
      return findPaths(model.getValue(), patterns)
        .filter((h) => h.scalar && !h.alias)
        .map((h) => ({ ...h, source: sourceOf(h.pattern) }))
        .filter((h) => h.source);
    } catch {
      return [];
    }
  };
  const rangeOf = (h) => {
    const a = model.getPositionAt(h.start);
    const b = model.getPositionAt(h.end);
    return new monaco.Range(a.lineNumber, a.column, b.lineNumber, b.column);
  };
  const paint = () => {
    hits = find();
    decorations.set(
      hits.map((h) => ({
        range: rangeOf(h),
        options: {
          inlineClassName: h.start < h.end ? "lab-choice" : undefined,
          showIfCollapsed: true,
          stickiness: monaco.editor.TrackedRangeStickiness.NeverGrowsWhenTypingAtEdges,
          after: {
            content: "▾",
            inlineClassName: "lab-choice-caret",
            attachedData: { labChoice: h.path },
            cursorStops: monaco.editor.InjectedTextCursorStops.None,
          },
        },
      })),
    );
    if (menu && !hits.some((h) => h.path === menu.hit.path)) close(false);
  };

  // --- the menu: a content widget under the chip ---------------------------------------
  function close(refocus = true) {
    if (!menu) return;
    editor.removeContentWidget(menu.widget);
    document.removeEventListener("mousedown", menu.outside, true);
    menu = null;
    if (refocus) editor.focus();
  }

  function choose(hit, value) {
    const now = find().find((h) => h.path === hit.path);
    close();
    if (!now || menusReadOnly() || now.value === value) return;
    const text = model.getValue();
    const edit = scalarEdit(text, now, value);
    const more = extraEdits ? extraEdits(text, now, value) : [];
    editor.pushUndoStop();
    editor.executeEdits("lab-picker", [
      { range: rangeOf({ start: edit.start, end: edit.end }), text: edit.text, forceMoveMarkers: true },
      ...more.map((e) => ({ range: rangeOf(e), text: e.text })),
    ]);
    editor.pushUndoStop();
  }

  function open(hit) {
    close(false);
    const rows = rowsFor(hit.source) || [];
    const ro = menusReadOnly();
    const id = `lab-choice-menu-${++menuSeq}`;
    const node = el("div", "lab-choice-menu");
    node.tabIndex = -1;
    // The menu sits inside the editor's DOM: a press here must not reach Monaco, whose own
    // pointer handling would take the pointer (and the click) away from the option.
    for (const type of ["pointerdown", "mousedown"]) node.addEventListener(type, (e) => e.stopPropagation());
    const list = el("div", "lab-choice-list");
    list.id = id;
    list.setAttribute("role", "listbox");
    list.setAttribute("aria-label", `Values for ${hit.path.replace(/\//g, ".")}`);
    if (ro) list.setAttribute("aria-readonly", "true");
    node.append(list);
    const options = [];
    const current = hit.value == null ? null : String(hit.value);
    rows.forEach((r, i) => {
      const opt = el("div", "lab-choice-option");
      opt.id = `${id}-${i}`;
      opt.setAttribute("role", "option");
      const picked = r.value === current;
      opt.setAttribute("aria-selected", picked ? "true" : "false");
      if (ro) opt.setAttribute("aria-disabled", "true");
      opt.append(el("span", "lab-choice-tick", picked ? "✓" : ""), el("span", "lab-choice-value", r.value));
      const hint = [r.description, r.origin].filter(Boolean).join(" · ");
      if (hint) opt.append(el("span", "lab-choice-hint", hint));
      opt.addEventListener("mousedown", (e) => e.preventDefault());
      opt.addEventListener("click", () => !ro && choose(hit, r.value));
      list.append(opt);
      options.push({ node: opt, run: () => !ro && choose(hit, r.value) });
    });
    if (!rows.length) list.append(el("div", "lab-choice-empty", "Nothing to choose from yet"));
    const missing = current != null && current !== "" && !rows.some((r) => r.value === current);
    if (canCreate(hit.source)) {
      const opt = el("div", "lab-choice-option lab-choice-new");
      opt.id = `${id}-new`;
      opt.setAttribute("role", "option");
      opt.setAttribute("aria-selected", "false");
      opt.append(el("span", "lab-choice-tick", "+"), el("span", "lab-choice-value", "Create new…"));
      const startCreate = () => createForm(hit, missing ? current : "");
      opt.addEventListener("mousedown", (e) => e.preventDefault());
      opt.addEventListener("click", startCreate);
      list.append(opt);
      options.push({ node: opt, run: startCreate });
    }
    if (ro) node.append(el("div", "lab-choice-note", "Read-only: the values this field may take"));

    let active = Math.max(0, rows.findIndex((r) => r.value === current));
    const setActive = (i) => {
      if (!options.length) return;
      active = (i + options.length) % options.length;
      options.forEach((o, j) => o.node.classList.toggle("is-active", j === active));
      list.setAttribute("aria-activedescendant", options[active].node.id);
      options[active].node.scrollIntoView({ block: "nearest" });
    };
    list.tabIndex = 0;
    list.addEventListener("keydown", (e) => {
      const keys = { ArrowDown: 1, ArrowUp: -1 };
      if (e.key in keys) setActive(active + keys[e.key]);
      else if (e.key === "Home") setActive(0);
      else if (e.key === "End") setActive(options.length - 1);
      else if ((e.key === "Enter" || e.key === " ") && options[active]) options[active].run();
      else if (e.key === "Escape" || e.key === "Tab") close();
      else return;
      e.preventDefault();
      e.stopPropagation();
    });

    const widget = {
      allowEditorOverflow: true,
      suppressMouseDown: true,
      getId: () => "lab.choice.menu",
      getDomNode: () => node,
      getPosition: () => ({
        position: model.getPositionAt(hit.start),
        preference: [
          monaco.editor.ContentWidgetPositionPreference.BELOW,
          monaco.editor.ContentWidgetPositionPreference.ABOVE,
        ],
      }),
    };
    const outside = (e) => {
      if (menu && !node.contains(e.target)) close(false);
    };
    menu = { widget, node, hit, outside };
    editor.addContentWidget(widget);
    document.addEventListener("mousedown", outside, true);
    setActive(active);
    // After Monaco has finished with the click (or key) that opened the menu, which may hand
    // the focus back to its own input.
    setTimeout(() => menu && menu.node === node && list.focus(), 0);
  }

  // Create new…: the name (prefilled with the field's own value when that file is missing),
  // then the page's onCreate (the scaffold, then the choices again); the new name is chosen.
  function createForm(hit, name) {
    if (!menu) return;
    const { node } = menu;
    node.replaceChildren();
    const form = el("form", "lab-choice-create");
    const id = `lab-choice-name-${menuSeq}`;
    const label = el("label", "lab-choice-label", "Name");
    label.htmlFor = id;
    const input = el("input");
    input.id = id;
    input.type = "text";
    input.required = true;
    input.value = name || "";
    input.autocomplete = "off";
    const go = el("button", "lab-choice-button", "Create");
    go.type = "submit";
    const cancel = el("button", "lab-choice-button", "Cancel");
    cancel.type = "button";
    const said = el("div", "lab-choice-said");
    said.setAttribute("role", "status");
    form.append(label, input, go, cancel, said);
    node.append(form);
    form.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Escape") {
        e.preventDefault();
        close();
      }
    });
    cancel.addEventListener("click", () => close());
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const value = input.value.trim();
      if (!value || go.disabled) return;
      go.disabled = input.disabled = true;
      said.textContent = "Creating…";
      try {
        await (choices.onCreate || topCreate)(hit.source, value);
      } catch (err) {
        go.disabled = input.disabled = false;
        said.textContent = (err && err.message) || "Create failed";
        input.focus();
        return;
      }
      choose(hit, value);
    });
    input.focus();
    input.select();
  }

  // The chip under the position, or the one just before it (the caret sits past the value).
  const hitAt = (position) => {
    const offset = model.getOffsetAt(position);
    return hits.find((h) => offset >= h.start && offset <= h.end) || null;
  };
  // Whether a mouse target is a chip's ▾, and the choice path it carries (if Monaco says).
  const caretOf = (t) => {
    const data = t.detail && t.detail.injectedText && t.detail.injectedText.options.attachedData;
    const onCaret =
      (data && data.labChoice) ||
      (t.element && t.element.classList && t.element.classList.contains("lab-choice-caret"));
    return { onCaret: !!onCaret, data };
  };
  // No hover over a ▾: the schema's hover for the value would cover the menu the ▾ opens.
  // Hovers elsewhere (the field name, the value's text) are untouched.
  let hoverOff = false;
  const setHoverOff = (off) => {
    if (off === hoverOff) return;
    hoverOff = off;
    editor.updateOptions({ hover: { enabled: !off } });
  };
  const moving = editor.onMouseMove((e) => setHoverOff(caretOf(e.target).onCaret));
  const leaving = editor.onMouseLeave(() => setHoverOff(false));
  const mouse = editor.onMouseUp((e) => {
    const t = e.target;
    const { onCaret, data } = caretOf(t);
    if (!onCaret) return;
    const hit =
      (data && hits.find((h) => h.path === data.labChoice)) || (t.position && hitAt(t.position));
    if (hit) open(hit);
  });
  const action = editor.addAction({
    id: "lab.chooseValue",
    label: "Choose a Value",
    keybindings: [monaco.KeyMod.Alt | monaco.KeyCode.Enter],
    contextMenuGroupId: "navigation",
    run: () => {
      const pos = editor.getPosition();
      const hit = pos && hitAt(pos);
      if (hit) open(hit);
    },
  });

  // Completion for the same fields: the values, with their descriptions, replacing the scalar.
  const completion = monaco.languages.registerCompletionItemProvider("yaml", {
    provideCompletionItems(m, position) {
      if (m !== model || !choices) return { suggestions: [] };
      const hit = find().find((h) => {
        const offset = model.getOffsetAt(position);
        return offset >= h.start && offset <= h.end;
      });
      if (!hit) return { suggestions: [] };
      const text = model.getValue();
      const range = rangeOf(hit);
      return {
        suggestions: (rowsFor(hit.source) || []).map((r, i) => {
          const insert = scalarEdit(text, hit, r.value).text;
          const more = extraEdits ? extraEdits(text, hit, r.value) : [];
          return {
            label: { label: r.value, description: r.origin || undefined },
            kind: monaco.languages.CompletionItemKind.Value,
            detail: r.description || undefined,
            insertText: insert,
            filterText: insert,
            sortText: String(i).padStart(4, "0"),
            range,
            additionalTextEdits: more.map((e) => ({ range: rangeOf(e), text: e.text })),
          };
        }),
      };
    },
  });

  const subscription = model.onDidChangeContent(() => paint());

  return {
    // New choices (after the page loads them, and after a Create new): redrawn at once.
    setChoices(next) {
      choices = next || null;
      paint();
    },
    // The node at slash path `path` (or its nearest parent the text has) to the middle of the
    // view, with the cursor on it. False when nothing matches (or the text does not parse).
    revealPath(path) {
      const segs = String(path || "").split("/").filter(Boolean);
      for (let n = segs.length; n > 0; n--) {
        const [hit] = findPaths(model.getValue(), [segs.slice(0, n).join("/")]);
        if (hit) {
          const pos = model.getPositionAt(hit.start);
          editor.revealLineInCenter(pos.lineNumber);
          editor.setPosition(pos);
          editor.focus();
          return true;
        }
      }
      return false;
    },
    dispose() {
      close(false);
      mouse.dispose();
      moving.dispose();
      leaving.dispose();
      setHoverOff(false);
      action.dispose();
      completion.dispose();
      subscription.dispose();
      decorations.clear();
    },
  };
}
