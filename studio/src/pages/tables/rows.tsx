import clsx from "clsx";
import { ArrowDown, ArrowUp, KeyRound, ListFilter, Maximize2, Plus, RefreshCw, Table2, Trash2, X } from "lucide-react";
import { useMemo, useRef, useState, type KeyboardEvent } from "react";
import { changeRow, changeTable, createRow, deleteRows, rows, type Column, type Row, type Table } from "@/api/tables";
import { ident, runSql } from "@/api/sql";
import { editable, look, readInput, typeName, writeInput } from "@/lib/columns";
import { moment, plain, plural } from "@/lib/format";
import { useAction, useList } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Button, confirm, CopyButton, Empty, ErrorNote, Field, IconButton, Input, Loading, Pager, Popover, SearchBox, Select, Sheet, Textarea, toast } from "@/ui";

const PER = 50;
type Where = [field: string, op: string, value: string];
const OPS: Record<string, string> = { eq: "is", neq: "is not", gt: "more than", gte: "at least", lt: "less than", lte: "at most", ilike: "contains", in: "one of", is: "is", isnot: "is not" };
const opsFor = (column?: Column) => (look(column?.type ?? "text") === "boolean" ? ["is", "isnot"] : [...(look(column?.type ?? "text") === "text" ? ["ilike"] : []), "eq", "neq", "gt", "gte", "lt", "lte", "in", "empty", "filled"]);
const sent = ([field, op, value]: Where): [string, string] => [`filter[${field}]`, op === "empty" ? "is.null" : op === "filled" ? "isnot.null" : op === "ilike" ? `ilike.*${value}*` : `${op}.${value}`];

