// findPaths and replacement: `node --test scripts/editor-bundle/` (Node 20+, after `npm ci`
// in this directory: the `yaml` package comes from its node_modules). No other dependency.
import assert from "node:assert/strict";
import { test } from "node:test";
import { findPaths, scalarEdit } from "./paths.mjs";

const at = (text, hit) => text.slice(hit.start, hit.end);

test("a block scalar", () => {
  const text = "site: s1\nwhere: physical\ninventory:\n  chassis:\n    kind: keysight-aresone\n";
  const hits = findPaths(text, ["where", "inventory/chassis/kind"]);
  assert.deepEqual(
    hits.map((h) => [h.path, h.pattern, h.value]),
    [
      ["where", "where", "physical"],
      ["inventory/chassis/kind", "inventory/chassis/kind", "keysight-aresone"],
    ],
  );
  assert.equal(at(text, hits[0]), "physical");
  assert.deepEqual(hits[1].range, {
    startLineNumber: 5,
    startColumn: 11,
    endLineNumber: 5,
    endColumn: 27,
  });
});

test("a flow-map scalar", () => {
  const text = "leaves: [{ name: a, ip: 10.0.0.1 }]\n";
  const [hit, ...rest] = findPaths(text, ["leaves/*/name"]);
  assert.equal(rest.length, 0);
  assert.equal(hit.path, "leaves/0/name");
  assert.equal(hit.value, "a");
  assert.equal(at(text, hit), "a");
  assert.equal(hit.flow, true);
});

test("a scalar with a trailing comment: the range excludes the comment", () => {
  const text = "credentials: lab-store   # no such store yet\n";
  const [hit] = findPaths(text, ["credentials"]);
  assert.equal(at(text, hit), "lab-store");
  assert.equal(hit.range.endColumn, "credentials: lab-store".length + 1);
});

test("* over list items and map keys", () => {
  const text = [
    "roles:",
    "  leaf: {profile: sonic-leaf}",
    "  spine:",
    "    profile: sonic-spine",
    "nodes:",
    "  - profile: a",
    "  - name: x",
    "  - profile: b",
    "",
  ].join("\n");
  assert.deepEqual(
    findPaths(text, ["roles/*/profile", "nodes/*/profile"]).map((h) => [h.path, h.value]),
    [
      ["roles/leaf/profile", "sonic-leaf"],
      ["roles/spine/profile", "sonic-spine"],
      ["nodes/0/profile", "a"],
      ["nodes/2/profile", "b"],
    ],
  );
});

test("unparseable text gives []", () => {
  assert.deepEqual(findPaths("where: [physical\n", ["where", "where/*"]), []);
  assert.deepEqual(findPaths("a: b\n  c: d\n", ["a"]), []);
  assert.deepEqual(findPaths("", ["where"]), []);
  assert.deepEqual(findPaths("where: x\n", []), []);
});

test("an empty value is a zero-width hit after its colon", () => {
  const text = "kind:\nnext: 1\n";
  const [hit] = findPaths(text, ["kind"]);
  assert.equal(hit.value, null);
  assert.equal(hit.start, hit.end);
  assert.equal(hit.start, 5);
});

test("non-scalars are found too (for revealPath), with no value", () => {
  const text = "plugins:\n  otg:\n    location: x\n";
  const [hit] = findPaths(text, ["plugins/otg"]);
  assert.equal(hit.scalar, false);
  assert.equal(hit.range.startLineNumber, 3);
});

// --- the edit a pick makes: only that scalar's text, its style kept ---

const apply = (text, hit, value) => {
  const e = scalarEdit(text, hit, value);
  return text.slice(0, e.start) + e.text + text.slice(e.end);
};

test("a pick keeps the trailing comment", () => {
  const text = "site: s1\ncredentials: old   # keep me\nwhere: x\n";
  const [hit] = findPaths(text, ["credentials"]);
  assert.equal(apply(text, hit, "lab-store"), "site: s1\ncredentials: lab-store   # keep me\nwhere: x\n");
});

test("a pick in a flow map keeps the flow style", () => {
  const text = "leaves: [{ name: a, ip: 10.0.0.1 }]  # leaves\n";
  const [hit] = findPaths(text, ["leaves/*/name"]);
  assert.equal(apply(text, hit, "sonic"), "leaves: [{ name: sonic, ip: 10.0.0.1 }]  # leaves\n");
});

test("a pick keeps the quotes it replaces, and quotes what plain YAML would misread", () => {
  const q = "kind: 'x' # c\n";
  assert.equal(apply(q, findPaths(q, ["kind"])[0], "it's"), "kind: 'it''s' # c\n");
  const d = 'kind: "x"\n';
  assert.equal(apply(d, findPaths(d, ["kind"])[0], "y"), 'kind: "y"\n');
  const p = "kind: x\n";
  assert.equal(apply(p, findPaths(p, ["kind"])[0], "1.0"), 'kind: "1.0"\n');
  assert.equal(apply(p, findPaths(p, ["kind"])[0], "a: b"), 'kind: "a: b"\n');
  const f = "l: [{ n: a }]\n";
  assert.equal(apply(f, findPaths(f, ["l/*/n"])[0], "a,b"), 'l: [{ n: "a,b" }]\n');
});

test("a pick into an empty value adds the space after the colon", () => {
  const text = "kind:\nnext: 1\n";
  assert.equal(apply(text, findPaths(text, ["kind"])[0], "sonic"), "kind: sonic\nnext: 1\n");
  const spaced = "kind: \n";
  assert.equal(apply(spaced, findPaths(spaced, ["kind"])[0], "sonic"), "kind: sonic\n");
});

// --- fix round 1: block scalars, and what PyYAML (YAML 1.1) would read as another type ---
import { parse } from "yaml";

test("a pick over a block scalar keeps the next key on its own line", () => {
  for (const ind of ["|", "|-", ">", ">-", "|+"]) {
    const text = `k: ${ind}\n  old\n  more\nnext: 1\n`;
    const out = apply(text, findPaths(text, ["k"])[0], "new");
    assert.deepEqual(parse(out), { k: "new", next: 1 }, `${ind}: ${JSON.stringify(out)}`);
  }
  for (const text of ["next: 1\nk: |\n  old\n", "next: 1\nk: >-\n  old", "next: 1\nk: |\n  old\n\n"]) {
    const out = apply(text, findPaths(text, ["k"])[0], "new");
    assert.deepEqual(parse(out), { next: 1, k: "new" }, JSON.stringify(out));
  }
});

test("a block scalar's header comment is kept, and its range ends before the line break", () => {
  const text = "k: | # keep\n  old\nnext: 1\n";
  const [hit] = findPaths(text, ["k"]);
  assert.equal(text[hit.end - 1], "d");
  assert.equal(apply(text, hit, "new"), 'k: "new" # keep\nnext: 1\n');
});

test("values YAML 1.1 reads as another type are quoted", () => {
  const p = "kind: x\n";
  const [hit] = findPaths(p, ["kind"]);
  for (const v of ["yes", "No", "ON", "off", "y", "N", "True", "null", "NULL", "2026-11-25",
                   "1_000", "0x1f", "0o17", "017", "1.5e3", ".inf", "-.NaN", "+1", "1"]) {
    assert.equal(apply(p, hit, v), `kind: ${JSON.stringify(v)}\n`, v);
  }
  for (const v of ["sonic", "keysight-aresone", "sonic-vm", "yes-please", "y2", "nxos-9300v", "on-prem"]) {
    assert.equal(apply(p, hit, v), `kind: ${v}\n`, v);
  }
});
