// New-entry completion: `node --test scripts/editor-bundle/` (Node 20+, after `npm ci` in this
// directory). The schema is the studio's fixture copy of core's credentials schema.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { completionsAt, entryContext, entrySnippet, entryTemplates } from "./entries.mjs";

const CREDENTIALS = JSON.parse(
  readFileSync(new URL("../../tests/fixtures/lab/fabric/schemas/credentials.json", import.meta.url)),
);
const TEMPLATES = entryTemplates(CREDENTIALS);

// The context at the "|" in `marked`, with the marker removed.
const at = (marked) => {
  const offset = marked.indexOf("|");
  const text = marked.slice(0, offset) + marked.slice(offset + 1);
  return { text, ctx: entryContext(text, offset, TEMPLATES) };
};

test("a map of entries chosen by a fixed field gets one template per choice", () => {
  assert.equal(TEMPLATES.length, 1);
  const [map] = TEMPLATES;
  assert.deepEqual(map.path, ["credentials"]);
  assert.equal(map.field, "method");
  assert.deepEqual(
    map.items.map((i) => i.value),
    ["password", "ssh_key", "ssh_agent", "gnmi_mtls"],
  );
  const key = map.items.find((i) => i.value === "ssh_key");
  assert.equal(key.summary, "Username + private-key-file SSH credential.");
  // The fixed field, then the required fields in the model's order (`required`'s: the page
  // sends the schema with its keys sorted); optional ones are left out.
  assert.equal(entrySnippet(map, key, ""), "${1:credential-name}:\n  method: ssh_key\n  username: $2\n  key_path: $3\n  $0");
  const agent = map.items.find((i) => i.value === "ssh_agent");
  assert.equal(entrySnippet(map, agent, ""), "${1:credential-name}:\n  method: ssh_agent\n  username: $2\n  $0");
});

test("a schema with its keys sorted gives the same fields in the same order", () => {
  const sortKeys = (v) =>
    Array.isArray(v) ? v.map(sortKeys)
      : v && typeof v === "object" ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, sortKeys(v[k])]))
      : v;
  const [map] = entryTemplates(sortKeys(CREDENTIALS));
  const key = map.items.find((i) => i.value === "ssh_key");
  assert.deepEqual(key.fields, ["username", "key_path"]);
});

test("a name typed before choosing is kept, and the first stop is the first field", () => {
  const [map] = TEMPLATES;
  const password = map.items.find((i) => i.value === "password");
  assert.equal(entrySnippet(map, password, "sonic-admin"), "sonic-admin:\n  method: password\n  username: $1\n  password: $2\n  $0");
  // A typed name YAML would read as something else is quoted; snippet syntax is escaped.
  assert.equal(entrySnippet(map, password, "yes").split("\n")[0], '"yes":');
  assert.equal(entrySnippet(map, password, "a$b").split("\n")[0], '"a\\$b":');
});

test("the key placeholder reads as a name to replace, not a field label", () => {
  // `name:` looked like a field asking for a value: a name typed after its colon broke the
  // entry. The placeholder is the map's one entry's name: credentials -> credential-name.
  const [map] = TEMPLATES;
  assert.ok(entrySnippet(map, map.items[0], "").startsWith("${1:credential-name}:\n"));
});

test("a schema with no such map has no templates", () => {
  const plain = { type: "object", properties: { a: { type: "object", additionalProperties: { type: "string" } } } };
  assert.deepEqual(entryTemplates(plain), []);
  assert.deepEqual(entryTemplates(null), []);
});

test("a new key under the map is offered its entries", () => {
  const { ctx } = at("credentials:\n  |");
  assert.equal(ctx.template.field, "method");
  assert.equal(ctx.start, "credentials:\n  ".length);
  assert.equal(ctx.clear, null);
});

test("a key being typed is replaced from its first character", () => {
  const { text, ctx } = at("credentials:\n  so|");
  assert.equal(text.slice(ctx.start, ctx.end), "so");
});

test("below an existing entry, at the entries' indent", () => {
  const { ctx } = at("credentials:\n  a:\n    method: password\n    username: u\n    password: p\n  |\n");
  assert.ok(ctx);
  assert.deepEqual(ctx.template.path, ["credentials"]);
});

test("the scaffold's empty store loses its {} when an entry is added", () => {
  const { text, ctx } = at("credentials: {}\n  |");
  assert.equal(text.slice(ctx.clear.start, ctx.clear.end), " {}");
});

test("Enter after the empty store's {} leaves the cursor unindented: the entry is indented", () => {
  // The editor does not indent after a flow map, so the cursor is at column 0 on the next line.
  const { text, ctx } = at("credentials: {}\n|");
  assert.deepEqual(ctx.template.path, ["credentials"]);
  assert.equal(ctx.pad, "  ");
  assert.equal(text.slice(ctx.clear.start, ctx.clear.end), " {}");
  assert.equal(at("credentials: {}\n  |").ctx.pad, "");
});