export function RowsTab({ table, tables }: { table: Table; tables: Table[] }) {
  const url = useUrl();
  const key = table.primary_key;
  const where = useMemo<Where[]>(() => { try { return JSON.parse(url.get("where") || "[]") as Where[]; } catch { return []; } }, [url.all.where]);
  const [sort, q] = [url.get("sort"), url.get("q")];
  const query = useList({
    queryKey: ["rows", table.name, { page: url.page, sort, q, where, exposed: table.exposed }],
    queryFn: async () => {
      if (table.exposed) return rows(table.name, { page: url.page, per_page: PER, count: true, sort, q, ...Object.fromEntries(where.map(sent)) });
      // the API does not serve it, so it is only looked at
      const order = sort ? ` ORDER BY ${ident(sort.replace(/^-/, ""))}${sort.startsWith("-") ? " DESC" : ""}` : key ? ` ORDER BY ${ident(key)}` : "";
      const found = await runSql(`SELECT * FROM ${ident(table.name)}${order} LIMIT ${PER} OFFSET ${(url.page - 1) * PER}`);
      return { data: found.rows.map((row) => Object.fromEntries(found.columns.map((column, i) => [column.name, row[i]]))), page: url.page, per_page: PER, total: null };
    },
  });
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [open, setOpen] = useState<Row | "new" | null>(null);
  const list = query.data?.data ?? [];
  const id = (row: Row) => plain(key ? row[key] : JSON.stringify(row));
  const refresh = [["rows", table.name], ["tables"]];
  const drop = useAction((ids: unknown[]) => deleteRows(table.name, ids), { refresh, done: "Deleted", after: () => { setPicked(new Set()); setOpen(null); } });
  const expose = useAction(() => changeTable(table.name, { exposed: true }), { refresh: [["tables"]], done: "The table is in the API" });
  const writable = table.exposed && !!key;
  const ask = async (chosen: Row[]) => { if (await confirm({ title: `Delete ${plural(chosen.length, "row")}?`, action: "Delete" })) drop.run(chosen.map((row) => row[key!])); };
  const filtered = where.length > 0 || !!q;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-line px-4 py-2">
        {picked.size > 0 ? (
          <><span className="text-ui text-muted">{plural(picked.size, "row")} chosen</span><Button variant="danger" icon={Trash2} busy={drop.busy} onClick={() => void ask(list.filter((row) => picked.has(id(row))))}>Delete</Button><Button variant="ghost" onClick={() => setPicked(new Set())}>Cancel</Button></>
        ) : table.exposed ? (
          <>
            {table.settings.search.length > 0 && <SearchBox value={q} onChange={(next) => url.set({ q: next })} placeholder={`Search ${table.settings.search.join(", ")}`} />}
            <Filters table={table} where={where} onChange={(next) => url.set({ where: next.length ? JSON.stringify(next) : null })} />
            {where.map((one, i) => <span key={one[0]} className="flex h-control items-center gap-1 rounded-control bg-fg/[0.06] pr-1 pl-2.5 text-ui"><span className="max-w-60 truncate">{one[0]} {one[1] === "empty" ? "is empty" : one[1] === "filled" ? "is filled in" : `${OPS[one[1]]} ${one[2]}`}</span><IconButton small icon={X} label="Remove filter" className="size-6!" onClick={() => url.set({ where: where.length > 1 ? JSON.stringify(where.filter((_, j) => j !== i)) : null })} /></span>)}
          </>
        ) : <><span className="text-ui text-muted">Not in the API, so rows can only be read here.</span><Button small busy={expose.busy} onClick={() => expose.run()}>Add to the API</Button></>}
        <span className="flex-1" />
        <IconButton icon={RefreshCw} label="Refresh" busy={query.isFetching} onClick={() => void query.refetch()} />
        {table.exposed && <Button variant="primary" icon={Plus} onClick={() => setOpen("new")}>Add row</Button>}
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {query.error ? <div className="p-4"><ErrorNote error={query.error} retry={() => void query.refetch()} /></div> : !query.data ? <Loading rows={10} />
          : list.length === 0 && url.page === 1 ? (filtered ? <Empty title="Nothing matches"><Button small onClick={() => url.set({ q: null, where: null })}>Clear filters</Button></Empty> : <Empty icon={Table2} title="No rows yet">{table.exposed && <Button variant="primary" onClick={() => setOpen("new")}>Add row</Button>}</Empty>)
          : (
            <table className={clsx("border-separate border-spacing-0 text-ui", query.isPlaceholderData && "opacity-60")}>
              <thead>
                <tr>
                  <th className="sticky top-0 left-0 z-20 w-16 min-w-16 border-r border-b border-line bg-chrome px-3">{writable && <input type="checkbox" aria-label="Choose every row" className="block" checked={list.length > 0 && picked.size === list.length} onChange={(event) => setPicked(event.target.checked ? new Set(list.map(id)) : new Set())} />}</th>
                  {table.columns.map((column) => {
                    const way = sort === column.name ? "up" : sort === `-${column.name}` ? "down" : null;
                    return (
                      <th key={column.name} aria-sort={way ? (way === "up" ? "ascending" : "descending") : undefined} className="sticky top-0 z-10 border-r border-b border-line bg-chrome p-0 text-left">
                        <button type="button" className="flex h-9 w-full items-center gap-1.5 px-3 font-medium whitespace-nowrap" onClick={() => url.set({ sort: way === "up" ? `-${column.name}` : way === "down" ? null : column.name })}>
                          {column.name === key && <KeyRound size={12} className="text-faint" />}{column.name}<span className="font-mono text-2xs font-normal text-faint">{typeName(column.type)}</span>{way && (way === "up" ? <ArrowUp size={13} /> : <ArrowDown size={13} />)}
                        </button>
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                {list.map((row) => (
                  <tr key={id(row)} className={clsx("group hover:bg-hover", picked.has(id(row)) && "bg-hover")}>
                    <td className="sticky left-0 z-10 border-r border-b border-line bg-canvas px-3">
                      <span className="flex items-center gap-1.5">
                        {writable && <input type="checkbox" aria-label="Choose row" checked={picked.has(id(row))} onChange={(event) => { const next = new Set(picked); if (event.target.checked) next.add(id(row)); else next.delete(id(row)); setPicked(next); }} />}
                        <button type="button" aria-label="Open row" title="Open row" className="grid size-6 place-items-center rounded-chip text-faint opacity-0 group-hover:opacity-100 hover:bg-hover hover:text-fg focus-visible:opacity-100 pointer-coarse:opacity-100" onClick={() => setOpen(row)}><Maximize2 size={13} /></button>
                      </span>
                    </td>
                    {table.columns.map((column) => <Cell key={column.name} table={table} column={column} row={row} writable={writable} />)}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </div>
      {query.data && (list.length > 0 || url.page > 1) && <Pager page={url.page} perPage={PER} shown={list.length} total={query.data.total} onPage={(page) => { setPicked(new Set()); url.set({ page: page > 1 ? page : null }); }} />}
      {open && <RowSheet table={table} tables={tables} row={open === "new" ? undefined : open} writable={writable || open === "new"} onClose={() => setOpen(null)} onDelete={open !== "new" && writable ? () => void ask([open]) : undefined} />}
    </div>
  );
}
function Shown({ value, column }: { value: unknown; column: Column }) {
  if (value === null || value === undefined) return <span className="text-faint/70">null</span>;
  if (value === "") return <span className="text-faint/70">empty</span>;
  return <>{look(column.type) === "time" ? moment(String(value)) : plain(value)}</>;
}
/** One cell. Double click or Enter writes in it; Enter keeps it, Escape does not. */
function Cell({ table, column, row, writable }: { table: Table; column: Column; row: Row; writable: boolean }) {
  const [text, setText] = useState<string | null>(null);
  const settled = useRef(false);
  const value = row[column.name];
  const kind = look(column.type);
  const can = writable && editable(table, column);
  const save = useAction((next: unknown) => changeRow(table.name, row[table.primary_key!], { [column.name]: next }), { refresh: [["rows", table.name]] });
  const start = () => { if (!can || save.busy) return; settled.current = false; setText(writeInput(value, column)); };
  const keep = (typed: string) => {
    if (settled.current) return;
    if (typed === writeInput(value, column)) { settled.current = true; return setText(null); }
    try { const next = readInput(typed, column); settled.current = true; setText(null); save.run(next); } catch (error) { toast((error as Error).message, true); }
  };
  const keys = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape") { settled.current = true; setText(null); }
    if (event.key === "Enter" && !(kind === "json" && event.shiftKey)) { event.preventDefault(); keep((event.target as HTMLInputElement).value); }
  };
  const inside = "absolute inset-0 z-10 h-full w-full min-w-40 bg-canvas px-3 outline-2 -outline-offset-1 outline-brand";
  return (
    <td
      tabIndex={0} onDoubleClick={start} onKeyDown={(event) => { if (event.key === "Enter" && event.target === event.currentTarget) { event.preventDefault(); start(); } }}
      className={clsx("relative h-9 border-r border-b border-line px-3 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-field-line-hover", kind === "number" && "text-right tabular-nums", save.busy && "opacity-50")}
    >
      <div className="max-w-72 truncate"><Shown value={save.busy ? save.given : value} column={column} /></div>
      {text !== null && (kind === "boolean" ? (
        <select autoFocus aria-label={column.name} className={inside} value={text} onKeyDown={keys} onBlur={() => setText(null)} onChange={(event) => keep(event.target.value)}><option value="true">true</option><option value="false">false</option>{column.nullable && <option value="">null</option>}</select>
      ) : kind === "json" ? <textarea autoFocus aria-label={column.name} className={clsx(inside, "h-32! w-72! py-2 font-mono text-xs")} value={text} onChange={(event) => setText(event.target.value)} onKeyDown={keys} onBlur={() => keep(text)} />
        : <input autoFocus aria-label={column.name} type={kind === "time" ? "datetime-local" : kind === "date" ? "date" : "text"} step={kind === "time" ? 1 : undefined} inputMode={kind === "number" ? "decimal" : undefined} className={inside} value={text} onChange={(event) => setText(event.target.value)} onKeyDown={keys} onBlur={() => keep(text)} />)}
    </td>
  );
}
function Filters({ table, where, onChange }: { table: Table; where: Where[]; onChange: (where: Where[]) => void }) {
  const [draft, setDraft] = useState<Where>(["", "eq", ""]);
  // the server takes one filter for each field
  const left = table.columns.filter((column) => !where.some(([field]) => field === column.name) && look(column.type) !== "json");
  const column = table.columns.find((one) => one.name === draft[0]);
  const alone = draft[1] === "empty" || draft[1] === "filled";
  return (
    <Popover label="Add a filter" width={300} trigger={(props) => <Button {...props} icon={ListFilter}>Filter</Button>}>
      {(close) => (
        <form className="flex flex-col gap-2 p-3" onSubmit={(event) => { event.preventDefault(); if (!draft[0] || (!alone && !draft[2])) return; onChange([...where, draft]); setDraft(["", "eq", ""]); close(); }}>
          <Select label="Field" placeholder="Field" value={draft[0]} options={left.map((one) => one.name)} onChange={(field) => { const next = table.columns.find((one) => one.name === field); setDraft([field, opsFor(next)[0]!, look(next?.type ?? "") === "boolean" ? "true" : ""]); }} />
          <Select label="Comparison" value={draft[1]} options={opsFor(column).map((op) => ({ value: op, label: op === "empty" ? "is empty" : op === "filled" ? "is filled in" : OPS[op]! }))} onChange={(op) => setDraft([draft[0], op, draft[2]])} />
          {!alone && (look(column?.type ?? "text") === "boolean" ? <Select label="Value" value={draft[2]} options={["true", "false", "null"]} onChange={(value) => setDraft([draft[0], draft[1], value])} /> : <Input aria-label="Value" type={look(column?.type ?? "text") === "date" ? "date" : "text"} placeholder={draft[1] === "in" ? "one, two" : "Value"} value={draft[2]} onChange={(event) => setDraft([draft[0], draft[1], event.target.value])} />)}
          <Button type="submit" variant="primary" disabled={!draft[0] || (!alone && !draft[2])}>Add filter</Button>
        </form>
      )}
    </Popover>
  );
}
function RowSheet({ table, tables, row, writable, onClose, onDelete }: { table: Table; tables: Table[]; row?: Row; writable: boolean; onClose: () => void; onDelete?: () => void }) {
  const [form, setForm] = useState<Record<string, string>>(() => Object.fromEntries(table.columns.map((column) => [column.name, row ? writeInput(row[column.name], column) : ""])));
  const save = useAction(async () => {
    const body: Row = {};
    for (const column of table.columns) {
      const text = form[column.name] ?? "";
      if (column.generated || (row && (text === writeInput(row[column.name], column) || !editable(table, column)))) continue;
      if (!row && text === "") continue; // the database fills it in, or says it is missing
      body[column.name] = readInput(text, column);
    }
    if (!row) return void (await createRow(table.name, body));
    if (Object.keys(body).length) await changeRow(table.name, row[table.primary_key!], body);
  }, { form: true, refresh: [["rows", table.name], ["tables"]], done: "Saved", after: onClose });
  const shown = table.columns.filter((column) => row || !(column.generated || (column.name === table.primary_key && column.default)));
  return (
    <Sheet title={row ? plain(row[table.primary_key ?? ""]) || "Row" : `New row in ${table.name}`} submit={row ? "Save" : "Add row"} onClose={onClose} onSubmit={writable ? () => save.run() : undefined} busy={save.busy} error={save.error} actions={<>{row && <CopyButton text={JSON.stringify(row, null, 2)} label="Copy as JSON" />}{onDelete && <IconButton small icon={Trash2} label="Delete row" onClick={onDelete} />}</>}>
      {shown.map((column) => {
        const kind = look(column.type);
        const text = form[column.name] ?? "";
        const change = (next: string) => setForm({ ...form, [column.name]: next });
        const fixed = !writable || column.generated || (!!row && column.name === table.primary_key);
        const link = table.links.find((one) => one.column === column.name);
        const target = link && tables.find((one) => one.name === link.table);
        const needed = !column.nullable && !column.default;
        return (
          <Field key={column.name} label={<span className="flex items-baseline gap-2">{column.name}<span className="font-mono text-2xs font-normal text-faint">{link && target ? `${target.name}.${link.to}` : typeName(column.type)}</span></span>} optional={!row && !needed}>
            {kind === "boolean" ? <Select disabled={fixed} value={text} onChange={change} options={[...(needed ? [] : [{ value: "", label: row ? "Empty" : "Default" }]), { value: "true", label: "Yes" }, { value: "false", label: "No" }]} />
              : kind === "json" ? <Textarea mono rows={4} disabled={fixed} value={text} placeholder={column.default ?? ""} onChange={(event) => change(event.target.value)} />
              : kind === "text" && text.length > 60 ? <Textarea rows={4} disabled={fixed} value={text} onChange={(event) => change(event.target.value)} />
              : <Input disabled={fixed} type={kind === "time" ? "datetime-local" : kind === "date" ? "date" : "text"} step={kind === "time" ? 1 : undefined} inputMode={kind === "number" ? "decimal" : undefined} value={text} placeholder={!row && column.default ? column.default : column.nullable ? "Empty" : ""} onChange={(event) => change(event.target.value)} />}
          </Field>
        );
      })}
    </Sheet>
  );
}
