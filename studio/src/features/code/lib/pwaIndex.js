// What is declared in a set of .pwa files and where each thing is used: the editor's go to
// definition, references, icons and breadcrumbs. Tolerant of half-typed code.

export const DECLARATIONS = [
  "resource", "schema", "policy", "bucket", "mail_template",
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

/** The declarations of one file. */
function declarations(file, src, toks) {
  const tops = [];
  for (let i = 0; i < toks.length; i += 1) {
    const t = toks[i];
    if (t.t === "id" && t.from === lineStart(src, t.from) && TOP.test(t.v)) tops.push(i);
  }
  return tops.map((index, n) => {
    const head = toks[index];
    const last = (n + 1 < tops.length ? tops[n + 1] : toks.length) - 1;
    const decl = { kind: head.v, file, from: head.from, to: toks[last].to, line: lineOf(src, head.from), first: index, last };
    let name = toks[index + 1];
    if (SINGLE.has(head.v)) {
      decl.name = head.v;
      name = head;
    } else decl.name = name && name.t !== "p" ? name.v : "";
    decl.nameFrom = name?.t === "str" ? name.from + 1 : name?.from ?? head.from;
    decl.nameTo = name?.t === "str" ? name.to - 1 : name?.to ?? head.to;
    decl.key = `${head.v}:${decl.name}`;
    return decl;
  });
}

const STRING_KEYS = {
  resource: "resource", template: "mail_template", bucket: "bucket",
  input_schema: "schema", response_schema: "schema", schema: "schema", role: "role",
};

/** Index every file: `{ decls, refs }`. A ref is `{ key, file, from, to }`. */
export function index(files) {
  const all = Object.entries(files).map(([file, src]) => parsed(file, src));
  const decls = all.flatMap((p) => p.decls);
  const known = new Set(decls.map((d) => d.key));
  const refs = [];

  for (const { file, toks } of all) {
    const add = (key, from, to) => known.has(key) && refs.push({ key, file, from, to });
    for (let i = 0; i < toks.length; i += 1) {
      const t = toks[i];
      const prev = toks[i - 1];
      if (t.t === "str") {
        // `policy: "x"`, `schema: "x"`
        const word = prev?.v === ":" ? toks[i - 2]?.v : null;
        if (word) {
          const kind = /policy$/.test(word) ? "policy" : STRING_KEYS[word];
          if (kind) add(`${kind}:${t.v}`, t.from + 1, t.to - 1);
        }
        if (t.v.startsWith("secret:")) add(`secret:${t.v.slice(7)}`, t.from + 8, t.to - 1);
        continue;
      }
    }
  }
  return { decls, refs, files };
}

/** The declaration whose name is spelled at *pos*. */
function namedAt(idx, file, pos) {
  for (const d of idx.decls) {
    if (d.file !== file) continue;
    if (pos >= d.nameFrom && pos <= d.nameTo) return d.key;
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

/** The declaration *pos* is in. */
export function context(idx, file, pos) {
  const decl = idx.decls.filter((d) => d.file === file && d.from <= pos).pop();
  if (!decl || pos > decl.to) return [];
  return [{ kind: decl.kind, label: decl.name || decl.kind, pos: decl.from }];
}
