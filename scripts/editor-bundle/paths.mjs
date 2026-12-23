// Finding the values at slash paths in a YAML text, and the edit that replaces one of them.
// Depends on the `yaml` package only, so `node --test` runs it without a browser
// (paths.test.mjs); entry.js turns the plain ranges into Monaco's.
import { LineCounter, isAlias, isCollection, isMap, isScalar, isSeq, parse, parseDocument } from "yaml";

// Calls visit(node, path, pattern) for every node whose path matches a pointer pattern such
// as "roles/*/profile", where "*" matches any one map key or list index. Segments split on
// "/" with no "~1"/"~0" escaping, so a key that itself contains "/" cannot be addressed.
// `flow` is whether the node sits inside a flow collection ([...] or {...}). With
// `descend` false, a matched node's children are not visited (a secret masks all of them).
export function walkPaths(doc, patterns, visit, { descend = true } = {}) {
  const wanted = patterns.map((p) => ({ p, segs: p.split("/").filter((s) => s !== "") }));
  const walk = (node, path, flow) => {
    if (node == null) return;
    const hit = wanted.find(
      (w) => w.segs.length === path.length && w.segs.every((seg, i) => seg === "*" || seg === path[i]),
    );
    if (hit) {
      visit(node, path, hit.p, flow);
      if (!descend) return;
    }
    const inFlow = flow || (isCollection(node) && !!node.flow);
    if (isMap(node)) {
      for (const pair of node.items) {
        const key = isScalar(pair.key) ? pair.key.value : pair.key;
        walk(pair.value, [...path, String(key)], inFlow);
      }
    } else if (isSeq(node)) {
      node.items.forEach((item, i) => walk(item, [...path, String(i)], inFlow));
    }
  };
  walk(doc.contents, [], false);
}

// A 1-based Monaco-shaped range of the offsets [start, end) of a text.
export function rangeOf(lines, start, end) {
  const a = lines.linePos(start);
  const b = lines.linePos(end);
  return { startLineNumber: a.line, startColumn: a.col, endLineNumber: b.line, endColumn: b.col };
}

// Every node of `text` at one of `patterns`, in document order:
//   {path, pattern, value, scalar, type, flow, start, end, range}
// `path` is the concrete path ("roles/leaf/profile"), `pattern` the one it matched. A scalar's
// [start, end) is its value's text (quotes included, a trailing comment never); an empty value
// (`kind:`) is a zero-width hit just after its colon, with value null. A map, list or alias
// has `scalar` false and value null. A text with any parse error gives [] (pickers are drawn
// only over YAML that parses), and nothing here throws.
export function findPaths(text, patterns) {
  if (!patterns || !patterns.length || !text) return [];
  let doc;
  const lines = new LineCounter();
  try {
    doc = parseDocument(text, { lineCounter: lines });
  } catch {
    return [];
  }
  if (doc.errors.length) return [];
  const found = [];
  try {
    walkPaths(doc, patterns, (node, path, pattern, flow) => {
      if (!node.range) return;
      const scalar = isScalar(node);
      const [start] = node.range;
      let valueEnd = node.range[1];
      const block = scalar && (node.type === "BLOCK_LITERAL" || node.type === "BLOCK_FOLDED");
      // A block scalar's range runs through its last line break: the chip and the edit end
      // before it, so the next key keeps its own line.
      if (block) while (valueEnd > start && /[\r\n]/.test(text[valueEnd - 1])) valueEnd--;
      found.push({
        path: path.join("/"),
        pattern,
        value: scalar ? node.value : null,
        scalar,
        alias: isAlias(node),
        type: scalar ? node.type || "PLAIN" : null,
        flow,
        start,
        end: valueEnd,
        range: rangeOf(lines, start, valueEnd),
      });
    });
  } catch {
    return [];
  }
  return found;
}

const PLAIN_SAFE = /^[A-Za-z0-9_][A-Za-z0-9_.\/@+-]*$/;
// What YAML 1.1 (core's reader, PyYAML safe_load) reads as another type, beyond YAML 1.2:
// its bools and nulls, and anything that starts like a number (ints with "_", 0x/0o/0b, octal
// 017, floats, .inf/.nan, dates and timestamps). Quoting a string that merely starts with a
// digit is harmless, so the number rule is broad on purpose.
const YAML11_WORD = /^(y|n|yes|no|on|off|true|false|null|~)$/i;
const YAML11_NUMBER = /^[-+]?(\.?[0-9]|\.(inf|nan)$)/i;

// Whether `value` reads back as the same string when written plain (in a flow collection too),
// in YAML 1.2 and in YAML 1.1.
function plainSafe(value) {
  if (!PLAIN_SAFE.test(value) || YAML11_WORD.test(value) || YAML11_NUMBER.test(value)) return false;
  try {
    return parse(value) === value;
  } catch {
    return false;
  }
}

// The edit that makes the scalar `hit` (from findPaths over `text`) hold `value`, touching
// that scalar's text only: {start, end, text}. Its quoting is kept (single stays single,
// double stays double); a plain value stays plain unless YAML would read it as something
// else (in YAML 1.2, or in core's YAML 1.1: a number, yes/on, a date, "a: b", "a,b"), then it is
// double-quoted. An empty value gains the space its colon needs. A block scalar (| or >) is
// replaced by a double-quoted one, keeping its header's comment; the next key keeps its own
// line (findPaths ends a block scalar's range before its line break).
export function scalarEdit(text, hit, value) {
  let out;
  if (hit.type === "QUOTE_SINGLE") out = `'${value.replace(/'/g, "''")}'`;
  else if (hit.type === "QUOTE_DOUBLE") out = JSON.stringify(value);
  else if (hit.type === "BLOCK_LITERAL" || hit.type === "BLOCK_FOLDED") {
    // The header line (`| # note`) keeps its comment; the body lines go with the value.
    const header = text.slice(hit.start, hit.end).split(/\r?\n|\r/)[0];
    const comment = header.match(/\s#.*$/);
    out = JSON.stringify(value) + (comment ? comment[0] : "");
  } else out = plainSafe(value) ? value : JSON.stringify(value);
  if (hit.start === hit.end && text[hit.start - 1] === ":") out = ` ${out}`;
  return { start: hit.start, end: hit.end, text: out };
}
