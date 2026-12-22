// SQL in Studio: colouring it, reading it for mistakes, and tidying it. Shared by the SQL editor page and the flow editor's SQL block.
//
// The reading is a small scanner, not a parser: it knows strings, quoted names, comments, placeholders ($1 or ?) and flow templates
// ({{ … }}), which is enough to say what the server would refuse and what is risky before anything runs.

/** Colours of the highlighting: keywords, strings, numbers, quoted names, comments, placeholders and flow templates. */
export const SYNTAX = {
  k: "font-semibold text-brand-fg",
  s: "text-ok",
  n: "text-info",
  i: "text-[color-mix(in_srgb,var(--color-fg)_80%,var(--color-info))]",
  c: "italic text-faint",
  p: "rounded-hair bg-info-soft text-info",
  t: "rounded-hair bg-warn-soft text-warn",
};

export const SQL_WORDS = new Set(("select from where group by order limit offset join left right inner outer full cross on and or not as distinct " +
  "in like ilike is null between having case when then else end insert into update set delete values desc asc union all exists " +
  "drop table returning with recursive explain analyze query plan true false " +
  "count sum avg min max coalesce cast extract now interval date timestamp lower upper trim length").split(" "));

const TOKEN = /(--[^\n]*)|('(?:[^']|'')*'?)|("(?:[^"]|"")*"?)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][\w$]*)|([^A-Za-z_\d'"-]+|-)/g;
// with placeholders and templates first, for SQL written in a flow
const FLOW_TOKEN = /(\{\{[^}]*\}\}?)|(\$\d+|\?)|(--[^\n]*)|('(?:[^'{]|''|\{(?!\{))*'?)|("(?:[^"]|"")*"?)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][\w$]*)|([^A-Za-z_\d'"{$?-]+|-|\{|\$)/g;

/** The text as coloured spans, for a layer under a transparent textarea. `flow` also marks placeholders and templates. */
export function highlight(text, { flow = false } = {}) {
  const out = [];
  let match;
  let i = 0;
  const re = flow ? FLOW_TOKEN : TOKEN;
  re.lastIndex = 0;
  while ((match = re.exec(text)) !== null) {
    let kind = null;
    if (flow) {
      const [, tpl, ph, comment, str, ident, num, word] = match;
      kind = tpl ? "t" : ph ? "p" : comment ? "c" : str ? "s" : ident ? "i" : num ? "n" : word && SQL_WORDS.has(word.toLowerCase()) ? "k" : null;
    } else {
      const [, comment, str, ident, num, word] = match;
      kind = comment ? "c" : str ? "s" : ident ? "i" : num ? "n" : word && SQL_WORDS.has(word.toLowerCase()) ? "k" : null;
    }
    out.push(kind ? <span key={i++} className={SYNTAX[kind]}>{match[0]}</span> : match[0]);
    if (match.index === re.lastIndex) re.lastIndex++;
  }
  // a trailing newline needs a character after it, or the layer is one line shorter than the textarea
  out.push("\n");
  return out;
}

// ── scanning ────────────────────────────────────────────────────────────

/**
 * The SQL as tokens: {type, text, at} with type one of word, string, ident, number, comment, placeholder, template, punct, space.
 * Unterminated strings and quoted names are reported, not thrown.
 */
export function scan(sql) {
  const tokens = [];
  const problems = [];
  const s = sql || "";
  let i = 0;
  while (i < s.length) {
    const c = s[i];
    const at = i;
    if (s.startsWith("{{", i)) {
      const end = s.indexOf("}}", i + 2);
      const stop = end < 0 ? s.length : end + 2;
      tokens.push({ type: "template", text: s.slice(i, stop), at });
      if (end < 0) problems.push({ level: "error", code: "open_template", message: "A {{ template }} is not closed." });
      i = stop;
    } else if (s.startsWith("--", i)) {
      const end = s.indexOf("\n", i);
      const stop = end < 0 ? s.length : end;
      tokens.push({ type: "comment", text: s.slice(i, stop), at });
      i = stop;
    } else if (s.startsWith("/*", i)) {
      const end = s.indexOf("*/", i + 2);
      const stop = end < 0 ? s.length : end + 2;
      tokens.push({ type: "comment", text: s.slice(i, stop), at });
      if (end < 0) problems.push({ level: "error", code: "open_comment", message: "A /* comment */ is not closed." });
      i = stop;
    } else if (c === "'" || c === '"') {
      let j = i + 1;
      let closed = false;
      const parts = [];
      while (j < s.length) {
        if (s[j] === c && s[j + 1] === c) { j += 2; continue; }
        if (s[j] === c) { closed = true; j += 1; break; }
        if (c === "'" && s.startsWith("{{", j)) {
          const end = s.indexOf("}}", j + 2);
          parts.push(s.slice(j, end < 0 ? s.length : end + 2));
          j = end < 0 ? s.length : end + 2;
          continue;
        }
        j += 1;
      }
      tokens.push({ type: c === "'" ? "string" : "ident", text: s.slice(i, j), at, templates: parts });
      if (!closed) problems.push({ level: "error", code: "open_quote", message: c === "'" ? "A 'string' is not closed." : 'A "quoted name" is not closed.' });
      i = j;
    } else if (/\s/.test(c)) {
      let j = i;
      while (j < s.length && /\s/.test(s[j])) j += 1;
      tokens.push({ type: "space", text: s.slice(i, j), at });
      i = j;
    } else if (c === "$" && /\d/.test(s[i + 1] || "")) {
      let j = i + 1;
      while (j < s.length && /\d/.test(s[j])) j += 1;
      tokens.push({ type: "placeholder", text: s.slice(i, j), at, n: Number(s.slice(i + 1, j)) });
      i = j;
    } else if (c === "?") {
      tokens.push({ type: "placeholder", text: "?", at, n: null });
      i += 1;
    } else if (/[A-Za-z_]/.test(c)) {
      let j = i + 1;
      while (j < s.length && /[\w$]/.test(s[j])) j += 1;
      tokens.push({ type: "word", text: s.slice(i, j), at });
      i = j;
    } else if (/\d/.test(c)) {
      let j = i + 1;
      while (j < s.length && /[\d.]/.test(s[j])) j += 1;
      tokens.push({ type: "number", text: s.slice(i, j), at });
      i = j;
    } else {
      tokens.push({ type: "punct", text: c, at });
      i += 1;
    }
  }
  return { tokens, problems };
}

const WRITES = new Set(["insert", "update", "delete", "merge", "create", "alter", "drop", "truncate", "grant", "revoke", "copy", "vacuum", "call", "do", "comment", "reindex", "cluster", "refresh"]);
const STARTS = new Set(["select", "with", "explain", "values", "table", "show"]);

/** The table names a query reads (after FROM and JOIN), and the names it defines for itself (WITH x AS, so they are not tables). */
function tablesIn(tokens) {
  const words = tokens.filter((t) => t.type !== "space" && t.type !== "comment");
  const used = [];
  const own = new Set();
  words.forEach((t, k) => {
    const w = t.type === "word" ? t.text.toLowerCase() : null;
    const next = words[k + 1];
    if ((w === "from" || w === "join") && next && (next.type === "word" || next.type === "ident")) {
      let name = next.type === "ident" ? next.text.slice(1, -1) : next.text;
      // schema.table: keep the table
      if (words[k + 2]?.text === "." && words[k + 3]) name = words[k + 3].type === "ident" ? words[k + 3].text.slice(1, -1) : words[k + 3].text;
      if (!SQL_WORDS.has(name.toLowerCase()) || name.toLowerCase() === "table") used.push({ name, at: next.at });
    }
    // WITH name AS (   or   , name AS (
    if ((w === "with" || t.text === "," || w === "recursive") && next && next.type === "word" && words[k + 2]?.type === "word" && words[k + 2].text.toLowerCase() === "as") own.add(next.text.toLowerCase());
  });
  return used.filter((u) => !own.has(u.name.toLowerCase()));
}

/**
 * What is wrong or risky about SQL for a flow's SQL block, which runs one read-only statement with its parameters.
 *
 * @param params the block's parameter list
 * @param tables the environment's table names, to point out ones that do not exist (left out: nothing is checked)
 * @returns [{level: "error" | "warn" | "info", code, message, fix?}] and the placeholders it uses
 */
export function lintFlowSql(sql, { params, tables } = {}) {
  const text = sql || "";
  if (!text.trim()) return { problems: [{ level: "error", code: "empty", message: "Write the query this block runs." }], needed: 0, style: null };
  const { tokens, problems } = scan(text);
  const code = tokens.filter((t) => t.type !== "space" && t.type !== "comment");

  // one statement: a ; may only end it
  const semis = code.filter((t) => t.text === ";");
  if (semis.length && (semis.length > 1 || code[code.length - 1].text !== ";")) {
    problems.push({ level: "error", code: "statements", message: "Only one statement runs. Remove everything after the first ;" });
  }

  // brackets
  let depth = 0;
  for (const t of code) {
    if (t.text === "(") depth += 1;
    if (t.text === ")") depth -= 1;
    if (depth < 0) break;
  }
  if (depth !== 0) problems.push({ level: "error", code: "brackets", message: depth > 0 ? "A ( is not closed." : "There is a ) with no ( before it." });

  // reads only
  const first = code.find((t) => t.type === "word");
  const write = code.find((t) => t.type === "word" && WRITES.has(t.text.toLowerCase()));
  if (write) {
    problems.push({ level: "error", code: "write", message: `This block only reads, so ${write.text.toUpperCase()} is refused. Use the Create, Update or Delete record blocks, or a Transaction.` });
  } else if (first && !STARTS.has(first.text.toLowerCase())) {
    problems.push({ level: "error", code: "start", message: `A query starts with SELECT or WITH, not ${first.text.toUpperCase()}.` });
  }

  // placeholders and parameters
  const marks = code.filter((t) => t.type === "placeholder");
  const numbered = marks.filter((m) => m.n !== null);
  const positional = marks.filter((m) => m.n === null);
  const style = numbered.length ? "$" : positional.length ? "?" : null;
  let needed = 0;
  if (numbered.length && positional.length) {
    problems.push({ level: "error", code: "mixed", message: "Use either $1, $2 … or ?, not both." });
  } else if (numbered.length) {
    needed = Math.max(...numbered.map((m) => m.n));
    const seen = new Set(numbered.map((m) => m.n));
    const gaps = Array.from({ length: needed }, (_, k) => k + 1).filter((n) => !seen.has(n));
    if (gaps.length) problems.push({ level: "warn", code: "gap", message: `${gaps.map((n) => `$${n}`).join(", ")} ${gaps.length === 1 ? "is" : "are"} never used.` });
    if (numbered.some((m) => m.n === 0)) problems.push({ level: "error", code: "zero", message: "Placeholders start at $1." });
  } else {
    needed = positional.length;
  }
  const count = Array.isArray(params) ? params.length : params == null ? 0 : -1;
  if (count === -1) {
    problems.push({ level: "error", code: "params_shape", message: "Parameters must be a list of values." });
  } else if (needed > count) {
    problems.push({ level: "error", code: "missing_params", message: `The query needs ${needed} parameter${needed === 1 ? "" : "s"}; ${count === 0 ? "none are set" : `only ${count} ${count === 1 ? "is" : "are"} set`}.`, fix: "add_params" });
  } else if (count > needed) {
    problems.push({ level: "warn", code: "extra_params", message: `${count - needed} parameter${count - needed === 1 ? " is" : "s are"} not used by the query.`, fix: "trim_params" });
  }

  // templates in the text are pasted in before it runs: injection
  const pasted = tokens.filter((t) => t.type === "template" || (t.type === "string" && t.templates?.length));
  if (pasted.length) {
    problems.push({
      level: "warn",
      code: "template",
      message: `${pasted.length === 1 ? "A value is" : `${pasted.length} values are`} pasted into the SQL with {{ }}. Anyone who controls ${pasted.length === 1 ? "it" : "them"} can change the query. Pass ${pasted.length === 1 ? "it" : "them"} as ${pasted.length === 1 ? "a parameter" : "parameters"} instead.`,
      fix: "to_params",
    });
  }

  // tables that are not in this environment
  if (tables && !write) {
    const known = new Set(tables.map((t) => t.toLowerCase()));
    const unknown = [...new Set(tablesIn(tokens).map((u) => u.name).filter((n) => !known.has(n.toLowerCase()) && !n.includes("{")))];
    if (unknown.length) problems.push({ level: "info", code: "unknown_table", message: `${unknown.map((n) => `“${n}”`).join(", ")} ${unknown.length === 1 ? "is not a table" : "are not tables"} in this environment.` });
  }

  // a list read with no LIMIT can return a lot
  const words = code.filter((t) => t.type === "word").map((t) => t.text.toLowerCase());
  const aggregate = words.some((w) => ["count", "sum", "avg", "min", "max", "exists"].includes(w));
  if (first?.text.toLowerCase() === "select" && !write && !words.includes("limit") && !aggregate && words.includes("from")) {
    problems.push({ level: "info", code: "no_limit", message: "No LIMIT: every matching row comes back. Add one if the table can grow." });
  }

  return { problems, needed, style };
}

/** Templates written into the SQL moved into parameters: each becomes a placeholder and its value joins the list, in order. */
export function templatesToParams(sql, params = []) {
  const { tokens } = scan(sql);
  const list = Array.isArray(params) ? [...params] : [];
  const numbered = tokens.some((t) => t.type === "placeholder" && t.n !== null);
  const positional = tokens.some((t) => t.type === "placeholder" && t.n === null);
  let out = "";
  if (numbered || !positional) {
    // $n: new ones are numbered after the highest used
    let next = Math.max(list.length, ...tokens.filter((t) => t.type === "placeholder" && t.n).map((t) => t.n), 0);
    for (const t of tokens) {
      if (t.type === "template") { next += 1; list[next - 1] = t.text; out += `$${next}`; }
      else if (t.type === "string" && t.templates?.length) { next += 1; list[next - 1] = t.text.slice(1, -1).replace(/''/g, "'"); out += `$${next}`; }
      else out += t.text;
    }
    return { sql: out, params: list };
  }
  // ?: positions matter, so the list is rebuilt in the order the marks appear
  const old = [...list];
  const rebuilt = [];
  for (const t of tokens) {
    if (t.type === "placeholder") { rebuilt.push(old.shift()); out += "?"; }
    else if (t.type === "template") { rebuilt.push(t.text); out += "?"; }
    else if (t.type === "string" && t.templates?.length) { rebuilt.push(t.text.slice(1, -1).replace(/''/g, "'")); out += "?"; }
    else out += t.text;
  }
  return { sql: out, params: [...rebuilt, ...old] };
}

/** Keywords that are functions: their ( follows with no space, COUNT(*) not COUNT (*). */
const FUNCTIONS = new Set(["count", "sum", "avg", "min", "max", "coalesce", "cast", "extract", "now", "lower", "upper", "trim", "length", "date", "exists"]);

const CLAUSES = [
  ["select"], ["from"], ["where"], ["group", "by"], ["order", "by"], ["having"], ["limit"], ["offset"], ["union"], ["returning"],
  ["left", "join"], ["right", "join"], ["inner", "join"], ["full", "join"], ["cross", "join"], ["join"], ["with"],
];
/** SQL tidied: keywords in capitals, one clause per line, AND and OR indented under WHERE. Strings, names and templates are left as they are. */
export function formatSql(sql) {
  const { tokens, problems } = scan(sql);
  if (problems.some((p) => p.code.startsWith("open"))) return sql;
  const code = tokens.filter((t) => t.type !== "space");
  let out = "";
  let depth = 0;
  for (let k = 0; k < code.length; k += 1) {
    const t = code[k];
    const lower = t.type === "word" ? t.text.toLowerCase() : null;
    const clause = lower && depth === 0 && CLAUSES.find((c) => c.every((w, n) => code[k + n]?.type === "word" && code[k + n].text.toLowerCase() === w));
    const prev = code[k - 1];
    const tight = !prev || prev.text === "(" || t.text === ")" || t.text === "," || t.text === "." || prev.text === "." || t.text === ";" || (t.text === "(" && prev.type === "word" && (!SQL_WORDS.has(prev.text.toLowerCase()) || FUNCTIONS.has(prev.text.toLowerCase())));
    if (clause && out) out = out.replace(/[ \t]+$/, "") + "\n";
    else if (lower && depth === 0 && (lower === "and" || lower === "or") && out) out = out.replace(/[ \t]+$/, "") + "\n  ";
    else if (t.type === "comment") out += (out && !out.endsWith("\n") ? " " : "");
    else if (!tight && out && !out.endsWith("\n") && !out.endsWith("  ")) out += " ";
    out += lower && SQL_WORDS.has(lower) ? t.text.toUpperCase() : t.text;
    if (t.type === "comment" && t.text.startsWith("--")) out += "\n";
    if (t.text === "(") depth += 1;
    if (t.text === ")") depth = Math.max(0, depth - 1);
  }
  return out.trim();
}
