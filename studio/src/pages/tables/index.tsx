import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { Plus, Table2 } from "lucide-react";
import { tables } from "@/api/tables";
import { bytes, count } from "@/lib/format";
import { useUrl } from "@/lib/url";
import { Button, Empty, Filter, List, Page, paged, SearchBox, State, Toolbar } from "@/ui";
import { CreateTable } from "./create";

export default function Tables() {
  const url = useUrl();
  const go = useNavigate();
  const query = useQuery(tables);
  const [q, shown] = [url.get("q").toLowerCase(), url.get("api")];
  const create = () => url.set({ new: "1" });
  return (
    <Page title="Tables" actions={<Button variant="primary" icon={Plus} onClick={create}>New table</Button>}>
      <Toolbar>
        <SearchBox value={url.get("q")} onChange={(next) => url.set({ q: next })} placeholder="Search tables" />
        <Filter any="In the API or not" value={shown} onChange={(next) => url.set({ api: next })} options={[{ value: "on", label: "In the API" }, { value: "off", label: "Not in the API" }]} />
      </Toolbar>
      <List
        query={paged(query, url.page, (table) => table.name.toLowerCase().includes(q) && (!shown || (shown === "on") === table.exposed))}
        filters={["q", "api"]} id={(table) => table.name} onOpen={(table) => void go({ to: "/tables/$table", params: { table: table.name } })}
        empty={<Empty icon={Table2} title="No tables yet"><Button variant="primary" onClick={create}>New table</Button></Empty>}
        columns={[
          { head: "Name", cell: (table) => <span className="font-medium">{table.name}</span> },
          { head: "Rows", right: true, cell: (table) => count(table.rows) },
          { head: "Size", right: true, cell: (table) => bytes(table.bytes) },
          { head: "Columns", right: true, cell: (table) => table.columns.length },
          { head: "API", cell: (table) => (table.exposed ? <State tone="ok">On</State> : <State tone="quiet">Off</State>) },
          { head: "Events", cell: (table) => (table.settings.events ? <State tone="ok">On</State> : <State tone="quiet">Off</State>) },
        ]}
      />
      {url.get("new") && <CreateTable names={query.data ?? []} onClose={() => url.set({ new: null })} />}
    </Page>
  );
}