test("Enter after the scaffold's bare credentials: leaves the cursor unindented: indented too", () => {
  // `credentials init` writes `credentials:` with nothing under it; Monaco keeps column 1.
  const { ctx } = at("credentials:\n|");
  assert.deepEqual(ctx.template.path, ["credentials"]);
  assert.equal(ctx.pad, "  ");
  assert.equal(ctx.clear, null);
  assert.equal(at("file_kind: credentials\ncredentials:\n|").ctx.pad, "  ");
});

test("below an entry with no fields yet, at its indent, a sibling entry (not its insides)", () => {
  const { ctx } = at("credentials:\n  sonic:\n  |");
  assert.deepEqual(ctx.template.path, ["credentials"]);
  assert.equal(ctx.pad, "");
});

test("comments and blank lines between do not hide the map", () => {
  const { ctx } = at("# store\ncredentials:\n\n  # logins\n  |");
  assert.ok(ctx);
});

test("nothing is offered elsewhere", () => {
  for (const marked of [
    "|", // the top level: not a map of entries
    "other:\n|", // below a map that is not one of entries
    "credentials:\n  a:\n    |", // inside an entry: its fields, not a new entry
    "credentials:\n  a: b|", // a value, not a key
    "credentials:\n  |x", // text after the cursor
    "credentials: x\n  |", // the parent has a value
    "other:\n  |", // another map
    "credentials:\n  - |", // a list item
  ]) {
    assert.equal(at(marked).ctx, null, JSON.stringify(marked));
  }
});

// -- completionsAt: everything the editor offers in a map of entries -------------------------

const FILE = "file_kind: credentials\ncredentials:\n  ares-admin:\n    method: password\n    username: u\n    password: p\n";

// The suggestions at the "|" in `marked`, and the text each one's edit would leave.
const offered = (marked) => {
  const offset = marked.indexOf("|");
  const text = marked.slice(0, offset) + marked.slice(offset + 1);
  return completionsAt(text, offset, TEMPLATES).map((s) => ({
    ...s,
    result: text.slice(0, s.start) + s.insert + text.slice(s.end),
  }));
};
const labels = (marked) => offered(marked).map((s) => s.label);

test("inside an entry with its method chosen, no fields: yaml-language-server has them", () => {
  // In the editor, monaco-yaml completes an entry's fields once its method is set (checked in
  // the browser); offering them here too would list each one twice.
  const marked = "credentials:\n  k:\n    method: ssh_key\n    username: u\n    |";
  assert.deepEqual(offered(marked).filter((s) => s.kind === "field"), []);
});

test("inside an entry with no method yet, the methods", () => {
  assert.deepEqual(
    labels("credentials:\n  k:\n    |").filter((l) => !l.startsWith("New entry")),
    ["method: password", "method: ssh_key", "method: ssh_agent", "method: gnmi_mtls"],
  );
});

test("a method being typed is replaced from its first character", () => {
  const s = offered("credentials:\n  k:\n    me|").find((x) => x.label === "method: ssh_key");
  assert.equal(s.result, "credentials:\n  k:\n    method: ssh_key");
});

test("Enter after an entry's last field offers a new entry at the entries' indent", () => {
  const entry = offered(FILE + "    |").find((s) => s.label === "New entry: method ssh_agent");
  assert.equal(entry.kind, "entry");
  assert.equal(entry.result, FILE + "  ${1:credential-name}:\n    method: ssh_agent\n    username: $2\n    $0");
});

test("after method:, nothing: monaco-yaml offers its values there", () => {
  assert.deepEqual(labels("credentials:\n  k:\n    method: s|"), []);
});

test("at the entries' indent, new entries only; elsewhere nothing", () => {
  assert.ok(labels(FILE + "  |").every((l) => l.startsWith("New entry")));
  assert.deepEqual(labels("|"), ["New credential store"]); // a blank file: the whole store
  assert.deepEqual(labels("file_kind: |"), []);
  assert.deepEqual(labels("credentials:\n  k:\n    method: password\n    username: x|"), []);
});

// -- a blank file, and entries under the flow `credentials: {}` --------------------------------

