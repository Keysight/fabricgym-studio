// New entries for maps of named entries, from the file's JSON schema. yaml-language-server
// (monaco-yaml) completes nothing under a key the user names (a schema's
// additionalProperties), so a credential store, whose every login is such a key, got no help
// at all. This finds those maps whose entries are one of several kinds chosen by a fixed
// field (credentials: `method`), and offers each kind as a whole entry: a name to type, the
// fixed field, and the kind's required fields. Plain functions over text and schema, so
// `node --test` runs them (entries.test.mjs); entry.js registers the completion.

import { isMap, isScalar, parseDocument } from "yaml";

// The schema node `node` stands for, following a local "#/..." $ref (core's schemas use
// "$defs"; "definitions" works too).
function deref(root, node) {
  let seen = 0;
  while (node && typeof node.$ref === "string" && node.$ref.startsWith("#/") && seen++ < 32) {
    node = node.$ref
      .slice(2)
      .split("/")
      .reduce((n, seg) => (n == null ? n : n[seg.replace(/~1/g, "/").replace(/~0/g, "~")]), root);
  }
  return node || null;
}

// The field every branch fixes with a `const`, and each branch's value for it; null when the
// branches do not share one.
function fixedField(branches) {
  const names = Object.entries(branches[0].properties || {})
    .filter(([, p]) => p && p.const !== undefined)
    .map(([name]) => name);
  const field = names.find((name) =>
    branches.every((b) => b.properties && b.properties[name] && b.properties[name].const !== undefined),
  );
  return field || null;
}

// The YAML text of a fixed value, plain when YAML reads it back as itself, else quoted.
function scalar(value) {
  return typeof value === "string" && /^[A-Za-z_][A-Za-z0-9_.-]*$/.test(value) ? value : JSON.stringify(value);
}

// The YAML text of a key the user typed: plain when YAML reads it back as itself (and not as
// YAML 1.1's yes/no/on/off, which core's reader would), else double-quoted.
function key(name) {
  return /^[A-Za-z_][A-Za-z0-9_.-]*$/.test(name) && !/^(y|n|yes|no|on|off|true|false|null)$/i.test(name)
    ? name
    : JSON.stringify(name);
}

// The Monaco snippet for `item` (one kind of `map`'s entries): the entry's name, the fixed
// field, then each required field as a tab stop. With no `name` typed yet, the name is the
// first stop; with one, it is kept and the first stop is the first field. Lines after the
// first are indented two spaces; Monaco adds the line's own indentation when it inserts.
export function entrySnippet(map, item, name) {
  let stop = 1;
  const first = name ? `${key(name).replace(/[$}\\]/g, "\\$&")}:` : `\${${stop++}:${map.placeholder}}:`;
  const lines = [first, `  ${map.field}: ${scalar(item.value)}`];
  for (const field of item.fields) lines.push(`  ${field}: $${stop++}`);
  // The last stop is a line of its own at the fields' indent: Tab after the last field, or
  // typing on, starts the next field there, not on that field's line (`key_path: x
  // passphrase: y` does not parse). Left unused, it is only whitespace.
  return `${lines.join("\n")}\n  $0`;
}

