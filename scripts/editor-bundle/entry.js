// Bundles Monaco + monaco-yaml into window.LabEditor: the lab file page's editor, and the
// lab page's rebuild preview (a diff).
import * as monaco from "monaco-editor/esm/vs/editor/edcore.main.js";
import "monaco-editor/esm/vs/basic-languages/yaml/yaml.contribution.js";
import { configureMonacoYaml } from "monaco-yaml";
import { LineCounter, isAlias, isMap, isScalar, isSeq, parseDocument } from "yaml";
import { completionsAt, entryTemplates, retypeEdits } from "./entries.mjs";
import { findPaths, walkPaths } from "./paths.mjs";
import { attachPickers } from "./pickers.js";
import "./lab-editor.css";

// Workers load from the studio's own /static/ URL: the directory this script came from,
// or the `workerBase` passed to create(). Never from a CDN.
const scriptDir = (() => {
  const src = document.currentScript && document.currentScript.src;
  return src ? src.slice(0, src.lastIndexOf("/") + 1) : "";
})();
let workerBase = scriptDir; // "" when loaded as a module/async: then create() needs workerBase
self.MonacoEnvironment = {
  getWorker(_id, label) {
    if (!workerBase) {
      throw new Error(
        "LabEditor: cannot tell where the workers live (no document.currentScript); " +
          "pass workerBase to LabEditor.create()",
      );
    }
    const base = workerBase.endsWith("/") ? workerBase : `${workerBase}/`;
    const file = label === "yaml" ? "yaml.worker.js" : "editor.worker.js";
    return new Worker(new URL(base + file, document.baseURI).href);
  },
};

// Every value whose path matches a pointer pattern such as "credentials/*/password", where "*"
// matches any one map key or list index (paths.mjs walkPaths, the walk findPaths makes too).
//
// Fail closed: a secret that is a block or multi-line scalar is masked on every line (one
// decoration per line segment, all revealed together); a secret that is a map or list masks
// every scalar below it; a secret that is an alias masks the alias token and the anchored
// scalar it points to. Unlike findPaths, a text with parse errors is still masked as far as
// it parses: a half-typed file must not show its passwords.
//
// The masking is CSS only (-webkit-text-security): copy/paste and anything reading the editor
// text still get the plaintext. A scalar that holds a secret but sits at a non-matching path
// (for example the anchor of an alias at a secret path, when the anchor is a map value
// elsewhere) is masked here only through the alias route above, not by value.
function findSecrets(text, patterns) {
  if (!patterns.length) return [];
  const lines = new LineCounter();
  const doc = parseDocument(text, { lineCounter: lines });
  const found = [];
  const maskScalar = (node, key) => {
    if (!node.range || node.value === null || node.value === "") return;
    const a = lines.linePos(node.range[0]);
    const b = lines.linePos(node.range[1]);
    for (let line = a.line; line <= b.line; line++) {
      const startCol = line === a.line ? a.col : 1;
      const endCol = line === b.line ? b.col : model_max_col(text, line);
      if (endCol > startCol) {
        found.push({ key, range: new monaco.Range(line, startCol, line, endCol) });
      }
    }
  };
  const maskAll = (node, key) => {
    if (isMap(node)) {
      node.items.forEach((pair) => maskAll(pair.value, key));
    } else if (isSeq(node)) {
      node.items.forEach((item) => maskAll(item, key));
    } else if (isAlias(node)) {
      maskAlias(node, key);
    } else if (isScalar(node)) {
      maskScalar(node, key);
    }
  };
  const maskAlias = (node, key) => {
    if (node.range) {
      const a = lines.linePos(node.range[0]);
      const b = lines.linePos(node.range[1]);
      found.push({ key, range: new monaco.Range(a.line, a.col, b.line, b.col) });
    }
    const target = node.resolve(doc);
    if (isScalar(target)) maskScalar(target, key);
  };
  walkPaths(doc, patterns, (node, path) => maskAll(node, path.join("/")), { descend: false });
  return found;
}

