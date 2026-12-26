import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { BookOpen, Download } from "lucide-react";
import { openapi, OPERATIONS, tables, typescript, type Table as TableInfo } from "@/api/tables";
import { functions } from "@/api/functions";
import { changesOf } from "@/api/realtime";
import { look, typeName } from "@/lib/columns";
import { useConnection } from "@/lib/connection";
import { describe } from "@/lib/policy";
import { useAction } from "@/lib/query";
import { callSnippets, connectSnippets, type Call } from "@/lib/snippets";
import { useUrl } from "@/lib/url";
import { Button, Card, Copyable, Empty, ErrorNote, Field, Loading, Menu, Page, SearchBox, Snippets, Table } from "@/ui";

type Topic = { id: string; label: string };
const START: Topic[] = [{ id: "", label: "Connect" }, { id: "sign-in", label: "Sign-in" }, { id: "files", label: "Files" }, { id: "realtime", label: "Realtime" }];

export default function ApiDocs() {
  const url = useUrl();
  const all = useQuery(tables);
  const spec = useQuery(openapi);
  const fns = useQuery(functions({ per_page: 200 }));
  const { url: base, key = "YOUR_KEY" } = useConnection();
  const topic = url.get("on");
  const q = url.get("q").toLowerCase();
  const save = (name: string, text: string, type: string) => { const at = URL.createObjectURL(new Blob([text], { type })); Object.assign(document.createElement("a"), { href: at, download: name }).click(); URL.revokeObjectURL(at); };
  const types = useAction(async () => save("pawabase.d.ts", await typescript(), "text/plain"));
  // the document says which tables the API serves
  const paths = Object.keys((spec.data?.paths as object | undefined) ?? {});
  const shown = (all.data ?? []).filter((table) => table.exposed && (!spec.data || paths.length === 0 || paths.some((path) => path.endsWith(`/${table.name}`))));
  const groups: [string, Topic[]][] = [["", START], ["Tables", shown.map((table) => ({ id: `table:${table.name}`, label: table.name }))], ["Functions", (fns.data?.data ?? []).map((fn) => ({ id: `function:${fn.name}`, label: fn.name }))]];
  const table = shown.find((one) => topic === `table:${one.name}`);
  const fn = fns.data?.data.find((one) => topic === `function:${one.name}`);
  const show = (call: Call) => <Snippets items={callSnippets(base, key, call)} />;
  return (
    <Page fill title="API docs" actions={<Menu label="Download" trigger={(props) => <Button {...props} icon={Download} busy={types.busy}>Download</Button>} items={[{ label: "OpenAPI", disabled: !spec.data, onSelect: () => save("openapi.json", JSON.stringify(spec.data, null, 2), "application/json") }, { label: "TypeScript types", onSelect: () => types.run() }]} />}>
      <div className="flex min-h-0 flex-1 border-t border-line max-md:flex-col">
        <nav aria-label="Topics" className="flex w-56 shrink-0 flex-col gap-4 overflow-y-auto border-r border-line p-3 max-md:max-h-52 max-md:w-full max-md:border-r-0 max-md:border-b">
          <SearchBox className="w-full" value={url.get("q")} onChange={(next) => url.set({ q: next })} />
          {groups.map(([name, topics]) => { const found = topics.filter((one) => one.label.toLowerCase().includes(q)); return found.length > 0 && (
            <div key={name} className="flex flex-col gap-px">{name && <h2 className="px-2 pb-1 text-xs font-medium text-faint">{name}</h2>}{found.map((one) => <button key={one.id} type="button" aria-current={topic === one.id || undefined} onClick={() => url.set({ on: one.id })} className="h-control-sm shrink-0 truncate rounded-control px-2 text-left text-ui text-muted hover:bg-hover aria-[current]:bg-press aria-[current]:text-fg">{one.label}</button>)}</div>
          ); })}
        </nav>
        <main key={topic} className="min-h-0 min-w-0 flex-1 overflow-y-auto p-6 max-sm:p-4">
          <div className="flex w-full max-w-[760px] flex-col gap-4">
            {all.error ? <ErrorNote error={all.error} /> : !all.data ? <Loading /> : table ? <TableDocs table={table} show={show} />
              : fn ? <Card title={fn.name}>{fn.description && <p className="text-ui text-muted">{fn.description}</p>}{show({ method: "POST", path: `/functions/v1/${fn.name}`, body: {}, signedIn: Array.isArray(fn.access) || fn.access === "signed_in", js: `const answer = await fetch("${base}/functions/v1/${fn.name}", {\n  method: "POST",\n  headers: { apikey: "${key}", "content-type": "application/json" },\n  body: JSON.stringify({}),\n});` })}</Card>
              : topic === "sign-in" ? <>
                <Card title="Sign up">{show({ method: "POST", path: "/auth/v1/signup", body: { email: "ada@example.com", password: "a long password" }, js: 'const { user, session } = await pawabase.auth.signUp({\n  email: "ada@example.com",\n  password: "a long password",\n});' })}</Card>
                <Card title="Sign in">{show({ method: "POST", path: "/auth/v1/token", query: { grant_type: "password" }, body: { email: "ada@example.com", password: "a long password" }, js: 'const result = await pawabase.auth.signInWithPassword({\n  email: "ada@example.com",\n  password: "a long password",\n});' })}</Card>
                <Card title="Who is signed in">{show({ method: "GET", path: "/auth/v1/user", signedIn: true, js: "const user = await pawabase.auth.getUser();" })}</Card>
              </> : topic === "files" ? <>
                <Card title="Upload a file">{show({ method: "PUT", path: "/storage/v1/object/avatars/ada.png", signedIn: true, js: 'await pawabase.storage.from("avatars").upload("ada.png", file);' })}</Card>
                <Card title="List files">{show({ method: "GET", path: "/storage/v1/list/avatars", query: { limit: "50" }, signedIn: true, js: 'const { files } = await pawabase.storage.from("avatars").list({ limit: 50 });' })}</Card>
                <Card title="A link that stops working">{show({ method: "POST", path: "/storage/v1/sign/avatars/ada.png", body: { method: "GET", expires_in: 3600 }, signedIn: true, js: 'const { url } = await pawabase.storage\n  .from("avatars")\n  .createSignedUrl("ada.png", { expiresIn: 3600 });' })}</Card>
              </> : topic === "realtime" ? <>
                <Card title="Send a message">{show({ method: "POST", path: "/realtime/v1/publish", body: { channel: "chat:lobby", event: "message", payload: { text: "Hello" } }, js: 'await pawabase.realtime.publish("chat:lobby", "message", { text: "Hello" });' })}</Card>
                <Card title="Rows that stay up to date">{show({ method: "GET", path: "/realtime/v1/sse", query: { channels: changesOf(shown[0]?.name ?? "orders") }, js: `const open = pawabase.realtime.live("${shown[0]?.name ?? "orders"}", { sort: "-created_at", limit: 20 });\nopen.onChange(({ data }) => render(data));` })}</Card>
              </> : topic === "" ? <Card title="Connect"><div className="grid gap-4 sm:grid-cols-2"><Field label="Address"><Copyable text={base} /></Field><Field label="Publishable key"><Copyable text={key} /></Field></div><Snippets items={connectSnippets(base, key)} /></Card>
              : <Empty icon={BookOpen} title="This is not in the API" />}
          </div>
        </main>
      </div>
    </Page>
  );
}
/** An example row, from the kinds of its fields. */
function example(table: TableInfo) {
  const value = (type: string, name: string) => ({ number: 1, boolean: true, time: "2026-01-31T09:00:00Z", date: "2026-01-31", json: type.endsWith("[]") ? ["one"] : {}, text: name === "email" ? "ada@example.com" : name.replaceAll("_", " "), other: type === "uuid" ? "0b9f1c52-7c1e-4a83-9a39-1d2f6f0a5a11" : "…" })[look(type)];
  const given = table.columns.filter((column) => !column.generated && column.name !== table.primary_key && column.name !== table.settings.owner_field && !table.settings.readonly.includes(column.name) && !table.settings.hidden.includes(column.name) && !column.default?.startsWith("now("));
  return Object.fromEntries((given.some((column) => !column.nullable) ? given.filter((column) => !column.nullable || !column.default) : given).slice(0, 5).map((column) => [column.name, value(column.type, column.name)]));
}
function TableDocs({ table, show }: { table: TableInfo; show: (call: Call) => ReactNode }) {
  const path = `/rest/v1/${table.name}`;
  const id = "0b9f1c52-7c1e-4a83-9a39-1d2f6f0a5a11";
  const row = example(table);
  const first = Object.entries(row).find(([, value]) => typeof value !== "object");
  const change = first ? { [first[0]]: first[1] } : {};
  const js = (value: unknown) => JSON.stringify(value, null, 2).replace(/"([a-z_]\w*)":/g, "$1:");
  const recent = table.columns.some((column) => column.name === "created_at");
  const from = `pawabase.from("${table.name}")`;
  const calls: Record<(typeof OPERATIONS)[number], [string, Call]> = {
    list: ["List rows", { method: "GET", path, query: { ...(recent && { sort: "-created_at" }), per_page: "20" }, js: `const { data } = await ${from}${recent ? '\n  .order("created_at", "desc")' : ""}\n  .perPage(20);` }],
    get: ["Read one row", { method: "GET", path: `${path}/${id}`, js: `const row = await ${from}.get("${id}");` }],
    create: ["Add a row", { method: "POST", path, body: row, js: `const row = await ${from}.create(${js(row)});` }],
    update: ["Change a row", { method: "PATCH", path: `${path}/${id}`, body: change, js: `const row = await ${from}.update("${id}", ${js(change)});` }],
    delete: ["Delete a row", { method: "DELETE", path: `${path}/${id}`, js: `await ${from}.delete("${id}");` }],
  };
  return (
    <>
      <h2 className="text-title">{table.name}</h2>
      <Card flush title="Fields"><Table rows={table.columns.filter((column) => !table.settings.hidden.includes(column.name))} id={(column) => column.name} columns={[
        { head: "Name", cell: (column) => <span className="font-medium">{column.name}</span> }, { head: "Type", cell: (column) => <code className="text-xs text-muted">{typeName(column.type)}</code> },
        { head: "Required", cell: (column) => (!column.nullable && !column.default && !column.generated ? "Yes" : <span className="text-faint">No</span>) },
      ]} /></Card>
      {OPERATIONS.map((operation) => {
        const rule = table.settings.operations[operation];
        const off = rule === undefined || rule === false;
        const [title, call] = calls[operation];
        return <Card key={operation} title={title} actions={<span className="max-w-72 truncate text-ui text-faint">{off ? "Only with a secret key" : describe(rule)}</span>}>{show({ ...call, signedIn: !off && rule !== "public" && rule !== true })}</Card>;
      })}
    </>
  );
}
