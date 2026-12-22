// The SQL block's settings: the query in a highlighted editor that completes table and column names, read as you type for what the
// server would refuse or what is risky (writes, missing parameters, values pasted into the text), with a fix where there is one; and
// a row for each placeholder, so $1 and its value sit side by side.
import { useMemo, useRef, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Button, Modal, cn } from "@/shared/components/ui";
import { formatSql, highlight, lintFlowSql, templatesToParams } from "@/features/sql/lib/sql";
import { TextField, ValueMenu } from "@/features/flows/fields";

const LEVEL = {
  error: { tone: "var(--color-danger)", icon: "x", label: "Error" },
  warn: { tone: "var(--color-warn)", icon: "status", label: "Risk" },
  info: { tone: "var(--color-info)", icon: "help", label: "Tip" },
};
const tool = "grid size-7 place-items-center rounded-chip text-faint transition-colors hover:bg-hover hover:text-fg";
const KEYWORDS = ["SELECT", "FROM", "WHERE", "AND", "OR", "JOIN", "LEFT JOIN", "ON", "GROUP BY", "ORDER BY", "LIMIT", "OFFSET", "AS", "IN", "IS NULL", "IS NOT NULL", "COUNT(*)", "DISTINCT", "WITH", "COALESCE(", "LOWER(", "NOW()", "DESC", "ASC", "ILIKE", "BETWEEN", "EXISTS"];

function wordAt(text, caret) {
  const before = text.slice(0, caret);
  const match = /[A-Za-z_][\w$]*$/.exec(before);
  const word = match ? match[0] : "";
  return { word, start: caret - word.length, before: before.slice(0, caret - word.length) };
}

