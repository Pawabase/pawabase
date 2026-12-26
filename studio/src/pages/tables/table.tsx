import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import { ChevronLeft, Ellipsis, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";
import { changeTable, dropTable, tables } from "@/api/tables";
import { useAction } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Button, confirm, Dialog, Empty, ErrorNote, IconButton, Input, Loading, Menu, Page, Tabs } from "@/ui";
import { AccessTab } from "./access";
import { ColumnsTab } from "./columns";
import { RowsTab } from "./rows";

export default function TablePage() {
  const { table: name } = useParams({ strict: false }) as { table: string };
  const url = useUrl();
  const go = useNavigate();
  const all = useQuery(tables);
  const table = all.data?.find((one) => one.name === name);
  const [renaming, setRenaming] = useState<string | null>(null);
  const rename = useAction((next: string) => changeTable(name, { rename: next }), { refresh: [["tables"]], after: (_, next) => { setRenaming(null); void go({ to: "/tables/$table", params: { table: next }, replace: true }); } });
  const drop = useAction(() => dropTable(name), { refresh: [["tables"], ["overview"]], done: "Table deleted", after: () => void go({ to: "/tables" }) });
  const tab = url.get("tab") || "rows";
  return (
    <Page
      fill={tab === "rows" && !!table}
      title={<span className="flex items-center gap-1"><Link to="/tables" aria-label="All tables" className="-ml-1.5 grid size-7 place-items-center rounded-chip text-faint hover:bg-hover hover:text-fg"><ChevronLeft size={17} /></Link><span className="truncate">{name}</span></span>}
      actions={table && <Menu label="Table" trigger={(props) => <IconButton {...props} icon={Ellipsis} label="More" />} items={[
        { label: "Rename", icon: Pencil, onSelect: () => setRenaming(name) },
        { label: "Delete table", icon: Trash2, danger: true, onSelect: async () => { if (await confirm({ title: `Delete ${name}?`, text: "The table and every row in it are gone for good.", action: "Delete table", type: name })) drop.run(); } },
      ]} />}
      tabs={<Tabs value={tab} onChange={(next) => url.set({ tab: next === "rows" ? null : next })} tabs={[{ value: "rows", label: "Rows" }, { value: "columns", label: "Columns" }, { value: "access", label: "Access" }]} />}
    >
      {all.error && !all.data ? <ErrorNote error={all.error} retry={() => void all.refetch()} /> : !all.data ? <Loading /> : !table ? <Empty title={`There is no table called ${name}`} />
        : tab === "rows" ? <RowsTab key={name} table={table} tables={all.data} /> : tab === "columns" ? <ColumnsTab table={table} tables={all.data} /> : <AccessTab key={name} table={table} />}
      {renaming !== null && (
        <Dialog title="Rename table" onClose={() => setRenaming(null)} footer={<><Button onClick={() => setRenaming(null)}>Cancel</Button><Button variant="primary" busy={rename.busy} disabled={!renaming || renaming === name} onClick={() => rename.run(renaming)}>Rename</Button></>}>
          <Input autoFocus aria-label="Name" value={renaming} onChange={(event) => setRenaming(event.target.value.toLowerCase().replace(/[^a-z0-9_]+/g, "_"))} />
        </Dialog>
      )}
    </Page>
  );
}
