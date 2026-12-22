// What is declared in a set of .pwa files and where each thing is used: the editor's go to
// definition, references, rename, icons and breadcrumbs. Tolerant of half-typed code.

export const DECLARATIONS = [
  "flow", "resource", "schema", "policy", "route", "bucket", "mail_template", "subscription", "webhook", "inbound_hook", "schedule",
  "role", "org_role", "org_permission", "realtime_channel",
  "alarm", "machine", "dashboard", "secret", "settings", "auth", "status_page", "mail_kit", "project", "variable", "seed",
];
const SINGLE = new Set(["settings", "auth", "status_page", "mail_kit"]);
const TOP = new RegExp(`^(${DECLARATIONS.join("|")})\\b`);

/** Words of the source, comments left out. */
export function tokens(src) {
  const out = [];
  let i = 0;
  const string = (at) => {
    if (src.startsWith('"""', at)) {
      const end = src.indexOf('"""', at + 3);
      return end < 0 ? src.length : end + 3;
    }
    let j = at + 1;
    while (j < src.length && src[j] !== "\n") {
      if (src[j] === "\\") j += 2;
      else if (src[j] === '"') return j + 1;
      else j += 1;
    }
    return j;
  };
  while (i < src.length) {
    const c = src[i];
    if (c === "#") {
      const end = src.indexOf("\n", i);
      i = end < 0 ? src.length : end;
    } else if (c === '"') {
      const end = string(i);
      const triple = src.startsWith('"""', i);
      out.push({ t: "str", v: src.slice(i + (triple ? 3 : 1), end - (triple ? 3 : 1)), from: i, to: end });
      i = end;
    } else if (/[A-Za-z_]/.test(c)) {
      const m = /[A-Za-z0-9_]+/y;
      m.lastIndex = i;
      const v = m.exec(src)[0];
      out.push({ t: "id", v, from: i, to: i + v.length });
      i += v.length;
    } else if (/\s/.test(c)) i += 1;
    else if (src.startsWith("->", i)) {
      out.push({ t: "p", v: "->", from: i, to: i + 2 });
      i += 2;
    } else {
      out.push({ t: "p", v: c, from: i, to: i + 1 });
      i += 1;
    }
  }
  return out;
}

const lineStart = (src, pos) => src.lastIndexOf("\n", pos - 1) + 1;

// Line numbers by binary search over the newlines, found once per text. Counting from the start for
// every name made indexing grow with the square of a project's size.
let breaksOf = { src: null, at: [] };
export function lineOf(src, pos) {
  if (breaksOf.src !== src) {
    const at = [];
    for (let i = src.indexOf("\n"); i >= 0; i = src.indexOf("\n", i + 1)) at.push(i);
    breaksOf = { src, at };
  }
  let low = 0;
  let high = breaksOf.at.length;
  while (low < high) {
    const mid = (low + high) >> 1;
    if (breaksOf.at[mid] < pos) low = mid + 1;
    else high = mid;
  }
  return low + 1;
}

/** One file read into words and declarations, kept while its text stays the same: a keystroke rereads one file. */
const read = new Map();
function parsed(file, src) {
  let entry = read.get(file);
  if (entry?.src !== src) {
    const toks = tokens(src);
    entry = { file, src, toks, decls: declarations(file, src, toks) };
    read.set(file, entry);
  }
  return entry;
}

/** The declarations of one file, flows with their steps. */
function declarations(file, src, toks) {
  const tops = [];
  for (let i = 0; i < toks.length; i += 1) {
    const t = toks[i];
    if (t.t === "id" && t.from === lineStart(src, t.from) && TOP.test(t.v)) tops.push(i);
  }
  return tops.map((index, n) => {
    const head = toks[index];
    const last = (n + 1 < tops.length ? tops[n + 1] : toks.length) - 1;
    const decl = { kind: head.v, file, from: head.from, to: toks[last].to, line: lineOf(src, head.from), steps: [], first: index, last };
    let name = toks[index + 1];
    if (head.v === "route") {
      const path = toks[index + 2];
      decl.name = `${name?.v || ""} ${path?.t === "str" ? path.v : ""}`.trim();
      name = path;
    } else if (SINGLE.has(head.v)) {
      decl.name = head.v;
      name = head;
    } else decl.name = name && name.t !== "p" ? name.v : "";
    decl.nameFrom = name?.t === "str" ? name.from + 1 : name?.from ?? head.from;
    decl.nameTo = name?.t === "str" ? name.to - 1 : name?.to ?? head.to;
    decl.key = `${head.v === "inbound_hook" ? "hook" : head.v}:${decl.name}`;
    if (head.v === "flow") steps(src, toks, decl);
    return decl;
  });
}

