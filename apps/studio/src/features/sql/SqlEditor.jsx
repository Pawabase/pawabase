// The SQL editor: a schema browser, an editor that completes table and column names, saved queries shared with the
// team, a per-person history, EXPLAIN, and results you can copy or download.
//
// Laid out as one workbench that fills the page: the schema panel down the left, and on the right a toolbar, the editor
// (highlighted, with line numbers), a status line, and the results under a split you can drag.

import { router } from "@/app/core/nav";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import SqlBuilder from "@/features/sql/components/SqlBuilder";
import { Icon } from "@/shared/components/icons";
import { Alert, Badge, Button, cn, ExportMenu, Field, Modal, useAction, useToast, when } from "@/shared/components/ui";
import { del, get, post, put, useApi } from "@/app/core/api";
import { highlight } from "@/features/sql/lib/sql";

/** Colours of the result grid's cell kinds and the suggestion kinds. */
const CELL = { null: "italic text-faint", num: "text-right text-info", bool: "text-brand-fg", json: "text-muted" };
const KIND = { table: "bg-brand-soft text-brand-fg", column: "bg-info-soft text-info", keyword: "bg-sunken text-muted" };

const KEYWORDS = [
  "SELECT", "FROM", "WHERE", "GROUP BY", "ORDER BY", "LIMIT", "OFFSET", "JOIN", "LEFT JOIN", "INNER JOIN", "ON", "AND", "OR", "NOT",
  "AS", "DISTINCT", "COUNT(*)", "SUM(", "AVG(", "MIN(", "MAX(", "IN", "LIKE", "IS NULL", "IS NOT NULL", "BETWEEN", "HAVING", "CASE WHEN",
  "INSERT INTO", "UPDATE", "SET", "DELETE FROM", "VALUES", "DESC", "ASC", "UNION ALL", "EXISTS",
];
const AFTER_TABLE = /\b(from|join|into|update|table)\s+$/i;
const SHOWN = 500;
const EDITOR_MIN = 120;
const EDITOR_DEFAULT = 240;
const MAX_TABS = 12;

const quoteIdent = (dialect, name) => (/^[a-z_][a-z0-9_]*$/.test(name) ? name : dialect === "mysql" ? `\`${name}\`` : `"${name}"`);

function historyKey(env) { return `pawabase.sql.history.${env}`; }
function readHistory(env) {
  try { return JSON.parse(localStorage.getItem(historyKey(env)) || "[]"); } catch { return []; }
}
function writeHistory(env, entries) {
  try { localStorage.setItem(historyKey(env), JSON.stringify(entries.slice(0, 40))); } catch { /* private mode: history just isn't kept */ }
}
function tabsKey(env) { return `pawabase.sql.tabs.${env}`; }
/** The open tabs, as they were left in this browser: each one's SQL and the saved query it holds. Results are not kept. */
function readTabs(env) {
  try {
    const kept = JSON.parse(localStorage.getItem(tabsKey(env)) || "null");
    if (!kept?.tabs?.length) return null;
    return { tabs: kept.tabs.slice(0, MAX_TABS).map((t) => blankTab(t)), current: kept.current };
  } catch { return null; }
}
function writeTabs(env, tabs, current) {
  const kept = tabs.map(({ id, name, sql, seed, active }) => ({ id, name, sql, seed, active: active ? { id: active.id, name: active.name, description: active.description, sql: active.sql } : null }));
  try { localStorage.setItem(tabsKey(env), JSON.stringify({ tabs: kept, current })); } catch { /* not remembered */ }
}
let tabSerial = 0;
/** One editor tab. ``seed`` is the SQL it opened with: a tab still holding only that may be reused by the next table you open. */
function blankTab(from = {}) {
  return { id: from.id || `t${Date.now().toString(36)}${(tabSerial++).toString(36)}`, name: from.name || "", sql: from.sql ?? "", seed: from.seed ?? from.sql ?? "", active: from.active || null,
    result: null, error: null, busy: false, shown: SHOWN, allowWrite: false };
}
const tabTitle = (tab, index) => tab.active?.name || tab.name || `Query ${index + 1}`;

function readHeight() {
  try { return Math.max(EDITOR_MIN, Number(localStorage.getItem("pawabase.sql.editor")) || EDITOR_DEFAULT); } catch { return EDITOR_DEFAULT; }
}

function csvOf(columns, rows) {
  const cell = (v) => {
    if (v === null || v === undefined) return "";
    const text = typeof v === "object" ? JSON.stringify(v) : String(v);
    return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  return [columns.map(cell).join(","), ...rows.map((row) => columns.map((c) => cell(row[c])).join(","))].join("\n");
}

function download(filename, text, type) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  a.click();
  URL.revokeObjectURL(url);
}

/** The word being typed at the caret, and the text before it. */
function wordAt(text, caret) {
  const before = text.slice(0, caret);
  const match = /[A-Za-z_][\w$]*$/.exec(before);
  const word = match ? match[0] : "";
  return { word, start: caret - word.length, before: before.slice(0, caret - word.length) };
}

// highlighting comes from lib/sql.jsx (shared with the flow editor's SQL block)

