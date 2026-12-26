import { useQuery } from "@tanstack/react-query";
import { KeyRound, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { addIndex, dropColumn, dropIndex, indexes, type Column, type Table as TableInfo } from "@/api/tables";
import { typeName } from "@/lib/columns";
import { bytes } from "@/lib/format";
import { useAction } from "@/lib/query";
import { Button, Card, confirm, ErrorNote, Field, IconButton, Loading, Sheet, Switch, Table, Tags } from "@/ui";
import { ColumnSheet } from "./create";

export function ColumnsTab({ table, tables }: { table: TableInfo; tables: TableInfo[] }) {
  const [open, setOpen] = useState<Column | "new" | null>(null);
  const [indexing, setIndexing] = useState(false);
  const list = useQuery(indexes(table.name));
  const drop = useAction((column: string) => dropColumn(table.name, column), { refresh: [["tables"], ["rows", table.name]], done: "Column deleted", after: () => setOpen(null) });
  const dropped = useAction((index: string) => dropIndex(table.name, index), { refresh: [["indexes", table.name]], done: "Index deleted" });
  const ask = async (column: Column) => { if (await confirm({ title: `Delete ${column.name}?`, text: "What it holds in every row is gone for good.", action: "Delete column" })) drop.run(column.name); };
  return (
    <>
      <Card flush title="Columns" actions={<Button small icon={Plus} onClick={() => setOpen("new")}>Add column</Button>}>
        <Table
          rows={table.columns} id={(column) => column.name} onOpen={setOpen}
          columns={[
            { head: "Name", cell: (column) => <span className="flex items-center gap-2 font-medium">{column.name}{column.name === table.primary_key && <KeyRound size={13} className="text-faint" aria-label="Primary key" />}</span> },
            { head: "Type", cell: (column) => <code className="text-xs text-muted">{typeName(column.type)}</code> },
            { head: "Required", cell: (column) => (column.nullable ? <span className="text-faint">No</span> : "Yes") },
            { head: "Unique", cell: (column) => (column.unique ? "Yes" : <span className="text-faint">No</span>) },
            { head: "Default", cell: (column) => <code className="text-xs text-faint">{column.default ?? "–"}</code> },
            { head: "Links to", cell: (column) => { const link = table.links.find((one) => one.column === column.name); return link ? `${link.table}.${link.to}` : <span className="text-faint">–</span>; } },
          ]}
        />
      </Card>
      <Card flush title="Indexes" actions={<Button small icon={Plus} onClick={() => setIndexing(true)}>Add index</Button>}>
        {list.error ? <div className="p-4"><ErrorNote error={list.error} /></div> : !list.data ? <Loading rows={2} /> : (
          <Table
            rows={list.data} id={(index) => index.name}
            columns={[
              { head: "Columns", cell: (index) => <span className="font-medium">{index.columns.join(", ")}</span> },
              { head: "Name", cell: (index) => <code className="text-xs text-muted">{index.name}</code> },
              { head: "Unique", cell: (index) => (index.unique ? "Yes" : <span className="text-faint">No</span>) },
              { head: "Size", right: true, cell: (index) => bytes(index.bytes) },
              { head: "", right: true, className: "w-12", cell: (index) => !(index.columns.length === 1 && index.columns[0] === table.primary_key) && <IconButton small icon={Trash2} label="Delete index" onClick={async () => { if (await confirm({ title: `Delete ${index.name}?`, action: "Delete index" })) dropped.run(index.name); }} /> },
            ]}
          />
        )}
      </Card>
      {open && <ColumnSheet table={table} tables={tables} column={open === "new" ? undefined : open} onClose={() => setOpen(null)} onDelete={open === "new" ? undefined : () => void ask(open)} />}
      {indexing && <IndexSheet table={table} onClose={() => setIndexing(false)} />}
    </>
  );
}
function IndexSheet({ table, onClose }: { table: TableInfo; onClose: () => void }) {
  const [columns, setColumns] = useState<string[]>([]);
  const [unique, setUnique] = useState(false);
  const save = useAction(() => addIndex(table.name, { columns, unique }), { form: true, refresh: [["indexes", table.name], ["tables"]], done: "Index added", after: onClose });
  const wrong = columns.filter((name) => !table.columns.some((column) => column.name === name));
  return (
    <Sheet title="New index" submit="Add index" onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!columns.length || !!wrong.length}>
      <Field label="Columns" hint="In the order they are searched or sorted by." error={wrong.length > 0 && `There is no column called ${wrong[0]}.`}><Tags value={columns} onChange={setColumns} suggest={table.columns.map((column) => column.name)} /></Field>
      <Switch label="No two rows the same" checked={unique} onChange={setUnique} />
    </Sheet>
  );
}
