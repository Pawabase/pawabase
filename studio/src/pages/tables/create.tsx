import { useNavigate } from "@tanstack/react-router";
import { Link2, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { addColumn, changeColumn, createTable, type Column, type NewColumn, type Table } from "@/api/tables";
import { TYPES } from "@/lib/columns";
import type { Condition } from "@/lib/policy";
import { useAction } from "@/lib/query";
import { WhoPicker } from "@/policy/WhoPicker";
import { Button, Checkbox, Field, IconButton, Input, Select, Sheet, Switch } from "@/ui";

const name = (text: string) => text.toLowerCase().replace(/[^a-z0-9_]+/g, "_").replace(/^(\d)/, "_$1");
const ON_DELETE = [{ value: "cascade", label: "Delete this row too" }, { value: "set null", label: "Empty this field" }, { value: "restrict", label: "Refuse" }];
type Draft = NewColumn & { key: number };
let keys = 0;
const draft = (given: Partial<NewColumn> = {}): Draft => ({ key: ++keys, name: "", type: "text", nullable: true, unique: false, default: null, references: null, ...given });

export function CreateTable({ names, onClose }: { names: Table[]; onClose: () => void }) {
  const go = useNavigate();
  const [title, setTitle] = useState("");
  const [columns, setColumns] = useState<Draft[]>(() => [draft({ name: "name", nullable: false })]);
  const [owned, setOwned] = useState(true);
  const [times, setTimes] = useState(true);
  const [read, setRead] = useState<Condition>("owner");
  const [write, setWrite] = useState<Condition>("owner");
  const save = useAction(() => {
    const given = columns.filter((column) => column.name).map(({ key: _, ...column }) => column);
    return createTable({
      name: title,
      columns: [
        { name: "id", type: "uuid", nullable: false, default: "gen_random_uuid()", unique: true }, ...given,
        ...(owned ? [{ name: "owner_id", type: "text", nullable: true, unique: false }] : []),
        ...(times ? [{ name: "created_at", type: "timestamp with time zone", nullable: false, default: "now()", unique: false }] : []),
      ],
      settings: { owner_field: owned ? "owner_id" : null, events: true, search: given.filter((column) => column.type === "text").slice(0, 3).map((column) => column.name), operations: { list: read, get: read, create: write === "owner" ? "authenticated" : write, update: write, delete: write } },
    });
  }, { form: true, refresh: [["tables"], ["overview"]], done: "Table created", after: () => void go({ to: "/tables/$table", params: { table: title } }) });
  const taken = names.some((table) => table.name === title);
  const set = (key: number, change: Partial<Draft>) => setColumns(columns.map((column) => (column.key === key ? { ...column, ...change } : column)));
  const own = (next: boolean) => { setOwned(next); if (!next) { if (read === "owner") setRead("authenticated"); if (write === "owner") setWrite("authenticated"); } };
  return (
    <Sheet wide title="New table" submit="Create table" onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!title || taken}>
      <Field label="Name" error={taken && "There is a table with this name."}><Input autoFocus placeholder="orders" value={title} onChange={(event) => setTitle(name(event.target.value))} /></Field>
      <section className="flex flex-col gap-2">
        <h3 className="text-ui font-medium">Columns</h3>
        <div className="flex h-control items-center rounded-control bg-fg/[0.03] px-2.5 text-ui text-faint"><span className="flex-1">id</span>Made for each row</div>
        {columns.map((column) => (
          <div key={column.key} className="flex flex-col gap-2 rounded-control border border-line p-2">
            <div className="flex gap-1.5">
              <Input aria-label="Column name" placeholder="Name" value={column.name} onChange={(event) => set(column.key, { name: name(event.target.value) })} />
              <Select label="Type" value={column.type} options={TYPES} onChange={(type) => set(column.key, { type })} />
              <IconButton icon={Trash2} label="Remove column" onClick={() => setColumns(columns.filter((other) => other.key !== column.key))} />
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-0.5">
              <Checkbox label="Required" checked={!column.nullable} onChange={(event) => set(column.key, { nullable: !event.target.checked })} />
              <Checkbox label="Unique" checked={column.unique} onChange={(event) => set(column.key, { unique: event.target.checked })} />
              <Checkbox label="Links to a table" checked={!!column.references} onChange={(event) => set(column.key, { references: event.target.checked ? { table: "", column: "id", on_delete: "cascade" } : null })} />
            </div>
            {column.references && <LinkFields value={column.references} tables={names} onChange={(references, type) => set(column.key, { references, ...(type ? { type } : {}) })} />}
          </div>
        ))}
        <Button small variant="ghost" icon={Plus} className="self-start" onClick={() => setColumns([...columns, draft()])}>Add column</Button>
      </section>
      <div className="flex flex-col gap-3">
        <Switch label="Each row has an owner" hint="Filled in with the id of who made it." checked={owned} onChange={own} />
        <Switch label="Keep when it was made" checked={times} onChange={setTimes} />
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Who can read"><WhoPicker label="Who can read" value={read} onChange={setRead} owner={owned} /></Field>
        <Field label="Who can change"><WhoPicker label="Who can change" value={write} onChange={setWrite} owner={owned} /></Field>
      </div>
    </Sheet>
  );
}
function LinkFields({ value, tables, onChange }: { value: NonNullable<NewColumn["references"]>; tables: Table[]; onChange: (value: NonNullable<NewColumn["references"]>, type?: string) => void }) {
  return (
    <div className="flex items-center gap-1.5">
      <Link2 size={15} className="shrink-0 text-faint" />
      <Select label="Table it links to" placeholder="Table" value={value.table} options={tables.map((table) => table.name)} onChange={(chosen) => { const table = tables.find((one) => one.name === chosen); const column = table?.primary_key ?? "id"; onChange({ ...value, table: chosen, column }, table?.columns.find((one) => one.name === column)?.type); }} />
      <Select label="When the linked row is deleted" value={value.on_delete} options={ON_DELETE} onChange={(on_delete) => onChange({ ...value, on_delete })} />
    </div>
  );
}
/** Adds a column, or changes one. */
export function ColumnSheet({ table, column, tables, onClose, onDelete }: { table: Table; column?: Column; tables: Table[]; onClose: () => void; onDelete?: () => void }) {
  const link = column && table.links.find((one) => one.column === column.name);
  const [form, setForm] = useState<NewColumn>(() => (column ? { name: column.name, type: column.type, nullable: column.nullable, unique: column.unique, default: column.default, references: link ? { table: link.table, column: link.to, on_delete: "cascade" } : null } : draft()));
  const [linked, setLinked] = useState(!!link);
  const set = (change: Partial<NewColumn>) => setForm({ ...form, ...change });
  const save = useAction(async () => {
    const { name: title, type, nullable, unique, default: standard, references } = form;
    const full = { name: title, type, nullable, unique, default: standard || null, references: linked ? references : null };
    if (!column) return void (await addColumn(table.name, full));
    // only what changed is sent
    const change = {
      ...(title !== column.name && { rename: title }), ...(type !== column.type && { type }), ...(nullable !== column.nullable && { nullable }), ...(unique !== column.unique && { unique }),
      ...((standard || null) !== column.default && { default: standard || null }), ...((linked !== !!link || (linked && (references?.table !== link?.table || references?.on_delete !== "cascade"))) && { references: linked ? references : null }),
    };
    if (Object.keys(change).length) await changeColumn(table.name, column.name, change);
  }, { form: true, refresh: [["tables"], ["rows", table.name]], done: "Saved", after: onClose });
  const key = column?.name === table.primary_key;
  return (
    <Sheet title={column ? column.name : "New column"} onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!form.name || (linked && !form.references?.table)} actions={column && !key && onDelete && <IconButton icon={Trash2} label="Delete column" onClick={onDelete} />}>
      <Field label="Name"><Input autoFocus={!column} value={form.name} onChange={(event) => set({ name: name(event.target.value) })} /></Field>
      <Field label="Type"><Select value={form.type} options={TYPES.some((type) => type.value === form.type) ? TYPES : [form.type, ...TYPES]} onChange={(type) => set({ type })} disabled={key} /></Field>
      <Field label="Default" optional hint="As SQL: now(), 0, 'new'"><Input className="font-mono text-xs" value={form.default ?? ""} onChange={(event) => set({ default: event.target.value })} /></Field>
      <Switch label="Required" checked={!form.nullable} onChange={(required) => set({ nullable: !required })} disabled={key} />
      <Switch label="Unique" checked={form.unique} onChange={(unique) => set({ unique })} disabled={key} />
      <Switch label="Links to a table" checked={linked} onChange={(on) => { setLinked(on); if (on && !form.references) set({ references: { table: "", column: "id", on_delete: "cascade" } }); }} />
      {linked && form.references && <LinkFields value={form.references} tables={tables} onChange={(references, type) => set({ references, ...(type ? { type } : {}) })} />}
    </Sheet>
  );
}