function cellText(value) {
  if (value === null || value === undefined) return null;
  if (typeof value === "object") return JSON.stringify(value);
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

/** Query results as a dense grid: row numbers, a sticky header, NULL shown as NULL. */
function ResultGrid({ columns, rows }) {
  return (
    <div className="min-h-0 flex-1 overflow-auto bg-surface [&_table]:w-max [&_table]:min-w-full [&_table]:font-mono [&_table]:text-ui-sm [&_table]:leading-[1.4] [&_:is(th,td)]:h-8 [&_:is(th,td)]:max-w-[360px] [&_:is(th,td)]:truncate [&_:is(th,td)]:border-r [&_:is(th,td)]:border-b [&_:is(th,td)]:border-line [&_:is(th,td)]:px-3.5 [&_th]:font-sans [&_th]:text-caption [&_th]:text-muted [&_tbody_tr:last-child_td]:border-b">
      <table>
        <thead>
          <tr>
            <th className="sticky left-0 z-1 w-[1%] min-w-12 bg-raised! px-2.5! text-right text-2xs text-faint! in-[thead]:z-3 in-[tr:hover]:text-fg!" aria-label="Row" />
            {columns.map((c) => <th key={c}>{c}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={index}>
              <td className="sticky left-0 z-1 w-[1%] min-w-12 bg-raised! px-2.5! text-right text-2xs text-faint! in-[thead]:z-3 in-[tr:hover]:text-fg!">{index + 1}</td>
              {columns.map((c) => {
                const text = cellText(row[c]);
                const kind = text === null ? "null" : typeof row[c] === "number" ? "num" : typeof row[c] === "boolean" ? "bool" : typeof row[c] === "object" ? "json" : "";
                return <td key={c} className={CELL[kind]} title={text && text.length > 48 ? text : undefined}>{text === null ? "NULL" : text}</td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function SqlEditor({ env, base, tables, dialect, actions }) {
  const toast = useToast();
  const [run] = useAction();
  // ── tabs: each holds its own SQL, results and saved query; the schema panel on the left is shared by all of them ──
  const [{ tabs, current }, setTabState] = useState(() => {
    const kept = readTabs(env);
    if (kept) return { tabs: kept.tabs, current: kept.tabs.some((t) => t.id === kept.current) ? kept.current : kept.tabs[0].id };
    const first = blankTab({ sql: tables[0] ? `SELECT *\nFROM ${quoteIdent(dialect, tables[0].name)}\nLIMIT 100;` : "SELECT 1 AS ok;" });
    return { tabs: [first], current: first.id };
  });
  const tabIndex = Math.max(0, tabs.findIndex((t) => t.id === current));
  const tab = tabs[tabIndex];
  useEffect(() => { writeTabs(env, tabs, current); }, [env, tabs, current]);
  /** Change one tab (the current one unless named), even after the user has moved to another: a query keeps writing into the tab that ran it. */
  const patchTab = useCallback((id, changes) => setTabState((state) => ({
    ...state,
    tabs: state.tabs.map((t) => (t.id === id ? { ...t, ...(typeof changes === "function" ? changes(t) : changes) } : t)),
  })), []);
  const tabId = tab.id;
  const setFor = (key) => (value) => patchTab(tabId, (t) => ({ [key]: typeof value === "function" ? value(t[key]) : value }));
  const { sql, busy, allowWrite, result, error, active, shown } = tab;
  const setSql = setFor("sql");
  const setAllowWrite = setFor("allowWrite");
  const setResult = setFor("result");
  const setError = setFor("error");
  const setActive = setFor("active"); // the saved query loaded in the tab
  const setShown = setFor("shown");
  const openTab = (from = {}) => {
    const next = blankTab(from);
    setTabState((state) => ({ tabs: [...state.tabs, next].slice(-MAX_TABS), current: next.id }));
    requestAnimationFrame(() => area.current?.focus());
    return next;
  };
  const closeTab = (id) => setTabState((state) => {
    const at = state.tabs.findIndex((t) => t.id === id);
    const rest = state.tabs.filter((t) => t.id !== id);
    if (!rest.length) { const fresh = blankTab(); return { tabs: [fresh], current: fresh.id }; }
    return { tabs: rest, current: state.current === id ? rest[Math.min(at, rest.length - 1)].id : state.current };
  });
  const showTab = (id) => setTabState((state) => ({ ...state, current: id }));
  /** Put SQL in front of the user: in this tab if it holds nothing of theirs yet (not edited, not run), otherwise in a new one. */
  const openSql = (text, extra = {}) => {
    if (!tab.busy && !tab.result && !tab.error && (tab.sql.trim() === "" || (tab.sql === tab.seed && !tab.active))) {
      patchTab(tabId, { sql: text, seed: text, result: null, error: null, shown: SHOWN, active: null, ...extra });
      requestAnimationFrame(() => area.current?.focus());
    } else {
      openTab({ sql: text, seed: text, ...extra });
    }
  };

  const [builder, setBuilder] = useState(false);
  const [analyze, setAnalyze] = useState(false);
  const [side, setSide] = useState("schema");
  const [history, setHistory] = useState(() => readHistory(env));
  const [saving, setSaving] = useState(false);
  const [filter, setFilter] = useState("");
  const [caret, setCaret] = useState(0);
  const [pick, setPick] = useState(0);
  const [dismissed, setDismissed] = useState(true);
  const [height, setHeight] = useState(readHeight);
  const area = useRef(null);
  const layer = useRef(null);
  const gutter = useRef(null);
  const saved = useApi(`${base}/queries`);

  // ── schema: columns are fetched when a table is opened or used in the query ──
  const [columns, setColumns] = useState({});
  const asked = useRef(new Set());
  const columnsOf = useCallback((table) => {
    if (asked.current.has(table)) return;
    asked.current.add(table);
    get(`${base}/tables/${encodeURIComponent(table)}`)
      .then((info) => setColumns((c) => ({ ...c, [table]: info.columns || [] })))
      .catch(() => setColumns((c) => ({ ...c, [table]: [] })));
  }, [base]);
  const [open, setOpen] = useState({});
  const names = useMemo(() => tables.map((t) => t.name), [tables]);
  useEffect(() => {
    // Tables the query names get their columns loaded, so completion knows them.
    const used = [...sql.matchAll(/\b(?:from|join|update|into)\s+["`]?([A-Za-z_][\w$]*)/gi)].map((m) => m[1]);
    used.filter((t) => names.includes(t)).forEach(columnsOf);
  }, [sql, names, columnsOf]);

  // ── completion ──
  const suggestions = useMemo(() => {
    const { word, before } = wordAt(sql, caret);
    if (dismissed) return [];
    const dotted = /([A-Za-z_][\w$]*)\.$/.exec(before);
    if (!word && !dotted) return [];
    if (!dotted && word.length < 2) return [];
    const lower = word.toLowerCase();
    const starts = (s) => s.toLowerCase().startsWith(lower) && s.toLowerCase() !== lower;
    if (dotted) return (columns[dotted[1]] || []).map((c) => c.name).filter((n) => !word || starts(n)).slice(0, 10).map((v) => ({ value: v, kind: "column" }));
    const used = [...new Set([...sql.matchAll(/\b(?:from|join|update|into)\s+["`]?([A-Za-z_][\w$]*)/gi)].map((m) => m[1]))];
    const cols = used.flatMap((t) => (columns[t] || []).map((c) => ({ value: c.name, kind: "column", note: t })));
    const tabs = names.map((value) => ({ value, kind: "table" }));
    const keys = KEYWORDS.map((value) => ({ value, kind: "keyword" }));
    const pool = AFTER_TABLE.test(before) ? tabs : [...cols, ...tabs, ...keys];
    const seen = new Set();
    return pool.filter((s) => starts(s.value) && !seen.has(s.value) && seen.add(s.value)).slice(0, 8);
  }, [sql, caret, columns, names, dismissed]);
  useEffect(() => { setPick(0); }, [suggestions.length]);

  const insert = (text, replaceWord = false) => {
    const el = area.current;
    const start = el ? el.selectionStart : sql.length;
    const end = el ? el.selectionEnd : sql.length;
    const from = replaceWord ? wordAt(sql, start).start : start;
    const next = sql.slice(0, from) + text + sql.slice(end);
    setSql(next);
    setDismissed(false);
    requestAnimationFrame(() => {
      if (!el) return;
      el.focus();
      const at = from + text.length;
      el.setSelectionRange(at, at);
      setCaret(at);
    });
  };

  // ── running ──
  const statement = () => {
    const el = area.current;
    const selected = el && el.selectionStart !== el.selectionEnd ? sql.slice(el.selectionStart, el.selectionEnd) : sql;
    return selected.trim().replace(/;\s*$/, "");
  };
  const remember = (entry) => {
    const next = [entry, ...history.filter((h) => h.sql !== entry.sql)].slice(0, 40);
    setHistory(next);
    writeHistory(env, next);
  };
  const execute = async (text = statement(), explain = false) => {
    if (!text) return;
    const started = performance.now();
    const prefix = !explain ? "" : dialect === "sqlite" ? "EXPLAIN QUERY PLAN " : analyze ? "EXPLAIN ANALYZE " : "EXPLAIN ";
    const ran = tabId;
    patchTab(ran, { busy: true, error: null });
    try {
      const answer = await post(`${base}/query`, { sql: prefix + text, allow_write: allowWrite && !explain });
      const ms = Math.round(performance.now() - started);
      patchTab(ran, { result: { ...answer, ms, explain, sql: prefix + text }, shown: SHOWN });
      remember({ sql: text, at: new Date().toISOString(), ms, rows: answer.rows?.length ?? null, affected: answer.affected ?? null });
    } catch (e) {
      patchTab(ran, { result: null, error: e.message });
    } finally {
      patchTab(ran, { busy: false });
    }
  };

  const onKeyDown = (e) => {
    const mod = e.metaKey || e.ctrlKey;
    if (mod && e.key === "Enter") { e.preventDefault(); execute(); return; }
    if (mod && e.key.toLowerCase() === "s") { e.preventDefault(); setSaving(true); return; }
    if (suggestions.length) {
      if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) { e.preventDefault(); insert(suggestions[pick].value, true); return; }
      if (e.key === "ArrowDown") { e.preventDefault(); setPick((p) => (p + 1) % suggestions.length); return; }
      if (e.key === "ArrowUp") { e.preventDefault(); setPick((p) => (p - 1 + suggestions.length) % suggestions.length); return; }
      if (e.key === "Escape") { e.preventDefault(); setDismissed(true); return; }
    }
    if (e.key === "Tab" && !e.shiftKey) { e.preventDefault(); insert("  "); }
  };

  // the highlight layer and the line numbers follow the textarea's scroll
  const syncScroll = () => {
    const el = area.current;
    if (!el) return;
    if (layer.current) { layer.current.scrollTop = el.scrollTop; layer.current.scrollLeft = el.scrollLeft; }
    if (gutter.current) gutter.current.scrollTop = el.scrollTop;
  };

  // the split between editor and results: drag the handle; the height is remembered
  const startDrag = (event) => {
    event.preventDefault();
    const startY = event.clientY;
    const startHeight = height;
    let latest = startHeight;
    const move = (e) => {
      latest = Math.max(EDITOR_MIN, Math.min(window.innerHeight - 260, startHeight + e.clientY - startY));
      setHeight(latest);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      try { localStorage.setItem("pawabase.sql.editor", String(Math.round(latest))); } catch { /* not remembered */ }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  // ── saved queries ──
  const load = (query) => {
    const open = tabs.find((t) => t.active?.id === query.id);
    if (open) showTab(open.id);
    else openSql(query.sql, { active: query });
  };
  const reuse = (entry) => { setSql(entry.sql); setActive(null); };
  const removeSaved = async (query) => {
    if (!confirm(`Delete the saved query “${query.name}”?`)) return;
    if (await run(() => del(`${base}/queries/${query.id}`), "Query deleted")) {
      setTabState((state) => ({ ...state, tabs: state.tabs.map((t) => (t.active?.id === query.id ? { ...t, active: null } : t)) }));
      saved.reload();
    }
  };

  const rows = result?.rows || [];
  const cols = rows.length ? Object.keys(rows[0]) : [];
  const planText = result?.explain && cols.length === 1 ? rows.map((r) => r[cols[0]]).join("\n") : null;
  const shownRows = rows.slice(0, shown);
  const visible = tables.filter((t) => !filter || t.name.toLowerCase().includes(filter.toLowerCase()));
  const lines = sql.split("\n").length;
  const before = sql.slice(0, caret);
  const line = before.split("\n").length;
  const column = caret - before.lastIndexOf("\n");
  const savedCount = saved.data?.data?.length || 0;
  const sideTabs = [["schema", "Schema", tables.length], ["saved", "Saved", savedCount], ["history", "History", history.length]];

  return (
    <div className="grid min-h-0 flex-auto grid-cols-[264px_minmax(0,1fr)] bg-canvas max-search:grid-cols-[minmax(0,1fr)] max-search:grid-rows-[auto_minmax(0,1fr)]">
      <aside className="flex min-h-0 min-w-0 flex-col border-r border-line bg-chrome max-search:max-h-60 max-search:border-r-0 max-search:border-b" aria-label="Schema, saved queries and history">
        <div className="flex flex-none gap-[18px] border-b border-line px-4 [&_button]:relative [&_button]:inline-flex [&_button]:h-[42px] [&_button]:items-center [&_button]:gap-1.5 [&_button]:px-px [&_button]:text-ui-sm [&_button]:font-medium-plus [&_button]:text-muted [&_button:hover]:text-fg [&_button.active]:font-semibold [&_button.active]:text-fg [&_button.active]:after:absolute [&_button.active]:after:inset-x-0 [&_button.active]:after:-bottom-px [&_button.active]:after:h-0.5 [&_button.active]:after:rounded-t-[2px] [&_button.active]:after:bg-brand [&_span]:rounded-full [&_span]:bg-sunken [&_span]:px-1.5 [&_span]:text-2xs [&_span]:leading-[17px] [&_span]:font-semibold [&_span]:text-faint" role="tablist">
          {sideTabs.map(([key, label, count]) => (
            <button key={key} type="button" role="tab" aria-selected={side === key} className={side === key ? "active" : ""} onClick={() => setSide(key)}>
              {label}{count > 0 && <span>{count}</span>}
            </button>
          ))}
        </div>

        {side === "schema" && (
          <>
            <label className="mx-3 mt-3 mb-1.5 flex h-[30px] flex-none items-center gap-2 rounded-control border border-line-strong bg-surface px-2.5 text-faint focus-within:border-brand [&_input]:h-full [&_input]:min-h-0 [&_input]:min-w-0 [&_input]:flex-1 [&_input]:border-0 [&_input]:bg-transparent [&_input]:p-0 [&_input]:text-ui-sm [&_input]:text-fg [&_input]:shadow-none [&_input:focus]:ring-0 [&_input:focus]:shadow-none">
              <Icon name="search" size={14} />
              <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Find a table" aria-label="Find a table" />
            </label>
            <div className="flex min-h-0 flex-1 flex-col gap-px overflow-y-auto px-2 pt-1 pb-3">
              {visible.length === 0 && <p className="mx-2 my-3.5 text-ui-sm leading-normal text-muted">{tables.length ? "No table matches." : "This database has no tables yet."}</p>}
              {visible.map((t) => (
                <div key={t.name} className={` ${open[t.name] ? "open" : ""}`}>
                  <div className="flex min-w-0 items-center rounded-chip hover:bg-hover">
                    <button type="button" className="grid h-7 w-[22px] flex-none place-items-center rounded-chip text-faint [&_svg]:transition-transform [&_svg]:duration-150 in-[.open]:[&_svg]:rotate-90" onClick={() => { setOpen((o) => ({ ...o, [t.name]: !o[t.name] })); columnsOf(t.name); }} aria-label={open[t.name] ? `Collapse ${t.name}` : `Expand ${t.name}`} aria-expanded={!!open[t.name]}>
                      <Icon name="chevronRight" size={12} />
                    </button>
                    <button type="button" className="group/name flex h-7 min-w-0 flex-1 items-center gap-2 pr-1.5 pl-0.5 text-left font-mono text-ui-sm text-fg [&_svg]:flex-none [&_svg]:text-faint hover:[&_svg]:text-brand [&_span]:truncate" title={`Query ${t.name}`} onClick={() => { openSql(`SELECT *\nFROM ${quoteIdent(dialect, t.name)}\nLIMIT 100;`, { name: t.name }); columnsOf(t.name); }}>
                      <Icon name="columns" size={14} />
                      <span>{t.name}</span>
                    </button>
                    {t.resource && <span className="mr-1.5 flex-none rounded-hair bg-brand-soft px-[5px] text-3xs leading-4 font-bold tracking-[0.04em] text-brand-fg" title="This table backs an API resource">API</span>}
                  </div>
                  {open[t.name] && (
                    <ul className="mb-1 ml-[21px] animate-enter border-l border-line py-0.5 pl-2 [&_button]:flex [&_button]:w-full [&_button]:items-baseline [&_button]:justify-between [&_button]:gap-2.5 [&_button]:rounded-chip [&_button]:px-2 [&_button]:py-[3px] [&_button]:text-left [&_button]:font-mono [&_button]:text-xs [&_button]:text-fg [&_button:hover]:bg-hover [&_button_span]:truncate [&_small]:flex-none [&_small]:text-2xs [&_small]:text-faint">
                      {!columns[t.name] && <li className="px-2 py-[3px] text-xs text-faint">Loading columns…</li>}
                      {columns[t.name]?.length === 0 && <li className="px-2 py-[3px] text-xs text-faint">No columns.</li>}
                      {(columns[t.name] || []).map((c) => (
                        <li key={c.name}>
                          <button type="button" onClick={() => insert(quoteIdent(dialect, c.name))} title={`Insert ${c.name}`}>
                            <span>{c.name}</span><small>{c.type}</small>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ))}
            </div>
          </>
        )}

        {side === "saved" && (
          <div className="flex min-h-0 flex-1 flex-col gap-px overflow-y-auto px-2 pt-1 pb-3">
            {savedCount === 0 && <p className="mx-2 my-3.5 text-ui-sm leading-normal text-muted">Queries you save are shared with everyone who manages this environment. Press ⌘S to save one.</p>}
            {(saved.data?.data || []).map((q) => (
              <div key={q.id} className={`group/item flex items-center gap-0.5 rounded-control transition-colors hover:bg-hover [&.on]:bg-press ${active?.id === q.id ? "on" : ""}`}>
                <button type="button" className="flex min-w-0 flex-1 flex-col gap-0.5 px-2.5 py-[7px] text-left text-fg [&_b]:truncate [&_b]:text-ui-sm [&_b]:font-medium-plus [&_b.font-mono]:text-caption [&_b.font-mono]:font-book [&_small]:truncate [&_small]:text-caption [&_small]:text-faint" onClick={() => load(q)}>
                  <b>{q.name}</b>
                  <small>{q.description || q.sql.replace(/\s+/g, " ").slice(0, 60)}</small>
                </button>
                <button type="button" className="mr-1 grid size-[26px] place-items-center rounded-chip text-faint opacity-0 transition-opacity group-hover/item:opacity-100 hover:bg-hover hover:text-danger focus-visible:opacity-100" aria-label={`Delete ${q.name}`} onClick={() => removeSaved(q)}><Icon name="trash" size={13} /></button>
              </div>
            ))}
          </div>
        )}

        {side === "history" && (
          <div className="flex min-h-0 flex-1 flex-col gap-px overflow-y-auto px-2 pt-1 pb-3">
            {history.length === 0 && <p className="mx-2 my-3.5 text-ui-sm leading-normal text-muted">Queries you run appear here. They stay in this browser.</p>}
            {history.map((h) => (
              <div key={h.at + h.sql} className="group/item flex items-center gap-0.5 rounded-control transition-colors hover:bg-hover [&.on]:bg-press">
                <button type="button" className="flex min-w-0 flex-1 flex-col gap-0.5 px-2.5 py-[7px] text-left text-fg [&_b]:truncate [&_b]:text-ui-sm [&_b]:font-medium-plus [&_b.font-mono]:text-caption [&_b.font-mono]:font-book [&_small]:truncate [&_small]:text-caption [&_small]:text-faint" onClick={() => reuse(h)}>
                  <b className="font-mono">{h.sql.replace(/\s+/g, " ").slice(0, 70)}</b>
                  <small>{when(h.at)} · {h.ms} ms{h.rows !== null ? ` · ${h.rows} row${h.rows === 1 ? "" : "s"}` : h.affected !== null ? ` · ${h.affected} affected` : ""}</small>
                </button>
              </div>
            ))}
            {history.length > 0 && <div className="px-1 pt-2"><Button size="sm" variant="ghost" onClick={() => { setHistory([]); writeHistory(env, []); }}>Clear history</Button></div>}
          </div>
        )}

        <div className="flex h-9 flex-none items-center justify-between gap-2 border-t border-line px-4 text-caption text-faint">
          <span>{tables.length} table{tables.length === 1 ? "" : "s"}</span>
          {dialect && <span className="rounded-full border border-line-strong px-[7px] py-px font-mono text-2xs text-muted">{dialect}</span>}
        </div>
      </aside>

      <section className="flex min-h-0 min-w-0 flex-col" aria-label="Query">
        <div className="flex h-10 flex-none items-stretch border-b border-line bg-chrome" role="tablist" aria-label="Query tabs">
          <div className="flex min-w-0 items-stretch overflow-x-auto [scrollbar-width:none]">
            {tabs.map((t, i) => (
              <div key={t.id} className={cn("group/tab relative flex max-w-[220px] min-w-[120px] flex-none items-center border-r border-line text-ui-sm text-muted transition-colors hover:bg-hover hover:text-fg",
                t.id === tab.id && "bg-canvas text-fg after:absolute after:inset-x-0 after:top-0 after:h-0.5 after:bg-brand")}
                onAuxClick={(e) => { if (e.button === 1) { e.preventDefault(); closeTab(t.id); } }}>
                <button type="button" role="tab" aria-selected={t.id === tab.id} className="flex h-full min-w-0 flex-1 items-center gap-2 pr-1 pl-3.5 text-left" onClick={() => showTab(t.id)} title={tabTitle(t, i)}>
                  {t.busy ? <i className="size-1.5 flex-none animate-breathe rounded-full bg-brand" /> : <Icon name={t.active ? "check" : "database"} size={13} className="flex-none text-faint" />}
                  <span className="truncate">{tabTitle(t, i)}</span>
                </button>
                <button type="button" className={cn("mr-1.5 grid size-5 flex-none place-items-center rounded-chip text-faint hover:bg-press hover:text-fg", t.id !== tab.id && "opacity-0 group-hover/tab:opacity-100 focus-visible:opacity-100")} aria-label={`Close ${tabTitle(t, i)}`} onClick={() => closeTab(t.id)}><Icon name="x" size={12} /></button>
              </div>
            ))}
          </div>
          <button type="button" className="grid w-10 flex-none place-items-center text-faint transition-colors hover:bg-hover hover:text-fg disabled:opacity-40" aria-label="New query tab" title={tabs.length >= MAX_TABS ? `Up to ${MAX_TABS} tabs` : "New query tab"} disabled={tabs.length >= MAX_TABS} onClick={() => openTab({ sql: "" })}><Icon name="plus" size={15} /></button>
          <i className="flex-1" />
        </div>
        <header className="flex min-h-[52px] flex-none flex-wrap items-center justify-between gap-3 border-b border-line bg-chrome px-4 py-2">
          <div className="flex min-w-0 items-center gap-2 text-muted [&_b]:truncate [&_b]:text-body [&_b]:font-semibold [&_b]:text-fg">
            <b>{tabTitle(tab, tabIndex)}</b>
            {active && <Badge tone="brand">Saved</Badge>}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <label className={`group/toggle relative inline-flex h-control-sm cursor-pointer items-center gap-2 rounded-control px-2 text-ui-sm font-medium-plus whitespace-nowrap text-muted select-none hover:bg-hover hover:text-fg [&.on]:text-warn [&_input]:pointer-events-none [&_input]:absolute [&_input]:opacity-0 ${allowWrite ? "on" : ""}`} title="Let this query change data (INSERT, UPDATE, DELETE)">
              <input type="checkbox" checked={allowWrite} onChange={(e) => setAllowWrite(e.target.checked)} />
              <span className="relative h-[15px] w-[26px] rounded-full bg-line-strong transition-colors in-[.on]:bg-warn after:absolute after:top-0.5 after:left-0.5 after:size-[11px] after:rounded-full after:bg-white after:transition-transform in-[.on]:after:translate-x-[11px]" />
              Allow writes
            </label>
            <span className="mx-1 h-[18px] w-px bg-line-strong" />
            <Button size="sm" variant="ghost" aria-pressed={builder} onClick={() => setBuilder(!builder)}><Icon name="sparkle" size={14} />Builder</Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => execute(undefined, true)} title="Show how the database would run this query"><Icon name="search" size={14} />Explain</Button>
            <Button size="sm" onClick={() => setSaving(true)}><Icon name="check" size={14} />{active ? "Update" : "Save"}</Button>
            {actions}
            <Button size="sm" variant="primary" disabled={busy} onClick={() => execute()} title="Run (⌘ or Ctrl + Enter)">
              <Icon name="play" size={14} />{busy ? "Running…" : "Run"}<kbd className="ml-1 h-[18px] min-w-0 rounded-hair border-0! bg-white/20! px-[5px] text-2xs text-inherit!">⌘↵</kbd>
            </Button>
          </div>
        </header>

        {builder && (
          <div className="flex max-h-[40vh] flex-none flex-col gap-2.5 overflow-auto border-b border-line bg-surface px-4 py-3.5">
            <SqlBuilder base={base} tables={tables} dialect={dialect} initialTable={null} onSql={(text) => { setSql(text); }} onWrites={(writes) => setAllowWrite(writes)} />
            <p className="text-ui-sm leading-normal text-muted">Each click rewrites the SQL below. Edit it by hand any time; the next click in the builder replaces your edits.</p>
          </div>
        )}

        <div className="group/editor relative grid min-h-[120px] flex-none grid-cols-[auto_minmax(0,1fr)] bg-surface" style={{ height }}>
          <div className="min-w-12 overflow-hidden border-r border-line bg-surface py-3.5 text-right font-mono text-ui-sm leading-[21px] text-faint select-none group-focus-within/editor:text-[color-mix(in_srgb,var(--color-faint)_85%,var(--color-fg))] [&_span]:block [&_span]:pr-3 [&_span]:pl-3.5 [&_span.on]:text-fg" ref={gutter} aria-hidden="true">
            {Array.from({ length: lines }, (_, i) => <span key={i} className={i + 1 === line ? "on" : ""}>{i + 1}</span>)}
          </div>
          <div className="relative min-h-0 min-w-0 [&_textarea]:absolute [&_textarea]:inset-0 [&_textarea]:m-0 [&_textarea]:size-full [&_textarea]:min-h-0! [&_textarea]:resize-none [&_textarea]:overflow-auto [&_textarea]:rounded-none [&_textarea]:border-0! [&_textarea]:bg-transparent! [&_textarea]:px-[18px] [&_textarea]:py-3.5 [&_textarea]:font-mono [&_textarea]:text-ui [&_textarea]:leading-[21px] [&_textarea]:tracking-normal [&_textarea]:whitespace-pre [&_textarea]:text-transparent! [&_textarea]:caret-brand [&_textarea]:shadow-none! [&_textarea]:outline-none [&_textarea]:[tab-size:2] [&_textarea::selection]:bg-brand/28 [&_textarea::selection]:text-transparent [&_textarea:focus]:ring-0">
            <pre className="pointer-events-none absolute inset-0 m-0 overflow-hidden bg-transparent px-[18px] py-3.5 font-mono text-ui leading-[21px] tracking-normal whitespace-pre text-fg [tab-size:2]" ref={layer} aria-hidden="true">{highlight(sql)}</pre>
            <textarea
              ref={area}
              value={sql}
              wrap="off"
              onChange={(e) => { setSql(e.target.value); setCaret(e.target.selectionStart); setDismissed(false); }}
              onKeyDown={onKeyDown}
              onKeyUp={(e) => { if (!["Tab", "ArrowDown", "ArrowUp", "Enter"].includes(e.key) || !suggestions.length) setCaret(e.target.selectionStart); }}
              onClick={(e) => { setCaret(e.target.selectionStart); setDismissed(true); }}
              onScroll={syncScroll}
              onBlur={() => setDismissed(true)}
              aria-label="SQL"
              spellCheck={false}
              autoCapitalize="off"
              autoComplete="off"
            />
            {suggestions.length > 0 && (
              <div className="absolute bottom-2.5 left-[18px] z-5 flex max-w-[min(420px,calc(100%-36px))] min-w-[260px] animate-drop flex-col rounded-card border border-line-strong bg-surface p-1 shadow-float [&_button]:flex [&_button]:h-7 [&_button]:items-center [&_button]:gap-2 [&_button]:rounded-chip [&_button]:pr-2 [&_button]:pl-1 [&_button]:text-left [&_button]:font-mono [&_button]:text-xs [&_button]:text-fg [&_button:hover]:bg-press [&_button.on]:bg-press [&_small]:text-2xs [&_small]:text-faint" role="listbox" aria-label="Suggestions">
                {suggestions.map((s, i) => (
                  <button key={s.value} type="button" role="option" aria-selected={i === pick} className={i === pick ? "on" : ""} onMouseDown={(e) => { e.preventDefault(); insert(s.value, true); }}>
                    <span className={cn("grid size-[18px] flex-none place-items-center rounded-hair font-sans text-3xs font-bold", KIND[s.kind])}>{s.kind === "table" ? "T" : s.kind === "column" ? "C" : "K"}</span>
                    <span className="min-w-0 flex-1 truncate">{s.value}</span>
                    {s.note && <small>{s.note}</small>}
                  </button>
                ))}
                <span className="mt-[3px] border-t border-line px-2 pt-1.5 pb-[3px] text-2xs text-faint">↑↓ to choose · Tab to insert · Esc to close</span>
              </div>
            )}
          </div>
        </div>

        <div className="flex h-[30px] flex-none items-center gap-4 overflow-hidden border-t border-line bg-surface px-4 text-caption whitespace-nowrap text-faint [&>span:first-child]:font-mono [&>span:first-child]:text-2xs [&>span:first-child]:text-muted [&_input[type=checkbox]]:size-[13px]">
          <span>Ln {line}, Col {column}</span>
          {dialect && <span>{dialect}</span>}
          <span className="min-w-0 flex-1 truncate max-search:hidden">⌘↵ runs the query, or just the selection · ⌘S saves</span>
          {dialect !== "sqlite" && (
            <label className="cursor-pointer [&_input]:size-3.5 [&_input]:accent-brand"><input type="checkbox" checked={analyze} onChange={(e) => setAnalyze(e.target.checked)} />Explain with timings</label>
          )}
        </div>

        <div className="group/split relative z-3 -mt-[3px] -mb-1 h-[7px] flex-none cursor-row-resize touch-none focus-visible:outline-none [&_span]:absolute [&_span]:inset-x-0 [&_span]:top-[3px] [&_span]:h-px [&_span]:bg-line [&_span]:transition-all hover:[&_span]:top-0.5 hover:[&_span]:h-0.5 hover:[&_span]:bg-brand focus-visible:[&_span]:top-0.5 focus-visible:[&_span]:h-0.5 focus-visible:[&_span]:bg-brand" role="separator" aria-orientation="horizontal" aria-label="Resize the editor" tabIndex={0} onPointerDown={startDrag}
          onKeyDown={(e) => {
            if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); setHeight((h) => Math.max(EDITOR_MIN, h + (e.key === "ArrowUp" ? -24 : 24))); }
          }}>
          <span />
        </div>

        <div className="flex min-h-0 flex-auto flex-col border-t border-line bg-canvas">
          <header className="flex h-[42px] flex-none items-center justify-between gap-3 border-b border-line bg-chrome pr-3 pl-4">
            <div className="flex min-w-0 items-center gap-3 [&_b]:text-ui [&_b]:font-semibold">
              <b>{result?.explain ? "Query plan" : "Results"}</b>
              {result && (
                <span className="inline-flex items-center gap-2 text-xs text-muted tabular-nums [&_i]:size-[3px] [&_i]:rounded-full [&_i]:bg-faint">
                  {result.affected !== undefined ? `${result.affected} row${result.affected === 1 ? "" : "s"} affected` : `${rows.length.toLocaleString()}${result.truncated ? "+" : ""} row${rows.length === 1 ? "" : "s"}`}
                  <i />{result.ms} ms
                </span>
              )}
              {busy && <span className="inline-flex items-center gap-2 text-xs text-muted tabular-nums [&_i]:size-[3px] [&_i]:rounded-full [&_i]:bg-faint">Running…</span>}
            </div>
            {rows.length > 0 && !planText && (
              <div className="flex items-center gap-0.5">
                <Button size="sm" variant="ghost" onClick={() => { navigator.clipboard.writeText(csvOf(cols, rows)); toast("Copied as CSV"); }}><Icon name="copy" size={13} />CSV</Button>
                <Button size="sm" variant="ghost" onClick={() => { navigator.clipboard.writeText(JSON.stringify(rows, null, 2)); toast("Copied as JSON"); }}><Icon name="copy" size={13} />JSON</Button>
                <ExportMenu size="sm" name="query-result" onExport={(format) => {
                  const day = new Date().toISOString().slice(0, 10);
                  if (format === "csv") download(`query-result-${day}.csv`, csvOf(cols, rows), "text/csv");
                  else download(`query-result-${day}.json`, JSON.stringify(rows, null, 2), "application/json");
                  toast(`Exported ${rows.length.toLocaleString()} ${rows.length === 1 ? "row" : "rows"} as ${format.toUpperCase()}`);
                }} />
              </div>
            )}
          </header>

          <div className="flex min-h-0 flex-1 flex-col overflow-auto">
            {error && (
              <div className="mx-4 mt-3.5 flex gap-2.5 rounded-card border border-danger/30 bg-danger/10 px-3.5 py-3 text-ui text-danger [&_svg]:mt-0.5 [&_svg]:flex-none [&_b]:font-semibold [&_p]:mt-[3px] [&_p]:font-mono [&_p]:text-xs [&_p]:break-words [&_p]:whitespace-pre-wrap [&_p]:text-fg" role="alert">
                <Icon name="x" size={14} />
                <div><b>The database refused the query.</b><p>{error}</p></div>
              </div>
            )}
            {result?.warnings?.map((warning, index) => (
              <Alert key={index} tone={warning.level === "error" ? "error" : warning.level === "info" ? "info" : "warn"} className="mx-4! mt-3.5! [&_ol]:mt-1.5 [&_ol]:mb-2 [&_ol]:flex [&_ol]:list-decimal [&_ol]:flex-col [&_ol]:gap-1 [&_ol]:pl-5 [&_p]:mt-1">
                <div className="flex items-center gap-2 min-w-0"><b className="flex-1 min-w-0">{warning.title}</b><Badge tone={warning.level === "error" ? "red" : warning.level === "info" ? "" : "yellow"}>{warning.level === "error" ? "Needs fixing" : warning.level === "info" ? "Good to know" : "Action needed"}</Badge></div>
                <p>{warning.message}</p>
                <ol>{warning.steps.map((step) => <li key={step}>{step}</li>)}</ol>
                {warning.action && (
                  <Button size="sm" onClick={() => {
                    const table = warning.action.table || (warning.action.type === "import" ? null : warning.action.resource);
                    router.visit(table ? `/tables?table=${encodeURIComponent(table)}&tab=columns` : `/tables`);
                  }}>{warning.action.label}</Button>
                )}
              </Alert>
            ))}
            {!result && !error && !busy && (
              <div className="flex flex-1 flex-col items-center justify-center gap-2 px-5 py-10 text-center text-ui text-muted [&_svg]:mb-1 [&_svg]:text-brand [&_b]:text-base [&_b]:font-semibold [&_b]:text-fg [&_kbd]:mx-px">
                <Icon name="play" size={18} />
                <b>Run a query to see its results</b>
                <span>Press <kbd>⌘</kbd> <kbd>↵</kbd>, or pick a table on the left to start from it.</span>
              </div>
            )}
            {result && (result.affected !== undefined ? (
              <div className="m-4 mt-3.5 flex items-center gap-2 rounded-card border border-ok/30 bg-ok/10 px-3.5 py-3 text-ui font-medium-plus text-ok"><Icon name="check" size={15} />Done. {result.affected} row{result.affected === 1 ? "" : "s"} affected.</div>
            ) : planText ? (
              <pre className="m-0 max-h-[280px] flex-1 overflow-auto bg-surface px-4 py-3.5 font-mono text-ui-sm leading-[1.6] whitespace-pre text-fg">{planText}</pre>
            ) : rows.length === 0 ? (
              <div className="flex flex-1 flex-col items-center justify-center gap-2 px-5 py-10 text-center text-ui text-muted [&_svg]:mb-1 [&_svg]:text-brand [&_b]:text-base [&_b]:font-semibold [&_b]:text-fg [&_kbd]:mx-px"><b>No rows</b><span>The query ran and matched nothing.</span></div>
            ) : (
              <>
                <ResultGrid columns={cols} rows={shownRows} />
                {(rows.length > shown || result.truncated) && (
                  <div className="flex flex-none items-center gap-3 border-t border-line bg-chrome px-4 py-2 text-xs text-muted">
                    {rows.length > shown && <Button size="sm" onClick={() => setShown(shown + SHOWN)}>Show {Math.min(SHOWN, rows.length - shown)} more</Button>}
                    <span>{Math.min(shown, rows.length).toLocaleString()} of {rows.length.toLocaleString()} shown{result.truncated ? " · the first 5,000 rows" : ""}</span>
                  </div>
                )}
              </>
            ))}
          </div>
        </div>
      </section>

      {saving && (
        <SaveModal
          base={base}
          sql={sql}
          active={active}
          onClose={() => setSaving(false)}
          onSaved={(query) => { setSaving(false); setActive(query); saved.reload(); setSide("saved"); }}
        />
      )}
    </div>
  );
}

function SaveModal({ base, sql, active, onClose, onSaved }) {
  const [name, setName] = useState(active?.name || "");
  const [description, setDescription] = useState(active?.description || "");
  const [asNew, setAsNew] = useState(false);
  const [run, busy] = useAction();
  const updating = active && !asNew;
  const save = async () => {
    const body = { name: name.trim(), description: description.trim(), sql };
    const out = await run(() => (updating ? put(`${base}/queries/${active.id}`, body) : post(`${base}/queries`, body)), updating ? "Query updated" : "Query saved");
    if (out && out !== true) onSaved(out);
  };
  return (
    <Modal title={updating ? "Update saved query" : "Save query"} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={busy || !name.trim()} onClick={save}>{updating ? "Update" : "Save"}</Button></>}>
      <div className="flex flex-col gap-3">
        <Field label="Name"><input autoFocus value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && name.trim() && save()} placeholder="Orders per day" /></Field>
        <Field label="Description" optional><input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What it answers" /></Field>
        {active && <label className="cursor-pointer [&_input]:size-3.5 [&_input]:accent-brand"><input type="checkbox" checked={asNew} onChange={(e) => setAsNew(e.target.checked)} /> Save as a new query instead of changing “{active.name}”</label>}
        <pre className="max-h-[360px] overflow-auto rounded-control border border-line bg-sunken px-3.5 py-3 text-ui-sm m-0 max-h-[280px] flex-1 overflow-auto bg-surface px-4 py-3.5 font-mono text-ui-sm leading-[1.6] whitespace-pre text-fg">{sql}</pre>
      </div>
    </Modal>
  );
}