test("a blank file is offered one whole store: file_kind, the map and a first entry", () => {
  const store = offered("|").filter((s) => s.kind === "store");
  assert.equal(store.length, 1);
  assert.equal(store[0].label, "New credential store");
  assert.equal(
    store[0].result,
    // Its last stop is the entry's next line, at its fields' indent.
    // The method is left empty for the user: a letter, or Ctrl+Space, lists its values.
    "file_kind: credentials\ncredentials:\n  # Each entry: <name>: with nothing after the colon, then its method and fields below it.\n  ${1:credential-name}:\n    method: $2\n    $0",
  );
  // Comments (the modeline) above do not make it less blank; a key being typed is replaced.
  const modeline = "# yaml-language-server: $schema=../schemas/credentials.json\n";
  assert.equal(offered(modeline + "fi|").filter((s) => s.kind === "store").length, 1);
  assert.ok(offered(modeline + "fi|")[0].result.startsWith(modeline + "file_kind: credentials\n"));
});

test("a file with only file_kind is offered the store without it", () => {
  for (const marked of ["file_kind: credentials\n|", "# yaml-language-server: $schema=x.json\nfile_kind: credentials\n\n|"]) {
    const store = offered(marked).filter((s) => s.kind === "store");
    assert.equal(store.length, 1, JSON.stringify(marked));
    assert.equal(store[0].insert, "credentials:\n  # Each entry: <name>: with nothing after the colon, then its method and fields below it.\n  ${1:credential-name}:\n    method: $2\n    $0");
  }
});

test("a file that has its credentials: is not offered a whole store", () => {
  for (const marked of ["credentials:\n|", "|\ncredentials:\n", "file_kind: credentials\ncredentials: {}\n|", "file_kind: credentials\n  |"]) {
    assert.deepEqual(offered(marked).filter((s) => s.kind === "store"), [], JSON.stringify(marked));
  }
});

test("inside an entry under credentials: {}, a suggestion also drops the {}", () => {
  // `{}` with keys indented below it does not parse, so nothing else completes there.
  const marked = "credentials: {}\n  sonic:\n    |";
  const method = offered(marked).find((s) => s.label === "method: ssh_key");
  const text = marked.replace("|", "");
  assert.equal(text.slice(method.clear.start, method.clear.end), " {}");
});

test("under credentials: {}, an entry with its method is offered its fields (with the {} dropped)", () => {
  const marked = "credentials: {}\n  sonic:\n    method: ssh_key\n    |";
  const fields = offered(marked).filter((s) => s.kind === "field");
  assert.deepEqual(fields.map((s) => s.label), ["username", "key_path", "passphrase"]);
  assert.match(fields[1].detail, /private key/i);
  assert.equal(fields[0].result, "credentials: {}\n  sonic:\n    method: ssh_key\n    username: $0");
  const text = marked.replace("|", "");
  assert.equal(text.slice(fields[0].clear.start, fields[0].clear.end), " {}");
});

// -- a flow map opened on one line and closed on a later one ----------------------------------

// `text` with suggestion `s`'s edits applied: its main edit, and its `clear` ranges.
const applied = (text, s) => {
  const edits = [{ start: s.start, end: s.end, text: s.insert }, ...[].concat(s.clear || []).map((r) => ({ ...r, text: "" }))];
  edits.sort((a, b) => b.start - a.start);
  return edits.reduce((t, e) => t.slice(0, e.start) + e.text + t.slice(e.end), text);
};

test("inside credentials: { ... } across lines, a new entry rewrites the map as a block", () => {
  // As the editor leaves it: `credentials: {`, Enter, the cursor indented, `}` below.
  const marked = "file_kind: credentials\ncredentials: {\n  |\n}\n";
  const text = marked.replace("|", "");
  const entry = offered(marked).find((s) => s.label === "New entry: method ssh_agent");
  assert.ok(entry, "offered");
  assert.equal(
    applied(text, entry),
    "file_kind: credentials\ncredentials:\n  ${1:credential-name}:\n    method: ssh_agent\n    username: $2\n    $0\n",
  );
});

test("an unindented cursor inside the braces is padded too", () => {
  const marked = "credentials: {\n|\n}";
  const entry = offered(marked).find((s) => s.label === "New entry: method password");
  // The brace on the file's last line goes; its line stays, empty.
  assert.equal(applied(marked.replace("|", ""), entry), "credentials:\n  ${1:credential-name}:\n    method: password\n    username: $2\n    password: $3\n    $0\n");
});

test("a flow map with something in it is left alone", () => {
  assert.deepEqual(labels("credentials: {\n  a: {method: password},\n  |\n}"), []);
  assert.deepEqual(labels("credentials: {\n  |\n  a: 1\n}"), []);
});

// -- after an inserted entry, the next field goes on a line of its own -----------------------

