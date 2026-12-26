import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { Code, KeyRound, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { createFunction, functions, removeValue, setValue, values, type Access, type Fn } from "@/api/functions";
import { count } from "@/lib/format";
import { useAction } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Button, confirm, Empty, Field, Filter, IconButton, Input, List, Page, paged, Password, SearchBox, Sheet, Tabs, Time, Toolbar } from "@/ui";
import { AccessPicker, sayAccess } from "./access";

const TABS = [{ value: "functions", label: "Functions" }, { value: "values", label: "Values" }];
export default function Functions() {
  const url = useUrl();
  const tab = url.get("tab") || "functions";
  const [adding, setAdding] = useState(false);
  const add = tab === "values" ? "New value" : "New function";
  return (
    <Page title="Functions" tabs={<Tabs value={tab} tabs={TABS} onChange={(next) => url.set({ tab: next === "functions" ? null : next, q: null, access: null })} />} actions={<Button variant="primary" icon={Plus} onClick={() => setAdding(true)}>{add}</Button>}>
      {tab === "values" ? <Values adding={adding} onAdd={setAdding} /> : <Fns adding={adding} onAdd={setAdding} />}
    </Page>
  );
}
function Fns({ adding, onAdd }: { adding: boolean; onAdd: (on: boolean) => void }) {
  const url = useUrl();
  const go = useNavigate();
  const [q, access] = [url.get("q"), url.get("access")];
  const all = useQuery(functions({ per_page: 200 }));
  const query = paged({ ...all, data: all.data?.data } as UseQueryResult<Fn[]>, url.page, (fn) => (!q || `${fn.name} ${fn.description}`.toLowerCase().includes(q.toLowerCase())) && (!access || (access === "roles" ? Array.isArray(fn.access) : fn.access === access)));
  return (
    <>
      <Toolbar>
        <SearchBox value={q} onChange={(next) => url.set({ q: next })} placeholder="Search functions" />
        <Filter any="Called by" value={access} onChange={(next) => url.set({ access: next })} options={[{ value: "public", label: "Anyone" }, { value: "key", label: "Any app with a key" }, { value: "signed_in", label: "Signed in" }, { value: "roles", label: "People with a role" }]} />
      </Toolbar>
      <List query={query} filters={["q", "access"]} id={(fn) => fn.name} onOpen={(fn) => void go({ to: "/functions/$name", params: { name: fn.name } })} empty={<Empty icon={Code} title="No functions yet" text="Code of yours that runs beside your data."><Button variant="primary" onClick={() => onAdd(true)}>New function</Button></Empty>} columns={[
        { head: "Name", cell: (fn) => <span className="flex flex-col leading-tight"><span className="font-medium">{fn.name}</span>{fn.description && <span className="truncate text-xs text-faint">{fn.description}</span>}</span> },
        { head: "Called by", cell: (fn) => <span className="text-muted">{sayAccess(fn.access)}</span> },
        { head: "Runs today", right: true, cell: (fn) => count(fn.runs_today) },
        { head: "Failed today", right: true, cell: (fn) => <span className={fn.failed_today ? "text-danger" : "text-faint"}>{count(fn.failed_today)}</span> },
        { head: "Deployed", cell: (fn) => <Time at={fn.updated_at} /> },
      ]} />
      {adding && <NewFunction onClose={() => onAdd(false)} />}
    </>
  );
}
const starter = (name: string) => `export default async function ${name.replace(/[^a-zA-Z0-9]+(.)?/g, (_, c: string | undefined) => (c ? c.toUpperCase() : "")) || "handler"}(request: Request): Promise<Response> {
  const { name = "world" } = await request.json().catch(() => ({}));
  console.log("called by", name);
  return Response.json({ message: \`Hello, \${name}\` });
}
`;
function NewFunction({ onClose }: { onClose: () => void }) {
  const go = useNavigate();
  const [form, setForm] = useState({ name: "", description: "", access: "key" as Access });
  const save = useAction(() => createFunction({ ...form, source: starter(form.name) }), { form: true, refresh: [["functions"], ["overview"]], after: () => void go({ to: "/functions/$name", params: { name: form.name } }) });
  return (
    <Sheet title="New function" submit="Create function" onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!/^[a-z]/.test(form.name) || (Array.isArray(form.access) && !form.access.length)}>
      <Field label="Name" hint="Part of its address."><Input autoFocus placeholder="send-receipt" value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value.toLowerCase().replace(/[^a-z0-9-_]+/g, "-") })} /></Field>
      <Field label="Description" optional><Input value={form.description} onChange={(event) => setForm({ ...form, description: event.target.value })} /></Field>
      <Field label="Who can call it"><AccessPicker value={form.access} onChange={(access) => setForm({ ...form, access })} /></Field>
    </Sheet>
  );
}
function Values({ adding, onAdd }: { adding: boolean; onAdd: (on: boolean) => void }) {
  const url = useUrl();
  const query = useQuery(values);
  const [changing, setChanging] = useState("");
  const q = url.get("q").toLowerCase();
  const drop = useAction(removeValue, { refresh: [["values"]], done: "Deleted" });
  return (
    <>
      <Toolbar><SearchBox value={url.get("q")} onChange={(next) => url.set({ q: next })} placeholder="Search values" /></Toolbar>
      <List query={paged(query, url.page, (one) => one.name.toLowerCase().includes(q))} filters={["q"]} id={(one) => one.name} onOpen={(one) => setChanging(one.name)} empty={<Empty icon={KeyRound} title="No values yet" text="Keys and settings your functions read. They are never shown again."><Button onClick={() => onAdd(true)}>New value</Button></Empty>} columns={[
        { head: "Name", cell: (one) => <code className="text-xs font-medium">{one.name}</code> },
        { head: "Value", cell: () => <span className="text-faint">Hidden</span> },
        { head: "Changed", cell: (one) => <Time at={one.updated_at} /> },
        { head: "", right: true, className: "w-12", cell: (one) => <IconButton small icon={Trash2} label={`Delete ${one.name}`} onClick={async () => { if (await confirm({ title: `Delete ${one.name}?`, text: "Functions that read it get nothing.", action: "Delete" })) drop.run(one.name); }} /> },
      ]} />
      {(adding || changing) && <ValueSheet key={changing} name={changing} onClose={() => { onAdd(false); setChanging(""); }} />}
    </>
  );
}
function ValueSheet({ name: given, onClose }: { name: string; onClose: () => void }) {
  const [name, setName] = useState(given);
  const [value, set] = useState("");
  const save = useAction(() => setValue(name, value), { form: true, refresh: [["values"]], done: "Saved", after: onClose });
  return (
    <Sheet title={given || "New value"} onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!name || !value}>
      {!given && <Field label="Name"><Input autoFocus className="font-mono text-xs" placeholder="PAYSTACK_SECRET" value={name} onChange={(event) => setName(event.target.value.toUpperCase().replace(/[^A-Z0-9_]+/g, "_"))} /></Field>}
      <Field label={given ? "New value" : "Value"}><Password autoFocus={!!given} autoComplete="new-password" value={value} onChange={(event) => set(event.target.value)} /></Field>
    </Sheet>
  );
}
