import { useQuery } from "@tanstack/react-query";
import { Link, useBlocker, useNavigate, useParams } from "@tanstack/react-router";
import clsx from "clsx";
import { ChevronLeft, Trash2 } from "lucide-react";
import { useState } from "react";
import { changeFunction, checkSource, deleteFunction, fn, restoreVersion, versions, type Fn, type Problem } from "@/api/functions";
import { ApiError } from "@/api/http";
import { useConnection } from "@/lib/connection";
import { bytes } from "@/lib/format";
import { useAction } from "@/lib/query";
import { callSnippets } from "@/lib/snippets";
import { useUrl } from "@/lib/url";
import { RunList, RUN_STATES } from "@/runs/Runs";
import { Button, Card, CodeEditor, confirm, Copyable, Empty, ErrorNote, Field, Filter, IconButton, Input, Loading, Page, Segmented, Snippets, Switch, Table, Tabs, Time, toast, Toolbar } from "@/ui";
import { AccessPicker } from "./access";
import { Triggers } from "./triggers";
import { TryPanel } from "./try";

const TABS = ["code", "triggers", "runs", "versions", "settings"].map((value) => ({ value, label: value[0]!.toUpperCase() + value.slice(1) }));
export default function FunctionPage() {
  const { name } = useParams({ strict: false }) as { name: string };
  const { data, error, refetch } = useQuery(fn(name));
  return data ? <Loaded key={name} data={data} /> : <Page title={name}>{error ? <ErrorNote error={error} retry={() => void refetch()} /> : <Loading />}</Page>;
}
function Loaded({ data }: { data: Fn }) {
  const { name } = data;
  const url = useUrl();
  const tab = url.get("tab") || "code";
  const live = data.source ?? "";
  const [draft, setDraft] = useState<string | null>(null);
  const [problems, setProblems] = useState<Problem[]>([]);
  const [side, setSide] = useState<"code" | "try">("code");
  const source = draft ?? live;
  const changed = draft !== null && draft !== live;
  const refresh = [["function", name], ["functions"]];
  const check = useAction(() => checkSource(source), { after: (found) => { setProblems(found.errors ?? []); if (found.ok) toast(`No problems. ${bytes(found.size)}`); } });
  const deploy = useAction(() => changeFunction(name, { source }), { form: true, refresh, done: "Deployed", after: () => { setProblems([]); setDraft(null); } });
  const send = () => { if (changed && !deploy.busy) deploy.run(); };
  useBlocker({ shouldBlockFn: async ({ current, next }) => changed && current.pathname !== next.pathname && !(await confirm({ title: "Leave without deploying?", text: "Your changes to the code are lost.", action: "Leave" })), enableBeforeUnload: () => changed });
  const found = deploy.error instanceof ApiError && Array.isArray(deploy.error.details) ? (deploy.error.details as Problem[]) : problems;
  return (
    <Page
      fill={tab === "code"} tabs={<Tabs value={tab} tabs={TABS} onChange={(next) => url.set({ tab: next === "code" ? null : next, run: null, state: null })} />}
      title={<span className="flex items-center gap-1"><Link to="/functions" aria-label="All functions" className="-ml-1.5 grid size-7 place-items-center rounded-chip text-faint hover:bg-hover hover:text-fg"><ChevronLeft size={17} /></Link><span className="truncate">{name}</span></span>}
      actions={tab === "code" && <>{changed && <span className="text-ui text-faint max-sm:hidden">Not deployed</span>}<Button busy={check.busy} onClick={() => check.run()}>Check</Button><Button variant="primary" busy={deploy.busy} disabled={!changed} title="⌘ S" onClick={send}>Deploy</Button></>}
    >
      {tab === "code" ? (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="p-3 lg:hidden"><Segmented label="Show" value={side} onChange={setSide} options={[{ value: "code", label: "Code" }, { value: "try", label: "Try it" }]} /></div>
          <div className="flex min-h-0 flex-1">
            <div className={clsx("flex min-w-0 flex-1 flex-col", side === "try" && "max-lg:hidden")}>
              <CodeEditor label="Code" language="typescript" className="flex-1" value={source} onChange={(next) => { setDraft(next); if (problems.length) setProblems([]); if (deploy.error) deploy.reset(); }} onRun={send} problems={found} />
              {found.length > 0 ? <ul className="max-h-36 shrink-0 overflow-auto border-t border-line px-4 py-2.5 text-ui text-danger">{found.map((problem, i) => <li key={i}>{problem.line ? `Line ${problem.line}: ` : ""}{problem.message}</li>)}</ul> : deploy.error && <div className="border-t border-line p-3"><ErrorNote error={deploy.error} /></div>}
            </div>
            <aside className={clsx("w-full shrink-0 border-line lg:w-84 lg:border-l", side === "code" && "max-lg:hidden")}><TryPanel name={name} source={changed ? source : undefined} onProblems={setProblems} /></aside>
          </div>
        </div>
      ) : tab === "triggers" ? <Triggers name={name} /> : tab === "versions" ? <Versions name={name} changed={changed} /> : tab === "settings" ? <Settings key={data.updated_at} data={data} />
        : <><Toolbar><Filter any="Any state" value={url.get("state")} onChange={(state) => url.set({ state })} options={Object.entries(RUN_STATES).map(([value, [, label]]) => ({ value, label }))} /></Toolbar><RunList named={false} names={["state"]} query={{ function: name, state: url.get("state") }} /></>}
    </Page>
  );
}
function Versions({ name, changed }: { name: string; changed: boolean }) {
  const { data, error } = useQuery(versions(name));
  const restore = useAction((version: number) => restoreVersion(name, version), { refresh: [["function", name], ["functions"]], done: "This version is live again" });
  return (
    <Card flush title="Versions">
      {error ? <div className="p-4"><ErrorNote error={error} /></div> : !data ? <Loading rows={3} /> : data.length === 0 ? <Empty title="Nothing deployed yet" /> : (
        <Table rows={data} id={(one) => String(one.version)} columns={[
          { head: "Version", cell: (one) => <span className="font-medium">{one.version}</span> },
          { head: "Deployed", cell: (one) => <Time at={one.created_at} /> },
          { head: "By", cell: (one) => <span className="text-muted">{one.created_by ?? "–"}</span> },
          { head: "Size", right: true, cell: (one) => bytes(one.size) },
          { head: "", right: true, cell: (one) => (one.live ? <span className="text-faint">Live</span> : <Button small busy={restore.busy && restore.given === one.version} onClick={async () => { if (await confirm({ title: `Go back to version ${one.version}?`, text: changed ? "Your changes that are not deployed stay in the editor." : undefined, action: "Go back", variant: "primary" })) restore.run(one.version); }}>Go back to this</Button>) },
        ]} />
      )}
    </Card>
  );
}
function Settings({ data }: { data: Fn }) {
  const go = useNavigate();
  const { url, key } = useConnection();
  const start = { description: data.description, access: data.access, admin: data.admin, sql: data.sql, timeout: data.timeout };
  const [form, setForm] = useState(start);
  const set = (change: Partial<typeof form>) => setForm({ ...form, ...change });
  const refresh = [["function", data.name], ["functions"]];
  const save = useAction(() => changeFunction(data.name, form), { refresh, done: "Saved" });
  const drop = useAction(() => deleteFunction(data.name), { refresh: [["functions"], ["overview"]], done: "Function deleted", after: () => void go({ to: "/functions", ignoreBlocker: true }) });
  const path = `/functions/v1/${data.name}`;
  const signedIn = data.access === "signed_in" || Array.isArray(data.access);
  const js = `const answer = await fetch("${url}${path}", {
  method: "POST",
  headers: { ${data.access === "public" ? "" : `apikey: "${key ?? "YOUR_KEY"}", `}${signedIn ? "authorization: `Bearer ${token}`, " : ""}"content-type": "application/json" },
  body: JSON.stringify({ name: "Ada" }),
});
console.log(await answer.json());`;
  return (
    <div className="flex w-full max-w-[720px] flex-col gap-4">
      <Card title="Settings" footer={<Button variant="primary" busy={save.busy} disabled={JSON.stringify(form) === JSON.stringify(start) || (Array.isArray(form.access) && !form.access.length) || !form.timeout} onClick={() => save.run()}>Save</Button>}>
        <Field label="Description" optional><Input value={form.description} onChange={(event) => set({ description: event.target.value })} /></Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Who can call it"><AccessPicker value={form.access} onChange={(access) => set({ access })} /></Field>
          <Field label="Stops after (seconds)"><Input inputMode="numeric" value={form.timeout || ""} onChange={(event) => set({ timeout: Number(event.target.value.replace(/\D/g, "").slice(0, 3)) })} /></Field>
        </div>
        <Switch label="Full access to data" hint="It reads and writes past every policy. Off: it may do what its caller may." checked={form.admin} onChange={(admin) => set({ admin })} />
        <Switch label="May run SQL" checked={form.sql} onChange={(sql) => set({ sql })} />
      </Card>
      <Card title="Call it"><Copyable text={url + path} /><Snippets items={callSnippets(url, key ?? "YOUR_KEY", { method: "POST", path, body: { name: "Ada" }, signedIn, js })} /></Card>
      <Card title="Delete function" actions={<IconButton variant="danger" icon={Trash2} label="Delete function" busy={drop.busy} onClick={async () => { if (await confirm({ title: `Delete ${data.name}?`, text: "Its versions and triggers go with it.", action: "Delete function", type: data.name })) drop.run(); }} />} />
    </div>
  );
}