// Every map of named entries in `schema` whose entries are one of several kinds chosen by a
// fixed field: [{path, field, items: [{value, title, summary, description, fields, properties},
// ...], store}], where `store` (a top-level map only) is what a whole new file starts with:
// {title, summary, fileKind}, `fileKind` the schema's fixed `file_kind`, if it has one.
// `path` is the map's key path; "*" stands for a key the user names on the way.
export function entryTemplates(schema) {
  if (!schema || typeof schema !== "object") return [];
  const found = [];
  const visit = (node, path, depth) => {
    node = deref(schema, node);
    if (!node || typeof node !== "object" || depth > 16) return;
    const entry = deref(schema, node.additionalProperties);
    const options = entry && (entry.oneOf || entry.anyOf);
    if (Array.isArray(options) && options.length) {
      const branches = options.map((b) => deref(schema, b));
      const field = branches.every((b) => b && b.properties) ? fixedField(branches) : null;
      if (field) {
        const fileKind = schema.properties && schema.properties.file_kind && schema.properties.file_kind.const;
        // The entry's name placeholder: the map's one entry, credentials -> credential-name.
        // Not "name": `name:` read as a field label, and a name typed after its colon broke
        // the entry.
        const last = [...path].reverse().find((seg) => seg !== "*") || "entry";
        found.push({
          path,
          field,
          placeholder: `${last.replace(/s$/, "")}-name`,
          store:
            path.length === 1
              ? {
                  title: String(schema.title || path[0])
                    .replace(/([a-z])([A-Z])/g, "$1 $2")
                    .toLowerCase(),
                  summary: String(schema.description || "").split(/(?<=\.)\s/)[0],
                  fileKind: fileKind === undefined ? null : fileKind,
                }
              : null,
          items: branches.map((b) => ({
            value: b.properties[field].const,
            title: b.title || String(b.properties[field].const),
            summary: (b.description || "").split("\n")[0].trim(),
            description: b.description || "",
            // `required`'s order is the model's; the page may send the schema with sorted keys.
            fields: (b.required || []).filter((name) => name !== field && b.properties[name]),
            // Every field of the kind and its description: offered inside an entry where
            // monaco-yaml cannot (under a `{}` that no longer parses).
            properties: Object.fromEntries(
              Object.entries(b.properties).map(([name, prop]) => [name, (deref(schema, prop) || {}).description || ""]),
            ),
          })),
        });
      }
    }
    for (const [key, child] of Object.entries(node.properties || {})) visit(child, [...path, key], depth + 1);
    if (entry && entry.properties) visit(entry, [...path, "*"], depth + 1);
  };
  visit(schema, [], 0);
  return found;
}