// 1-based max column of a line of `text` (the column just past its last character).
function model_max_col(text, line) {
  return (text.split(/\r\n|\r|\n/)[line - 1] || "").length + 1;
}

// The editor's theme follows the page's (<html data-theme>, light or dark). Its colours are
// the page's own tokens (static/tokens.css), read when the theme is set, so the bundle holds
// no colour of its own: Monaco's vs or vs-dark, with the editor's surface, text, gutter,
// selection and the YAML tokens' colours replaced. Each token is resolved through a probe
// element, so any CSS colour (hex, color-mix) reaches Monaco as the #rrggbb[aa] it expects.
const THEME_COLOURS = {
  "editor.background": "--surface-raised",
  "editorGutter.background": "--surface-raised",
  "editor.foreground": "--text",
  "editorLineNumber.foreground": "--text-muted",
  "editorLineNumber.activeForeground": "--text",
  "editor.lineHighlightBorder": "--border",
  "editorWidget.border": "--border",
  "editorIndentGuide.background1": "--border",
  "editor.selectionBackground": "--selection",
  "editor.inactiveSelectionBackground": "--selection",
};
// Monaco's YAML tokens (basic-languages/yaml) onto the file viewer's --tok-* palette.
const TOKEN_COLOURS = {
  type: "--tok-key",
  string: "--tok-string",
  number: "--tok-number",
  keyword: "--tok-literal",
  comment: "--tok-comment",
  tag: "--tok-type",
  namespace: "--tok-name",
};

function cssColour(probe, name) {
  probe.style.color = `var(${name})`;
  const value = getComputedStyle(probe).color;
  const rgb = value.match(/^rgba?\(([^)]+)\)$/);
  const srgb = value.match(/^color\(srgb ([^)]+)\)$/);
  let parts;
  if (rgb) {
    parts = rgb[1].split(/[\s,/]+/).filter(Boolean).map(Number);
    if (parts.length > 3) parts[3] = Math.round(parts[3] * 255);
  } else if (srgb) {
    parts = srgb[1].split(/[\s/]+/).filter(Boolean).map((v) => Math.round(Number(v) * 255));
  } else {
    return null;
  }
  if (parts.length > 3 && parts[3] === 255) parts.length = 3;
  return `#${parts.map((n) => Math.max(0, Math.min(255, n)).toString(16).padStart(2, "0")).join("")}`;
}

// Defines the theme for ``name`` ("dark", else light) from the page's tokens as they are
// now, and returns its Monaco name.
function defineTheme(name) {
  const dark = name === "dark";
  const probe = document.createElement("span");
  probe.hidden = true;
  document.body.append(probe);
  const colors = {};
  for (const [key, token] of Object.entries(THEME_COLOURS)) {
    const value = cssColour(probe, token);
    if (value) colors[key] = value;
  }
  const rules = [];
  for (const [token, cssName] of Object.entries(TOKEN_COLOURS)) {
    const value = cssColour(probe, cssName);
    if (value) rules.push({ token, foreground: value.slice(1) });
  }
  probe.remove();
  const id = dark ? "fabricgym-dark" : "fabricgym-light";
  monaco.editor.defineTheme(id, { base: dark ? "vs-dark" : "vs", inherit: true, rules, colors });
  return id;
}

// Repaints every editor on the page in ``name``'s theme (Monaco's theme is global).
function setTheme(name) {
  monaco.editor.setTheme(defineTheme(name));
}

const SEVERITY = {
  error: monaco.MarkerSeverity.Error,
  warning: monaco.MarkerSeverity.Warning,
  info: monaco.MarkerSeverity.Info,
};