/** The editor itself: line numbers, a coloured layer under a transparent textarea, and suggestions as you type. */
function SqlText({ value, onChange, tables, columns, rows = 8 }) {
  const area = useRef(null);
  const layer = useRef(null);
  const [caret, setCaret] = useState(0);
  const [open, setOpen] = useState(false);
  const [pick, setPick] = useState(0);
  const text = value || "";
  const lines = text.split("\n").length;

  const suggestions = useMemo(() => {
    if (!open) return [];
    const { word, before } = wordAt(text, caret);
    const dotted = /([A-Za-z_][\w$]*)\.$/.exec(before);
    if (dotted) {
      const cols = columns[dotted[1]] || Object.values(columns).flat();
      return [...new Set(cols)].filter((c) => !word || c.toLowerCase().startsWith(word.toLowerCase())).slice(0, 8).map((v) => ({ v, kind: "C" }));
    }
    if (word.length < 2) return [];
    const lower = word.toLowerCase();
    const afterTable = /\b(from|join)\s+$/i.test(before);
    const used = [...text.matchAll(/\b(?:from|join)\s+"?([A-Za-z_][\w$]*)/gi)].map((m) => m[1]);
    const pool = afterTable
      ? tables.map((v) => ({ v, kind: "T" }))
      : [...used.flatMap((t) => (columns[t] || []).map((v) => ({ v, kind: "C" }))), ...tables.map((v) => ({ v, kind: "T" })), ...KEYWORDS.map((v) => ({ v, kind: "K" }))];
    const seen = new Set();
    return pool.filter((s) => s.v.toLowerCase().startsWith(lower) && s.v.toLowerCase() !== lower && !seen.has(s.v) && seen.add(s.v)).slice(0, 7);
  }, [open, text, caret, tables, columns]);

  const insert = (word) => {
    const el = area.current;
    const at = el ? el.selectionStart : text.length;
    const { start } = wordAt(text, at);
    const next = text.slice(0, start) + word + text.slice(at);
    onChange(next);
    setOpen(false);
    requestAnimationFrame(() => { if (el) { el.focus(); el.setSelectionRange(start + word.length, start + word.length); setCaret(start + word.length); } });
  };
  const onKeyDown = (e) => {
    if (suggestions.length) {
      if (e.key === "ArrowDown") { e.preventDefault(); setPick((p) => (p + 1) % suggestions.length); return; }
      if (e.key === "ArrowUp") { e.preventDefault(); setPick((p) => (p - 1 + suggestions.length) % suggestions.length); return; }
      if (e.key === "Tab" || e.key === "Enter") { e.preventDefault(); insert(suggestions[Math.min(pick, suggestions.length - 1)].v); return; }
      if (e.key === "Escape") { e.preventDefault(); setOpen(false); return; }
    }
    if (e.key === "Tab" && !e.shiftKey) {
      e.preventDefault();
      const el = e.currentTarget;
      const at = el.selectionStart;
      onChange(text.slice(0, at) + "  " + text.slice(el.selectionEnd));
      requestAnimationFrame(() => el.setSelectionRange(at + 2, at + 2));
    }
  };
  const sync = () => {
    const el = area.current;
    if (!el) return;
    if (layer.current) { layer.current.scrollTop = el.scrollTop; layer.current.scrollLeft = el.scrollLeft; }
  };

  return (
    <div className="relative overflow-visible rounded-control border border-field-line bg-field focus-within:border-brand" style={{ height: `${Math.max(rows, Math.min(lines + Math.floor(text.length / 38), 18)) * 19 + 20}px` }}>
      <div className="relative size-full min-w-0 overflow-hidden">
        <pre ref={layer} aria-hidden="true" className="pointer-events-none absolute inset-0 m-0 overflow-hidden px-2.5 py-2.5 font-mono text-xs leading-[19px] break-words whitespace-pre-wrap text-fg">{highlight(text, { flow: true })}</pre>
        <textarea
          ref={area}
          value={text}
          wrap="soft"
          spellCheck={false}
          autoCapitalize="off"
          autoComplete="off"
          aria-label="SQL"
          onChange={(e) => { onChange(e.target.value); setCaret(e.target.selectionStart); setOpen(true); setPick(0); }}
          onKeyDown={onKeyDown}
          onKeyUp={(e) => { if (!["ArrowDown", "ArrowUp", "Tab", "Enter", "Escape"].includes(e.key)) setCaret(e.currentTarget.selectionStart); }}
          onClick={(e) => { setCaret(e.currentTarget.selectionStart); setOpen(false); }}
          onBlur={() => setTimeout(() => setOpen(false), 120)}
          onScroll={sync}
          className="absolute inset-0 m-0 size-full min-h-0! resize-none overflow-auto rounded-none border-0! bg-transparent! px-2.5 py-2.5 font-mono text-xs leading-[19px] break-words whitespace-pre-wrap text-transparent caret-fg outline-none selection:bg-brand-soft"
        />
        {suggestions.length > 0 && (
          <div className="absolute right-2 bottom-2 left-2 z-10 flex animate-drop flex-col rounded-card border border-line-strong bg-float p-1 shadow-float" role="listbox" aria-label="Suggestions">
            {suggestions.map((s, i) => (
              <button key={s.v} type="button" role="option" aria-selected={i === pick} onMouseDown={(e) => { e.preventDefault(); insert(s.v); }}
                className={cn("flex h-6 items-center gap-2 rounded-chip px-1.5 text-left font-mono text-caption text-fg", i === pick && "bg-press")}>
                <span className={cn("grid size-4 shrink-0 place-items-center rounded-hair font-sans text-3xs font-bold", s.kind === "T" ? "bg-brand-soft text-brand-fg" : s.kind === "C" ? "bg-info-soft text-info" : "bg-sunken text-muted")}>{s.kind}</span>
                <span className="truncate">{s.v}</span>
              </button>
            ))}
            <span className="mt-0.5 border-t border-line px-1.5 pt-1 text-3xs text-faint">↑↓ choose · Tab insert · Esc close</span>
          </div>
        )}
      </div>
    </div>
  );
}

/** One problem, with its fix as a button when there is one. */
function Problem({ problem, onFix }) {
  const level = LEVEL[problem.level];
  const fixes = { to_params: "Move into parameters", add_params: "Add the missing parameters", trim_params: "Remove the unused ones" };
  return (
    <li className="flex gap-2 rounded-control border px-2.5 py-2 text-caption leading-snug" style={{ borderColor: `color-mix(in srgb, ${level.tone} 30%, transparent)`, background: `color-mix(in srgb, ${level.tone} 7%, transparent)` }}>
      <span className="mt-px grid size-4 shrink-0 place-items-center rounded-full" style={{ background: `color-mix(in srgb, ${level.tone} 18%, transparent)`, color: level.tone }}><Icon name={level.icon} size={10} /></span>
      <span className="flex min-w-0 flex-col items-start gap-1.5">
        <span className="text-fg">{problem.message}</span>
        {problem.fix && <button type="button" onClick={() => onFix(problem.fix)} className="rounded-chip text-2xs font-semibold underline decoration-dotted underline-offset-[3px]" style={{ color: level.tone }}>{fixes[problem.fix]}</button>}
      </span>
    </li>
  );
}

/** The whole SQL block editor: query, problems and parameters, in the sidebar or expanded. */
export function SqlBlockEditor({ config, onChange, sources }) {
  const [wide, setWide] = useState(false);
  const sql = config.sql || "";
  const params = Array.isArray(config.params) ? config.params : config.params == null ? [] : config.params;
  const tables = useMemo(() => (sources.resources || []).map((r) => r.table || r.name), [sources.resources]);
  const columns = useMemo(() => Object.fromEntries((sources.resources || []).map((r) => [r.table || r.name, ["id", ...(r.fields || []).map((f) => f.name), "created_at", "updated_at"]])), [sources.resources]);
  const { problems, needed, style } = useMemo(() => lintFlowSql(sql, { params, tables: tables.length ? tables : undefined }), [sql, params, tables]);
  const set = (next) => {
    const out = { ...config, ...next };
    if (!out.sql) delete out.sql;
    if (Array.isArray(out.params) && !out.params.length) delete out.params;
    onChange(out);
  };
  const list = Array.isArray(params) ? params : [];
  const fix = (kind) => {
    if (kind === "to_params") set(templatesToParams(sql, list));
    if (kind === "add_params") set({ params: [...list, ...Array.from({ length: needed - list.length }, () => "")] });
    if (kind === "trim_params") set({ params: list.slice(0, needed) });
  };
  // a value picked from the flow goes in as the next parameter, its placeholder at the end of the query
  const addParam = (value) => {
    const n = list.length + 1;
    const mark = style === "?" ? "?" : `$${n}`;
    set({ sql: sql.replace(/\s*;?\s*$/, "") + ` ${mark}`, params: [...list, value] });
  };
  const errors = problems.filter((p) => p.level === "error").length;
  const rows = Math.max(needed, list.length);

  const body = (big) => (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-1.5 [&>span]:whitespace-nowrap">
        <span className={cn("inline-flex h-5 items-center gap-1 rounded-full px-2 text-2xs font-semibold", errors ? "bg-danger-soft text-danger" : problems.length ? "bg-warn-soft text-warn" : "bg-ok-soft text-ok")}>
          <Icon name={errors ? "x" : problems.length ? "status" : "check"} size={10} />{errors ? `${errors} to fix` : problems.length ? `${problems.length} to check` : "Looks good"}
        </span>
        <span className="ml-auto flex items-center gap-0.5">
          <span className="relative block h-7 w-12 shrink-0" title="Add a value from the flow as a parameter"><ValueMenu label="Add a value from the flow as a parameter" onPick={addParam} /></span>
          <button type="button" className={tool} onClick={() => set({ sql: formatSql(sql) })} title="Format: capitals for keywords, one clause per line" aria-label="Format the SQL"><Icon name="layers" size={14} /></button>
          {!big && <button type="button" className={tool} onClick={() => setWide(true)} title="Open a larger editor" aria-label="Open a larger editor"><Icon name="maximize" size={14} /></button>}
        </span>
      </div>
      <SqlText value={sql} onChange={(v) => set({ sql: v })} tables={tables} columns={columns} rows={big ? 16 : 5} />
      {problems.length > 0 && <ul className="m-0 flex list-none flex-col gap-1.5 p-0">{problems.map((p) => <Problem key={p.code} problem={p} onFix={fix} />)}</ul>}
      <div className="flex flex-col gap-1.5">
        <div className="flex items-baseline justify-between">
          <b className="text-ui-sm font-semibold text-fg">Parameters</b>
          <span className="text-2xs text-faint">{style === "?" ? "in order, one per ?" : "one per $n"}</span>
        </div>
        {rows === 0 && <p className="m-0 text-caption leading-snug text-muted">Put <code className="rounded-hair bg-info-soft px-1 font-mono text-info">$1</code> where a value goes in the query, and set it here. Values passed this way can never change the query itself.</p>}
        {Array.from({ length: rows }, (_, i) => {
          const unused = i >= needed;
          const missing = i >= list.length;
          return (
            <div key={i} className="flex min-w-0 items-center gap-1.5">
              <code className={cn("w-9 shrink-0 rounded-chip py-[5px] text-center font-mono text-2xs font-semibold", unused ? "bg-hover text-faint line-through" : missing ? "bg-danger-soft text-danger" : "bg-info-soft text-info")} title={unused ? "Not used by the query" : missing ? "Needs a value" : undefined}>{style === "?" ? `?${i + 1}` : `$${i + 1}`}</code>
              <TextField value={typeof list[i] === "string" ? list[i] : list[i] == null ? "" : JSON.stringify(list[i])} onChange={(v) => { const next = [...list]; while (next.length <= i) next.push(""); next[i] = v; set({ params: next }); }} placeholder={missing ? "Needs a value" : "Value"} />
              {unused && <button type="button" aria-label="Remove this parameter" onClick={() => set({ params: list.filter((_, k) => k !== i) })} className="grid size-6 shrink-0 place-items-center rounded-chip text-faint hover:bg-hover hover:text-fg"><Icon name="x" size={12} /></button>}
            </div>
          );
        })}
      </div>
    </div>
  );

  return (
    <>
      {body(false)}
      {wide && (
        <Modal wide title="SQL query" onClose={() => setWide(false)} footer={<Button variant="primary" onClick={() => setWide(false)}>Done</Button>}>
          {body(true)}
        </Modal>
      )}
    </>
  );
}