const KEY_LINE = /^( *)([^\s#'"\-?:][^#]*?):(?:[ \t]+(.*?))?[ \t]*(?:#.*)?$/;

// Where a new entry would go at `offset` in `text`, or null: the cursor is on a line holding
// only indentation and a key being typed, nothing after it, below a block map that is one of
// `templates`' maps. {template, start, end, clear, pad}: [start, end) is the typed key, to be
// replaced; `clear` is the " {}" of a parent written as an empty flow map
// (`credentials: {}`), to be removed, else null. The editor does not indent the line after
// an empty map, so a cursor not indented past one is taken to be in it: `pad` is the
// indentation every inserted line then needs, else "". Read from indentation, as a
// half-typed file need not parse.
export function entryContext(text, offset, templates) {
  if (!templates || !templates.length) return null;
  const lineStart = lineStartAt(text, offset);
  const lineEnd = text.indexOf("\n", offset) === -1 ? text.length : text.indexOf("\n", offset);
  const before = text.slice(lineStart, offset);
  if (text.slice(offset, lineEnd).trim()) return null;
  const typed = before.match(/^( *)([A-Za-z0-9_.-]*)$/);
  if (!typed) return null;
  const indent = typed[1].length;
  const at = (inner, pad) => {
    const found = mapAt(text, lineStart, inner, templates);
    return found && { ...found, start: lineStart + indent, end: offset, pad };
  };
  // The editor keeps the line above's indent on Enter, so right under an empty map of entries
  // (`credentials:` as `credentials init` writes it, or `credentials: {}`) the cursor is not
  // indented into it: taken to be in it when it is one, padded to its entries' indent.
  const above = previousLine(text, lineStart);
  if (above) {
    const m = above.line.match(KEY_LINE);
    const lead = above.line.match(/^ */)[0].length;
    const empty = !m ? false : !m[3] || m[3] === "{}" || (m[3] === "{" && flowClose(text, lineStart));
    if (empty && indent <= lead) {
      const inside = at(lead + 2, " ".repeat(lead + 2 - indent));
      if (inside) return inside;
    }
  }
  return at(indent, "");
}

// The map of `templates` that a key indented `indent` on the line at `lineStart` joins:
// {template, clear}, or null. `clear` is the " {}" of the map's own line when it is written as
// an empty flow map, to be removed as an entry goes under it.
function mapAt(text, lineStart, indent, templates) {
  const path = [];
  let clear = null;
  let end = lineStart - 1;
  while (end > 0 && indent > 0) {
    const start = text.lastIndexOf("\n", end - 1) + 1;
    const line = text.slice(start, end);
    end = start - 1;
    if (!line.trim() || /^\s*#/.test(line)) continue;
    const lead = line.match(/^ */)[0].length;
    if (lead >= indent) continue; // a sibling, or a line inside one
    if (/^\s*-(\s|$)/.test(line)) return null; // a list: not handled
    const m = line.match(KEY_LINE);
    if (!m) return null;
    const value = m[3] || "";
    if (!path.length) {
      // The map the new key joins: written as a block (no value), as the empty `{}`, or as a
      // flow map opened here and closed on a later line with nothing in it but the cursor's
      // line (`credentials: {`, Enter, `}`). Either flow form's braces go as an entry goes in:
      // `clear` is then the " {}", or the " {" and the closing `}` line (two ranges).
      if (value === "{}") {
        const brace = start + line.indexOf("{}", m[1].length + m[2].length + 1);
        clear = { start: brace - 1, end: brace + 2 };
      } else if (value === "{") {
        const close = flowClose(text, lineStart);
        if (!close || text.slice(start + line.length + 1, lineStart).trim()) return null;
        const brace = start + line.indexOf("{", m[1].length + m[2].length + 1);
        clear = [{ start: text[brace - 1] === " " ? brace - 1 : brace, end: brace + 1 }, close];
      } else if (value) {
        return null;
      }
    } else if (value) {
      return null;
    }
    path.unshift(m[2].trim());
    indent = lead;
  }
  if (indent > 0 || !path.length) return null;
  const template = templates.find(
    (t) => t.path.length === path.length && t.path.every((seg, i) => seg === "*" || seg === path[i]),
  );
  return template ? { template, clear } : null;
}

// The closing `}` of a flow map opened above, when the next line after the one starting at
// `lineStart` with anything on it is that `}` alone: the range that removes that line with
// the line break after it (or the brace alone, on the last line), so it never touches the
// cursor's line, where the entry goes; else null.
function flowClose(text, lineStart) {
  let start = text.indexOf("\n", lineStart);
  while (start !== -1) {
    start += 1;
    const end = text.indexOf("\n", start) === -1 ? text.length : text.indexOf("\n", start);
    const line = text.slice(start, end);
    if (line.trim()) return /^\s*\}\s*$/.test(line) ? { start, end: end < text.length ? end + 1 : end } : null;
    start = end < text.length ? end : -1;
  }
  return null;
}

// The nearest line above the line starting at `lineStart` with something on it other than a
// comment: {line}, or null.
function previousLine(text, lineStart) {
  let end = lineStart - 1;
  while (end > 0) {
    const start = text.lastIndexOf("\n", end - 1) + 1;
    const line = text.slice(start, end);
    if (line.trim() && !/^\s*#/.test(line)) return { line };
    end = start - 1;
  }
  return null;
}

// The keys above the line starting at `lineStart` whose block holds a line indented `indent`,
// outermost first: [{key, value, lead, start}], `start` the key line's offset. Null when a
// line on the way is a list item or not a key.
function parentsOf(text, lineStart, indent) {
  const chain = [];
  let end = lineStart - 1;
  while (end > 0 && indent > 0) {
    const start = text.lastIndexOf("\n", end - 1) + 1;
    const line = text.slice(start, end);
    end = start - 1;
    if (!line.trim() || /^\s*#/.test(line)) continue;
    const lead = line.match(/^ */)[0].length;
    if (lead >= indent) continue;
    if (/^\s*-(\s|$)/.test(line)) return null;
    const m = line.match(KEY_LINE);
    if (!m) return null;
    chain.unshift({ key: m[2].trim(), value: m[3] || "", lead, start });
    indent = lead;
  }
  return indent > 0 ? null : chain;
}

// The entry whose block a line indented `indent` at `lineStart` is in: {template, entry},
// where `entry` is the entry's key line (parentsOf's shape), or null.
function entryAt(text, lineStart, indent, templates) {
  const chain = parentsOf(text, lineStart, indent);
  if (!chain || !chain.length) return null;
  const path = chain.map((c) => c.key);
  const entry = chain[chain.length - 1];
  if (entry.value) return null;
  const template = templates.find(
    (t) =>
      t.path.length === path.length - 1 &&
      t.path.every((seg, i) => seg === "*" || seg === path[i]),
  );
  if (!template) return null;
  // The map written as the flow `{}` with entries indented below it: that does not parse, so
  // a suggestion here also drops the `{}`.
  const map = chain[chain.length - 2];
  let clear = null;
  if (map.value === "{}") {
    const brace = text.indexOf("{}", map.start + map.lead + map.key.length + 1);
    clear = { start: text[brace - 1] === " " ? brace - 1 : brace, end: brace + 2 };
  } else if (map.value === "{") {
    // Opened here and closed on a later line: both braces go, when the entry is all there is
    // between them (its own line, then the cursor's); otherwise the flow map is left alone.
    const close = flowClose(text, lineStart);
    const between = text.slice(text.indexOf("\n", map.start) + 1, entry.start);
    const after = text.slice(text.indexOf("\n", entry.start) + 1, lineStart);
    if (close && !between.trim() && !after.trim()) {
      const brace = text.indexOf("{", map.start + map.lead + map.key.length + 1);
      clear = [{ start: text[brace - 1] === " " ? brace - 1 : brace, end: brace + 1 }, close];
    }
  }
  return { template, entry, clear };
}

// The offset at which the line holding `offset` starts. (lastIndexOf with a negative start
// still looks at offset 0, so a cursor at the very start of "\n..." needs the guard.)
function lineStartAt(text, offset) {
  return offset > 0 ? text.lastIndexOf("\n", offset - 1) + 1 : 0;
}

// The top-level keys of `text`, the line starting at `lineStart` (the cursor's) aside.
function topKeys(text, lineStart) {
  const lineEnd = text.indexOf("\n", lineStart) === -1 ? text.length : text.indexOf("\n", lineStart);
  const rest = text.slice(0, lineStart) + text.slice(lineEnd);
  const keys = new Set();
  for (const line of rest.split("\n")) {
    const m = line.match(/^([A-Za-z_][A-Za-z0-9_.-]*):(\s|$)/);
    if (m) keys.add(m[1]);
  }
  return keys;
}

// The keys an entry already has, with their values: a Map of key to value.
function keysOf(text, entry) {
  const keys = new Map();
  let start = text.indexOf("\n", entry.start);
  while (start !== -1 && start < text.length) {
    start += 1;
    const end = text.indexOf("\n", start) === -1 ? text.length : text.indexOf("\n", start);
    const line = text.slice(start, end);
    if (line.trim() && !/^\s*#/.test(line)) {
      if (line.match(/^ */)[0].length <= entry.lead) break;
      const m = line.match(KEY_LINE);
      if (m) keys.set(m[2].trim(), (m[3] || "").replace(/^["']|["']$/g, ""));
    }
    start = end < text.length ? end : -1;
  }
  return keys;
}

// Each kind of `template` as a new entry replacing [start, end), every line indented `indent`
// (spaces): the edit is the whole text, Monaco's own indenting turned off.
function newEntries(template, start, end, indent, name, clear) {
  return template.items.map((item) => ({
    kind: "entry",
    label: `New entry: ${template.field} ${item.value}`,
    detail: item.summary,
    documentation: item.description,
    insert: indent + entrySnippet(template, item, name).replace(/\n/g, `\n${indent}`),
    snippet: true,
    start,
    end,
    clear,
  }));
}

// What the editor offers at `offset` in `text`, in a map of entries `templates` describes:
// [{kind, label, detail, documentation, insert, snippet, start, end, clear}], where the edit
// replaces [start, end) with `insert` (a Monaco snippet when `snippet`), and `clear`, when
// set, is a range to delete too. Kinds:
//   "entry": a new entry of each kind, at the map's indent: on a new line under the map, and
//            on a new line inside an entry (Enter after its last field lands there);
//   "field": inside an entry with no kind chosen yet, the fixed field's choices.
// Once inside an entry, monaco-yaml completes the fixed field's values and, once it is set,
// the kind's fields itself (seen in the editor), so those are not offered here twice.
export function completionsAt(text, offset, templates) {
  if (!templates || !templates.length) return [];
  const lineStart = lineStartAt(text, offset);
  const lineEnd = text.indexOf("\n", offset) === -1 ? text.length : text.indexOf("\n", offset);
  if (text.slice(offset, lineEnd).trim()) return [];
  const before = text.slice(lineStart, offset);

  const typed = before.match(/^( *)([A-Za-z0-9_.-]*)$/);
  if (!typed) return [];
  // A file without the map yet (blank, or only `file_kind` and comments such as the schema
  // modeline): the whole store, at the start of a line. `file_kind` is written only when the
  // file lacks it. The fixed field (`method`) is left empty for the user to fill: a letter or
  // Ctrl+Space there lists its values (monaco-yaml offers them inside an entry). Its last
  // stop is the entry's next line, at its fields' indent (see entrySnippet).
  if (!typed[1]) {
    const keys = topKeys(text, lineStart);
    const stores = templates
      .filter((t) => t.store && !keys.has(t.path[0]))
      .map((t) => ({
        kind: "store",
        label: `New ${t.store.title}`,
        detail: t.store.summary,
        documentation: "",
        insert: [
          ...(t.store.fileKind === null || keys.has("file_kind") ? [] : [`file_kind: ${scalar(t.store.fileKind)}`]),
          `${t.path[0]}:`,
          `  # Each entry: <name>: with nothing after the colon, then its ${t.field} and fields below it.`,
          `  \${1:${t.placeholder}}:`,
          `    ${t.field}: $2`,
          "    $0",
        ].join("\n"),
        snippet: true,
        start: lineStart,
        end: offset,
        clear: null,
      }));
    if (stores.length) return stores;
  }
  const ctx = entryContext(text, offset, templates);
  if (ctx) {
    const indent = typed[1] + ctx.pad;
    return newEntries(ctx.template, lineStart, offset, indent, typed[2], ctx.clear);
  }
  const hit = entryAt(text, lineStart, typed[1].length, templates);
  if (!hit) return [];
  const { template, entry, clear } = hit;
  const has = keysOf(text, entry);
  const start = lineStart + typed[1].length;
  const out = [];
  if (!has.has(template.field)) {
    for (const item of template.items) {
      const line = `${template.field}: ${scalar(item.value)}`;
      out.push({
        kind: "field",
        label: line,
        detail: item.summary,
        documentation: item.description,
        insert: line,
        snippet: false,
        start,
        end: offset,
        clear,
      });
    }
  } else if (clear) {
    // Under `{}` the file does not parse, so monaco-yaml offers no field: the kind's fields
    // are offered here (required first), and taking one drops the `{}`.
    const chosen = template.items.find((item) => String(item.value) === has.get(template.field));
    if (chosen) {
      const optional = Object.keys(chosen.properties).filter(
        (name) => name !== template.field && !chosen.fields.includes(name),
      );
      for (const name of [...chosen.fields, ...optional]) {
        if (has.has(name)) continue;
        const description = chosen.properties[name] || "";
        out.push({
          kind: "field",
          label: name,
          detail: description.split("\n")[0],
          documentation: description,
          insert: `${name}: $0`,
          snippet: true,
          start,
          end: offset,
          clear,
        });
      }
    }
  }
  // Enter after an entry's last field lands here: a new entry, back at the entries' indent.
  out.push(...newEntries(template, lineStart, offset, " ".repeat(entry.lead), "", clear));
  return out;
}

// The edits that give an entry the fields of the kind `value` picks, when the picker changes
// its fixed field at `path` (credentials/<name>/method): every blank field the new kind lacks
// goes, the new kind's required fields it lacks are added blank after its last field, at its
// fields' indent, and a field with a value stays (the schema check flags one the kind lacks:
// deleting it would lose what was typed). [{start, end, text}], the fixed field's own value
// aside (the picker's edit); [] when `path` is no map of entries' fixed field, `value` no kind,
// the entry a flow map, or the text does not parse.
export function retypeEdits(text, path, value, templates) {
  const segs = String(path).split("/");
  const template = (templates || []).find(
    (t) =>
      segs.length === t.path.length + 2 &&
      segs[segs.length - 1] === t.field &&
      t.path.every((seg, i) => seg === "*" || seg === segs[i]),
  );
  const item = template && template.items.find((i) => String(i.value) === String(value));
  if (!item) return [];
  let doc;
  try {
    doc = parseDocument(text);
  } catch {
    return [];
  }
  if (doc.errors.length) return [];
  const entry = doc.getIn(segs.slice(0, -1), true);
  if (!isMap(entry) || entry.flow || !entry.items.length) return [];
  const kindHas = (name) => Object.prototype.hasOwnProperty.call(item.properties, name);
  const lineEndOf = (at) => (text.indexOf("\n", at) === -1 ? text.length : text.indexOf("\n", at));
  const edits = [];
  const gone = []; // the lines to remove: [start, end) without their line breaks
  const has = new Set();
  let indent = null;
  let lastEnd = 0;
  for (const pair of entry.items) {
    if (!isScalar(pair.key) || !pair.key.range) return [];
    const key = String(pair.key.value);
    has.add(key);
    const start = lineStartAt(text, pair.key.range[0]);
    if (indent === null) indent = text.slice(start, pair.key.range[0]);
    // A block scalar's range runs through its last line break: its last character is the
    // one before that.
    const last = pair.value && pair.value.range ? Math.max(pair.key.range[1], pair.value.range[1] - 1) : pair.key.range[1];
    const end = lineEndOf(last);
    lastEnd = end;
    const blank = pair.value == null || (isScalar(pair.value) && (pair.value.value === null || pair.value.value === ""));
    if (key !== template.field && blank && !kindHas(key)) gone.push([start, end]);
  }
  // Consecutive lines go as one range, so no two ranges touch. A range takes the line break
  // after it, or, at the end of a file with no final newline, the one before it: either way
  // no blank line is left behind.
  for (const [start, end] of gone) {
    const prev = edits[edits.length - 1];
    if (prev && prev.end === start) prev.end = end + 1 <= text.length ? end + 1 : end;
    else edits.push({ start, end: end < text.length ? end + 1 : end, text: "" });
  }
  for (const e of edits) {
    if (e.end === text.length && text[e.end - 1] !== "\n" && e.start > 0) e.start -= 1;
  }
  const missing = item.fields.filter((name) => !has.has(name));
  if (missing.length) {
    const lines = missing.map((name) => `${indent}${name}:`).join("\n");
    edits.push(
      lastEnd < text.length
        ? { start: lastEnd + 1, end: lastEnd + 1, text: `${lines}\n` }
        : { start: lastEnd, end: lastEnd, text: `\n${lines}` },
    );
  }
  return edits;
}
