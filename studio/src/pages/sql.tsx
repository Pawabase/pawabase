import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Database, Download, Play, Plus, Save, Trash2, X } from "lucide-react";
import { useMemo, useState } from "react";
import { deleteQuery, runSql, saved, saveQuery, type Result, type SavedQuery } from "@/api/sql";
import { tables } from "@/api/tables";
import { count, plain, plural, took } from "@/lib/format";
import { useAction } from "@/lib/query";
import { Button, Checkbox, CodeEditor, confirm, Dialog, Empty, ErrorNote, IconButton, Input, Loading, Page, Pager } from "@/ui";

type Tab = { id: number; name: string; sql: string; saved?: string; was?: string };
const KEY = "pb_sql";
const PER = 100;
function kept(): Tab[] {
  try { const found = JSON.parse(sessionStorage.getItem(KEY) ?? "[]") as Tab[]; if (found.length) return found; } catch { /* starts empty */ }
  return [{ id: 1, name: "Query 1", sql: "" }];
}
export default function Sql() {
  const [tabs, setTabs] = useState(kept);
  const [at, setAt] = useState(() => tabs[0]!.id);
  const [results, setResults] = useState<Record<number, { result?: Result; error?: unknown }>>({});
  const [write, setWrite] = useState(false);
  const [naming, setNaming] = useState<string | null>(null);
  const list = useQuery(saved);
  const known = useQuery(tables);
  const schema = useMemo(() => Object.fromEntries((known.data ?? []).map((table) => [table.name, table.columns.map((column) => column.name)])), [known.data]);
  const tab = tabs.find((one) => one.id === at) ?? tabs[0]!;
  const keep = (next: Tab[]) => { setTabs(next); try { sessionStorage.setItem(KEY, JSON.stringify(next)); } catch { /* kept until the page is left */ } };
  const set = (id: number, change: Partial<Tab>) => keep(tabs.map((one) => (one.id === id ? { ...one, ...change } : one)));
  const add = (given: Partial<Tab> = {}) => { const id = Math.max(0, ...tabs.map((one) => one.id)) + 1; keep([...tabs, { id, name: `Query ${id}`, sql: "", ...given }]); setAt(id); };
  const close = (id: number) => { const left = tabs.filter((one) => one.id !== id); const next = left.length ? left : [{ id: id + 1, name: "Query 1", sql: "" }]; keep(next); if (id === at) setAt(next[next.length - 1]!.id); };
  const run = useAction(({ id, sql }: { id: number; sql: string }) => runSql(sql, write).then((result) => setResults((old) => ({ ...old, [id]: { result } })), (error: unknown) => setResults((old) => ({ ...old, [id]: { error } }))), { refresh: write ? [["tables"], ["rows"]] : [] });
  const go = () => { if (tab.sql.trim() && !run.busy) run.run({ id: tab.id, sql: tab.sql }); };
  const save = useAction((name: string) => saveQuery({ id: tab.saved, name, sql: tab.sql }), { refresh: [["saved-sql"]], done: "Saved", after: (made, name) => { set(tab.id, { name, saved: made?.id ?? tab.saved, was: tab.sql }); setNaming(null); } });
  const drop = useAction((query: SavedQuery) => deleteQuery(query.id), { refresh: [["saved-sql"]], done: "Deleted" });
  const open = (query: SavedQuery) => { const there = tabs.find((one) => one.saved === query.id); if (there) setAt(there.id); else add({ name: query.name, sql: query.sql, saved: query.id, was: query.sql }); };
  const now = results[tab.id];
  return (
    <Page fill title="SQL editor" actions={<><Checkbox label="Allow changes" checked={write} onChange={(event) => setWrite(event.target.checked)} /><Button icon={Save} disabled={!tab.sql.trim() || tab.sql === tab.was} busy={save.busy} onClick={() => (tab.saved ? save.run(tab.name) : setNaming(tab.name))}>Save</Button><Button variant="primary" icon={Play} busy={run.busy} disabled={!tab.sql.trim()} title="⌘ Enter" onClick={go}>Run</Button></>}>
      <div className="flex min-h-0 flex-1 border-t border-line">
        <aside className="flex w-52 shrink-0 flex-col overflow-y-auto border-r border-line p-2 max-md:hidden">
          <h2 className="px-2 py-1.5 text-xs font-medium text-faint">Saved</h2>
          {list.isPending ? <Loading rows={3} /> : list.data?.length ? list.data.map((query) => (
            <div key={query.id} className={clsx("group flex items-center rounded-control hover:bg-hover", tab.saved === query.id && "bg-press")}>
              <button type="button" className="min-w-0 flex-1 truncate px-2 py-1 text-left text-ui" onClick={() => open(query)}>{query.name}</button>
              <IconButton small icon={Trash2} label={`Delete ${query.name}`} className="opacity-0 group-hover:opacity-100 focus-visible:opacity-100" onClick={async () => { if (await confirm({ title: `Delete ${query.name}?`, action: "Delete" })) drop.run(query); }} />
            </div>
          )) : <p className="px-2 text-ui text-faint">{list.error ? list.error.message : "Queries you save are here."}</p>}
        </aside>
        <div className="flex min-w-0 flex-1 flex-col">
          <div role="tablist" className="flex h-9 shrink-0 items-stretch overflow-x-auto border-b border-line [scrollbar-width:none]">
            {tabs.map((one) => (
              <div key={one.id} className={clsx("group flex shrink-0 items-center border-r border-line pr-1", one.id === tab.id ? "bg-canvas" : "bg-chrome text-faint")}>
                <button type="button" role="tab" aria-selected={one.id === tab.id} className="h-full max-w-44 truncate pr-1 pl-3 text-ui" onClick={() => setAt(one.id)}>{one.name}{one.saved && one.sql !== one.was && " •"}</button>
                <button type="button" aria-label={`Close ${one.name}`} className="grid size-5 place-items-center rounded-chip text-faint hover:bg-hover hover:text-fg" onClick={() => close(one.id)}><X size={12} /></button>
              </div>
            ))}
            <button type="button" aria-label="New query" className="grid w-9 shrink-0 place-items-center text-faint hover:text-fg" onClick={() => add()}><Plus size={14} /></button>
          </div>
          <CodeEditor key={tab.id} label="SQL" language="sql" className="min-h-32 flex-[2]" value={tab.sql} schema={schema} hint="select * from orders limit 20" onChange={(sql) => set(tab.id, { sql })} onRun={go} />
          <div className="flex min-h-0 flex-[3] flex-col border-t border-line">
            {run.busy ? <Loading /> : now?.error ? <div className="p-4"><ErrorNote error={now.error} /></div> : now?.result ? <Results key={tab.id} result={now.result} /> : <Empty icon={Database} title="Results show here" />}
          </div>
        </div>
      </div>
      {naming !== null && (
        <Dialog title="Save query" onClose={() => setNaming(null)} footer={<><Button onClick={() => setNaming(null)}>Cancel</Button><Button variant="primary" busy={save.busy} disabled={!naming.trim()} onClick={() => save.run(naming.trim())}>Save</Button></>}>
          <Input autoFocus aria-label="Name" value={naming} onChange={(event) => setNaming(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && naming.trim()) save.run(naming.trim()); }} />
        </Dialog>
      )}
    </Page>
  );
}
function Results({ result }: { result: Result }) {
  const [page, setPage] = useState(1);
  const shown = result.rows.slice((page - 1) * PER, page * PER);
  const file = () => {
    // a cell that starts like a formula would run in a spreadsheet
    const cell = (value: unknown) => { const text = plain(value); return `"${(/^[=+\-@\t\r]/.test(text) && Number.isNaN(Number(text)) ? `'${text}` : text).replaceAll('"', '""')}"`; };
    const link = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([[result.columns.map((column) => cell(column.name)), ...result.rows.map((row) => row.map(cell))].map((row) => row.join(",")).join("\n")], { type: "text/csv" })), download: "query.csv" });
    link.click();
    URL.revokeObjectURL(link.href);
  };
  return (
    <>
      <div className="flex h-9 shrink-0 items-center gap-3 border-b border-line px-4 text-ui text-faint">
        <span>{result.more ? "The first " : ""}{plural(result.count ?? result.rows.length, "row")} in {took(result.ms)}{result.rows.length > 0 && result.rows.length < result.count ? `, the first ${count(result.rows.length)} shown` : ""}</span><span className="flex-1" />{result.rows.length > 0 && <IconButton small icon={Download} label="Download as CSV" onClick={file} />}
      </div>
      {result.columns.length === 0 ? <Empty title="Done" /> : (
        <div className="min-h-0 flex-1 overflow-auto">
          <table className="border-separate border-spacing-0 text-ui">
            <thead><tr>{result.columns.map((column, i) => <th key={i} className="sticky top-0 h-8 border-r border-b border-line bg-chrome px-3 text-left font-medium whitespace-nowrap">{column.name}</th>)}</tr></thead>
            <tbody>{shown.map((row, i) => <tr key={i} className="hover:bg-hover">{row.map((value, j) => <td key={j} className="h-8 border-r border-b border-line px-3 tabular-nums"><div className="max-w-96 truncate" title={plain(value)}>{value === null ? <span className="text-faint/70">null</span> : plain(value)}</div></td>)}</tr>)}</tbody>
          </table>
        </div>
      )}
      {result.rows.length > PER && <Pager page={page} perPage={PER} shown={shown.length} total={result.rows.length} onPage={setPage} />}
    </>
  );
}