function steps(src, toks, decl) {
  let paren = 0;
  for (let i = decl.first + 2; i <= decl.last; i += 1) {
    const t = toks[i];
    if (t.t === "p" && (t.v === "(" || t.v === "[")) paren += 1;
    else if (t.t === "p" && (t.v === ")" || t.v === "]")) paren -= 1;
    if (paren || t.t !== "id") continue;
    const before = src.slice(lineStart(src, t.from), t.from).trim();
    if (before && before !== "start" && !before.endsWith("{")) continue;
    const named = toks[i + 1]?.v === "=" && toks[i + 2]?.v !== "=" && toks[i + 2]?.t === "id";
    // A statement written without a name (`return 200 order`, `orders.create(…)`) is a step too.
    const at = named ? i + 2 : i;
    const word = toks[at].v;
    const member = toks[at + 1]?.v === "." ? toks[at + 2]?.v : null;
    const verb = Boolean(member && VERBS.has(member) && toks[at + 3]?.v === "(");
    const statement = STATEMENTS[word] && toks[at + 1]?.v !== ":" && toks[at + 1]?.v !== "=";
    if (!named && !verb && !statement) continue;
    let block = word;
    let j = at + 1;
    while (toks[j]?.v === "." && toks[j + 1]?.t === "id") {
      block += `.${toks[j + 1].v}`;
      j += 2;
    }
    if (verb) block = `resource.${member}`;
    else if (statement) block = word === "on" ? `trigger.${toks[at + 1]?.v || "http"}` : STATEMENTS[word];
    const line = lineOf(src, t.from);
    decl.steps.push(
      named
        ? { name: t.v, block, from: t.from, nameTo: t.to, line, key: `step:${decl.name}/${t.v}` }
        : { name: verb ? `${word}.${member}` : word, auto: true, block, from: t.from, nameTo: t.to, line, key: `auto:${decl.name}/${t.from}` },
    );
    if (verb) i = j - 1;
  }
}

const VERBS = new Set(["get", "list", "create", "update", "delete", "increment"]);
const STATEMENTS = {
  on: "trigger", if: "control.if", each: "control.foreach", while: "control.while", return: "response.return", fail: "error.raise",
  emit: "event.emit", set: "control.set",
};
// Words that never name a step when written bare.
const RESERVED = new Set(["input", "auth", "env", "vars", "steps", "item", "index", "error", "run", "true", "false", "null", "connect", "start", "else", "and", "or", "not"]);

const STRING_KEYS = {
  resource: "resource", handler: "flow", target: "flow", flow: "flow", template: "mail_template", bucket: "bucket",
  input_schema: "schema", response_schema: "schema", schema: "schema", role: "role",
};