function create(el, opts = {}) {
  const {
    value = "",
    schemaUri,
    schema,
    readOnly = false,
    secrets = [],
    choices = null,
    onCreate,
    onChange,
    workerBase: wb,
    theme = "light",
  } = opts;
  if (wb) workerBase = wb;

  const uri = monaco.Uri.parse(`inmemory://lab/${Math.random().toString(36).slice(2)}.yaml`);
  const model = monaco.editor.createModel(value, "yaml", uri);
  const editor = monaco.editor.create(el, {
    model,
    readOnly,
    theme: defineTheme(theme),
    automaticLayout: true,
    minimap: { enabled: false },
    scrollBeyondLastLine: false,
    tabSize: 2,
    // Only schema-aware suggestions (monaco-yaml, entries.mjs, pickers.js): words from the
    // file (a modeline's "yaml", "schema", "json") are no help in a schema-checked file.
    wordBasedSuggestions: "off",
    // Suggestion details, hovers and the like are drawn position: fixed, so they can spill
    // past the editor's box rather than be clipped by it at its edges.
    fixedOverflowWidgets: true,
  });

  // monaco-yaml is configured per page, not per editor: a second create() with a schema
  // replaces the first editor's schema. The lab file page has exactly one editor.
  let yaml = null;
  if (schema) {
    yaml = configureMonacoYaml(monaco, {
      enableSchemaRequest: false,
      validate: true,
      completion: true,
      hover: true,
      schemas: [{ uri: schemaUri || "inmemory://lab/schema.json", fileMatch: ["*"], schema }],
    });
  }

  // Secret values: dots by default; a click reveals that one value (keyed by its path so it
  // stays revealed while the text shifts around it).
  const revealed = new Set();
  let revealEverything = false;
  let secretSpans = [];
  let decorations = editor.createDecorationsCollection([]);
  const paint = () => {
    secretSpans = findSecrets(model.getValue(), secrets);
    decorations.set(
      secretSpans.map((s) => ({
        range: s.range,
        options: {
          inlineClassName:
            revealEverything || revealed.has(s.key) ? "lab-secret-shown" : "lab-secret-hidden",
        },
      })),
    );
  };
  paint();
  editor.onMouseDown((e) => {
    if (!e.target.position) return;
    const hit = secretSpans.find((s) => s.range.containsPosition(e.target.position));
    if (hit) {
      revealed.add(hit.key);
      paint();
    }
  });
  editor.onDidChangeModelContent(() => {
    paint();
    if (onChange) onChange(model.getValue());
  });

  // Completion in a map of named entries whose kind a fixed field picks (entries.mjs): the
  // credential store's logins, under which yaml-language-server offers no new entry. New
  // entries of each kind, and the fixed field's choices in an entry without one. Each edit
  // carries its full indentation, so Monaco's own re-indenting is off (KeepWhitespace).
  const templates = schema && !readOnly ? entryTemplates(schema) : [];
  const toRange = (start, end) => {
    const a = model.getPositionAt(start);
    const b = model.getPositionAt(end);
    return new monaco.Range(a.lineNumber, a.column, b.lineNumber, b.column);
  };
  const KINDS = {
    entry: monaco.languages.CompletionItemKind.Snippet,
    field: monaco.languages.CompletionItemKind.Property,
  };
  const { InsertAsSnippet, KeepWhitespace } = monaco.languages.CompletionItemInsertTextRule;
  const entries = templates.length
    ? monaco.languages.registerCompletionItemProvider("yaml", {
        provideCompletionItems(m, position) {
          if (m !== model) return { suggestions: [] };
          const text = model.getValue();
          const offset = model.getOffsetAt(position);
          return {
            suggestions: completionsAt(text, offset, templates).map((s, i) => ({
              label: { label: s.label, description: s.kind === "field" ? undefined : s.detail },
              kind: KINDS[s.kind],
              detail: s.detail || undefined,
              documentation: s.documentation || undefined,
              insertText: s.insert,
              insertTextRules: s.snippet ? InsertAsSnippet | KeepWhitespace : KeepWhitespace,
              // A field is narrowed by what is typed; a new entry is not (what is typed
              // is its name), so what is typed leads its filter text and always matches.
              filterText: s.kind === "entry" ? text.slice(s.start, offset) + s.label : s.label,
              sortText: `!${String(i).padStart(3, "0")}`,
              range: toRange(s.start, s.end),
              // A flow map's braces, removed as the entry goes in: " {}", or " {" and its `}`.
              additionalTextEdits: [].concat(s.clear || []).map((r) => ({ range: toRange(r.start, r.end), text: "" })),
            })),
          };
        },
      })
    : null;

  // The choice fields' chips, menus and completion (pickers.js). ``choices`` may come now or
  // later through setChoices (the page loads them after it is drawn).
  // Choosing a credential entry's method also gives it that kind's fields (retypeEdits).
  const pickers = attachPickers(editor, model, {
    readOnly,
    onCreate,
    extraEdits: templates.length ? (text, hit, value) => retypeEdits(text, hit.path, value, templates) : null,
  });
  if (choices) pickers.setChoices(choices);

  return {
    getValue: () => model.getValue(),
    setValue: (text) => model.setValue(text),
    // issues: [{line, column?, endLine?, endColumn?, message, severity?: error|warning|info}]
    setMarkers(issues) {
      monaco.editor.setModelMarkers(
        model,
        "fabricgym",
        (issues || []).map((i) => ({
          startLineNumber: i.line || 1,
          startColumn: i.column || 1,
          endLineNumber: i.endLine || i.line || 1,
          endColumn: i.endColumn || model.getLineMaxColumn(i.endLine || i.line || 1),
          message: i.message,
          severity: SEVERITY[i.severity] || monaco.MarkerSeverity.Error,
        })),
      );
    },
    // Scrolls ``line`` to the middle, puts the cursor there and focuses the editor.
    revealLine(line, column = 1) {
      editor.revealLineInCenter(line);
      editor.setPosition({ lineNumber: line, column });
      editor.focus();
    },
    // revealAll(true) shows every secret; revealAll(false) hides them all again.
    revealAll(show = true) {
      revealEverything = !!show;
      if (!show) revealed.clear();
      paint();
    },
    // choices: {paths, values, entries, create, readOnly, onCreate?} (pickers.js), or null.
    setChoices: (next) => pickers.setChoices(next),
    // Scrolls to the field at slash path ``path`` (or its nearest parent there is).
    revealPath: (path) => pickers.revealPath(path),
    dispose() {
      pickers.dispose();
      if (entries) entries.dispose();
      if (yaml) yaml.dispose();
      editor.dispose();
      model.dispose();
    },
  };
}