test("an entry's last stop is a new line at its fields' indent", () => {
  // Tab after the last field, or typing on, must not land on that field's line: `key_path: x
  // passphrase: y` does not parse ("mapping values are not allowed here").
  const [map] = TEMPLATES;
  const key = map.items.find((i) => i.value === "ssh_key");
  assert.ok(entrySnippet(map, key, "").endsWith("key_path: $3\n  $0"));
  const entry = offered("credentials:\n  |").find((s) => s.label === "New entry: method ssh_key");
  assert.ok(entry.insert.endsWith("    key_path: $3\n    $0"));
  const store = offered("|").find((s) => s.kind === "store");
  assert.ok(store.insert.endsWith("method: $2\n    $0"));
});

test("a method chosen in an entry under credentials: { ... } across lines drops both braces", () => {
  const marked = "credentials: {\n  sonic:\n    |\n}\n";
  const method = offered(marked).find((s) => s.label === "method: ssh_key");
  assert.equal(applied(marked.replace("|", ""), method), "credentials:\n  sonic:\n    method: ssh_key\n");
});

// -- changing an entry's method changes its fields -------------------------------------------

import { retypeEdits } from "./entries.mjs";

// `text` with `edits` ({start, end, text}) applied.
const edited = (text, edits) =>
  [...edits].sort((a, b) => b.start - a.start).reduce((t, e) => t.slice(0, e.start) + e.text + t.slice(e.end), text);
// The entry as the picker leaves it: the method's value replaced, plus retypeEdits' edits.
const retyped = (text, name, from, to) => {
  const edits = retypeEdits(text, `credentials/${name}/method`, to, TEMPLATES);
  return edited(text, edits).replace(`method: ${from}`, `method: ${to}`);
};

test("a blank entry takes the new kind's fields", () => {
  const text = "credentials:\n  sonic:\n    method: password\n    username:\n    password:\n";
  assert.equal(
    retyped(text, "sonic", "password", "gnmi_mtls"),
    "credentials:\n  sonic:\n    method: gnmi_mtls\n    client_cert_path:\n    client_key_path:\n",
  );
});

test("a field both kinds have keeps its value; a blank one the new kind lacks goes", () => {
  const text = "credentials:\n  sonic:\n    method: password\n    username: admin\n    password: \"\"\n  other:\n    method: ssh_agent\n    username: x\n";
  assert.equal(
    retyped(text, "sonic", "password", "ssh_key"),
    "credentials:\n  sonic:\n    method: ssh_key\n    username: admin\n    key_path:\n  other:\n    method: ssh_agent\n    username: x\n",
  );
});

test("a field with a value the new kind lacks stays, for the user (the schema check flags it)", () => {
  const text = "credentials:\n  sonic:\n    method: password\n    username: admin\n    password: secret\n";
  assert.equal(
    retyped(text, "sonic", "password", "ssh_agent"),
    "credentials:\n  sonic:\n    method: ssh_agent\n    username: admin\n    password: secret\n",
  );
});

test("the last entry without a final newline, and other fields, are handled", () => {
  const text = "credentials:\n  sonic:\n    method: ssh_agent\n    username: u";
  assert.equal(
    retyped(text, "sonic", "ssh_agent", "ssh_key"),
    "credentials:\n  sonic:\n    method: ssh_key\n    username: u\n    key_path:",
  );
});

test("only a map of entries' fixed field retypes; a flow entry is left alone", () => {
  assert.deepEqual(retypeEdits("site: s1\nwhere: physical\n", "where", "containerlab", TEMPLATES), []);
  assert.deepEqual(retypeEdits("credentials:\n  a: {method: password}\n", "credentials/a/method", "ssh_key", TEMPLATES), []);
  assert.deepEqual(retypeEdits("credentials:\n  a:\n    method: password\n", "credentials/a/method", "nope", TEMPLATES), []);
});

test("switching back and forth adds no blank lines, at the end of the file too", () => {
  // The editor's text often has no final newline: the removed last field's line break went
  // with it, so each switch left a blank line (and two removed lines could overlap).
  for (const start of [
    "credentials:\n  sonic:\n    method: password\n    username:\n    password:",
    "credentials:\n  sonic:\n    method: password\n    username:\n    password:\n",
    "credentials:\n  sonic:\n    method: password\n    username:\n    password:\n  other:\n    method: ssh_agent\n    username: x",
  ]) {
    let text = start;
    for (const [from, to] of [["password", "gnmi_mtls"], ["gnmi_mtls", "ssh_key"], ["ssh_key", "password"]]) {
      const edits = retypeEdits(text, "credentials/sonic/method", to, TEMPLATES);
      const sorted = [...edits].sort((a, b) => a.start - b.start);
      for (let i = 1; i < sorted.length; i++) assert.ok(sorted[i - 1].end <= sorted[i].start, "edits overlap");
      text = edited(text, edits).replace(`method: ${from}`, `method: ${to}`);
      assert.ok(!/\n\s*\n/.test(text), JSON.stringify(text));
    }
    assert.equal(text, start, "back where it started");
  }
});