/** Index every file: `{ decls, refs }`. A ref is `{ key, file, from, to }`. */
export function index(files) {
  const all = Object.entries(files).map(([file, src]) => parsed(file, src));
  const decls = all.flatMap((p) => p.decls);
  const known = new Set(decls.map((d) => d.key));
  for (const d of decls) for (const s of d.steps) if (!s.auto) known.add(s.key);
  const refs = [];

  for (const { file, src, toks, decls: own } of all) {
    let current = 0;
    const flowAt = (pos) => {
      while (current < own.length - 1 && pos >= own[current + 1].from) current += 1;
      return own[current]?.kind === "flow" && pos >= own[current].from ? own[current] : null;
    };
    const add = (key, from, to) => known.has(key) && refs.push({ key, file, from, to });
    for (let i = 0; i < toks.length; i += 1) {
      const t = toks[i];
      const prev = toks[i - 1];
      const next = toks[i + 1];
      const flow = flowAt(t.from);
      if (t.t === "str") {
        // `policy: "x"`, `handler: "x"`
        const word = prev?.v === ":" ? toks[i - 2]?.v : null;
        if (word) {
          const kind = /policy$/.test(word) ? "policy" : STRING_KEYS[word];
          if (kind) add(`${kind}:${t.v}`, t.from + 1, t.to - 1);
        }
        if (t.v.startsWith("secret:")) add(`secret:${t.v.slice(7)}`, t.from + 8, t.to - 1);
        // Names used inside the text: "{{ steps.load.output }}".
        for (const m of t.v.matchAll(/(?<![\w.])steps\.([A-Za-z_]\w*)/g)) {
          const at = t.from + 1 + m.index + 6;
          if (flow) add(`step:${flow.name}/${m[1]}`, at, at + m[1].length);
        }
        // Conditions name earlier steps as "$steps.load.output.status".
        continue;
      }
      if (t.t !== "id" || prev?.v === ".") continue;
      // `orders.get(…)` names a table; `order.status`, `return order` and `connect a -> b` name steps.
      const tableCall = next?.v === "." && VERBS.has(toks[i + 2]?.v) && toks[i + 3]?.v === "(";
      const isStep = flow && !RESERVED.has(t.v) && flow.steps.some((s) => !s.auto && s.name === t.v);
      if (tableCall) add(`resource:${t.v}`, t.from, t.to);
      else if (isStep && next?.v !== ":" && next?.v !== "=") add(`step:${flow.name}/${t.v}`, t.from, t.to);
    }
  }
  return { decls, refs, files };
}

/** The declaration or step whose name is spelled at *pos*. */
function namedAt(idx, file, pos) {
  for (const d of idx.decls) {
    if (d.file !== file) continue;
    if (pos >= d.nameFrom && pos <= d.nameTo) return d.key;
    for (const s of d.steps) if (!s.auto && pos >= s.from && pos <= s.nameTo) return s.key;
  }
  return null;
}

/** What the cursor is on: `{ key, from, to }`. */
export function symbolAt(idx, file, pos) {
  const ref = idx.refs.find((r) => r.file === file && pos >= r.from && pos <= r.to);
  if (ref) return ref;
  const key = namedAt(idx, file, pos);
  if (!key) return null;
  const target = definition(idx, key);
  return { key, file, from: target.from, to: target.to };
}

/** Where *key* is declared: `{ file, from, to, line, decl }`. */
export function definition(idx, key) {
  for (const d of idx.decls) {
    if (d.key === key) return { key, file: d.file, from: d.nameFrom, to: d.nameTo, line: d.line, decl: d };
    const step = d.steps.find((s) => s.key === key);
    if (step) return { key, file: d.file, from: step.from, to: step.nameTo, line: step.line, decl: d, step };
  }
  return null;
}

export function references(idx, key) {
  const target = definition(idx, key);
  const all = target ? [{ key, file: target.file, from: target.from, to: target.to, declaration: true }] : [];
  for (const r of idx.refs) {
    if (r.key === key && !(target && r.file === target.file && r.from === target.from)) all.push(r);
  }
  return all.map((r) => {
    const src = idx.files[r.file];
    const start = lineStart(src, r.from);
    const end = src.indexOf("\n", r.from);
    return { ...r, line: lineOf(src, r.from), text: src.slice(start, end < 0 ? src.length : end).trim() };
  });
}

/** Renaming is offered only for names that live in the code: renaming anything else would delete it and make a new one. */
export const canRename = (key) => key.startsWith("step:");

/** The edits, per file, that give *key* a new name. */
export function rename(idx, key, name) {
  const edits = {};
  for (const r of references(idx, key)) (edits[r.file] ||= []).push({ from: r.from, to: r.to, insert: name });
  for (const list of Object.values(edits)) list.sort((a, b) => a.from - b.from);
  return edits;
}

export function applyEdits(src, edits) {
  return [...edits].reverse().reduce((text, e) => text.slice(0, e.from) + e.insert + text.slice(e.to), src);
}

/** Where *pos* is: the declaration and the step. */
export function context(idx, file, pos) {
  const decl = idx.decls.filter((d) => d.file === file && d.from <= pos).pop();
  if (!decl || pos > decl.to) return [];
  const path = [{ kind: decl.kind, label: decl.name || decl.kind, pos: decl.from }];
  const step = decl.steps.filter((s) => s.from <= pos).pop();
  if (step) path.push({ kind: "step", block: step.block, label: step.name, pos: step.from });
  return path;
}