// A read-only diff of two whole YAML texts:
// ``original`` (the file on disk) against ``modified`` (the file a rebuild would write), with
// additions, removals and changed lines highlighted and every unchanged line kept in view.
// Drawn inline, one column: the preview's dialog is 880 px wide, under the width at which
// Monaco would draw two columns side by side anyway. The diff is computed in the editor
// worker, so ``workerBase`` is needed as for create().
function createDiff(el, opts = {}) {
  const { original = "", modified = "", theme = "light", workerBase: wb } = opts;
  if (wb) workerBase = wb;
  const id = Math.random().toString(36).slice(2);
  const left = monaco.editor.createModel(original, "yaml", monaco.Uri.parse(`inmemory://lab/${id}-disk.yaml`));
  const right = monaco.editor.createModel(modified, "yaml", monaco.Uri.parse(`inmemory://lab/${id}-rebuilt.yaml`));
  const diff = monaco.editor.createDiffEditor(el, {
    theme: defineTheme(theme),
    readOnly: true,
    originalEditable: false,
    automaticLayout: true,
    renderSideBySide: false,
    hideUnchangedRegions: { enabled: false },
    minimap: { enabled: false },
    scrollBeyondLastLine: false,
    fixedOverflowWidgets: true,
  });
  diff.setModel({ original: left, modified: right });
  return {
    setTheme,
    dispose() {
      diff.dispose();
      left.dispose();
      right.dispose();
    },
  };
}

window.LabEditor = { create, createDiff, setTheme, findPaths };
