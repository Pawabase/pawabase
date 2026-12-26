import { useQuery } from "@tanstack/react-query";
import { History, KeyRound, Plus, Trash2, UsersRound } from "lucide-react";
import { useState } from "react";
import { addAdmin, admins, removeAdmin } from "@/api/auth";
import { audit, keys, makeKey, removeKey, saveSettings, settings, type AuditEntry, type Key, type ProjectSettings } from "@/api/project";
import { useSession } from "@/api/session";
import { moment, pretty } from "@/lib/format";
import { useAction, useList } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Button, Card, Code, confirm, Copyable, CopyButton, Dialog, Empty, ErrorNote, Facts, Field, Filter, IconButton, Input, List, Loading, Page, paged, Password, SearchBox, Segmented, Sheet, Tabs, Tags, Time, Toolbar } from "@/ui";

const TABS = [{ value: "project", label: "Project" }, { value: "keys", label: "Keys" }, { value: "team", label: "Team" }, { value: "activity", label: "Activity" }];
export default function Settings() {
  const url = useUrl();
  const tab = url.get("tab") || "project";
  const [adding, setAdding] = useState(false);
  return (
    <Page title="Settings" tabs={<Tabs value={tab} tabs={TABS} onChange={(next) => url.set({ tab: next === "project" ? null : next, q: null, kind: null, action: null, actor: null })} />} actions={(tab === "keys" || tab === "team") && <Button variant="primary" icon={Plus} onClick={() => setAdding(true)}>{tab === "keys" ? "New key" : "Add person"}</Button>}>
      {tab === "keys" ? <Keys adding={adding} onAdd={setAdding} /> : tab === "team" ? <Team adding={adding} onAdd={setAdding} /> : tab === "activity" ? <Activity /> : <Project />}
    </Page>
  );
}
function Project() {
  const { data, error, refetch } = useQuery(settings);
  return error ? <ErrorNote error={error} retry={() => void refetch()} /> : data ? <ProjectForm key={JSON.stringify(data)} start={data} /> : <Loading />;
}
function ProjectForm({ start }: { start: ProjectSettings }) {
  const [origins, setOrigins] = useState(start.allowed_origins ?? []);
  const save = useAction(() => saveSettings({ allowed_origins: origins }), { refresh: [["settings"]], done: "Saved" });
  const bad = origins.find((origin) => origin !== "*" && !/^https?:\/\/[^/\s]+$/.test(origin));
  return (
    <div className="flex w-full max-w-[720px] flex-col gap-4">
      <Card title="Address"><Copyable text={start.public_url || location.origin} /></Card>
      <Card title="Websites that may use the API" footer={<Button variant="primary" busy={save.busy} disabled={!!bad || JSON.stringify(origins) === JSON.stringify(start.allowed_origins ?? [])} onClick={() => save.run()}>Save</Button>}>
        <Field label="Websites" hint="Empty lets any website ask. Policies still decide what it gets." error={bad && `${bad} is not a website's address. Write it as https://app.example.com`}><Tags value={origins} onChange={setOrigins} placeholder="https://app.example.com" /></Field>
      </Card>
    </div>
  );
}
function Keys({ adding, onAdd }: { adding: boolean; onAdd: (on: boolean) => void }) {
  const url = useUrl();
  const query = useQuery(keys);
  const [made, setMade] = useState<string | null>(null);
  const [q, kind] = [url.get("q").toLowerCase(), url.get("kind")];
  const drop = useAction((key: Key) => removeKey(key.id), { refresh: [["keys"]], done: "Key deleted" });
  return (
    <>
      <Toolbar><SearchBox value={url.get("q")} onChange={(next) => url.set({ q: next })} placeholder="Search keys" /><Filter any="Any kind" value={kind} onChange={(next) => url.set({ kind: next })} options={[{ value: "publishable", label: "Publishable" }, { value: "secret", label: "Secret" }]} /></Toolbar>
      <List query={paged(query, url.page, (key) => key.name.toLowerCase().includes(q) && (!kind || key.kind === kind))} filters={["q", "kind"]} id={(key) => key.id} empty={<Empty icon={KeyRound} title="No keys" />} columns={[
        { head: "Name", cell: (key) => <span className="font-medium">{key.name}</span> },
        { head: "Kind", cell: (key) => (key.kind === "secret" ? "Secret" : "Publishable") },
        { head: "Key", cell: (key) => <span className="flex items-center gap-1"><code className="max-w-64 truncate text-xs text-muted">{key.shown}</code>{key.kind === "publishable" && <CopyButton text={key.shown} />}</span> },
        { head: "Made", cell: (key) => <Time at={key.created_at} /> },
        { head: "By", cell: (key) => <span className="text-muted">{key.created_by ?? "–"}</span> },
        { head: "", right: true, className: "w-12", cell: (key) => <IconButton small icon={Trash2} label={`Delete ${key.name}`} onClick={async () => { if (await confirm({ title: `Delete ${key.name}?`, text: "Everything that uses this key stops working at once.", action: "Delete key", type: key.name })) drop.run(key); }} /> },
      ]} />
      {adding && <KeySheet onClose={() => onAdd(false)} onMade={setMade} />}
      {made && <Dialog title="Your new key" onClose={() => setMade(null)} footer={<Button variant="primary" onClick={() => setMade(null)}>Done</Button>}>{made.startsWith("pb_sk_") && <p className="text-ui text-muted">Keep it on your servers. It is shown once.</p>}<Copyable text={made} /></Dialog>}
    </>
  );
}
function KeySheet({ onClose, onMade }: { onClose: () => void; onMade: (key: string) => void }) {
  const [form, setForm] = useState<{ name: string; kind: Key["kind"] }>({ name: "", kind: "secret" });
  const save = useAction(() => makeKey(form), { form: true, refresh: [["keys"]], after: (made) => { onClose(); onMade(made.key); } });
  return (
    <Sheet title="New key" submit="Make key" onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!form.name.trim()}>
      <Field label="Name"><Input autoFocus placeholder="Billing server" value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} /></Field>
      <Field label="Kind" hint={form.kind === "secret" ? "For your servers. It goes past every policy." : "For apps and browsers. Policies decide what it may do."}><Segmented label="Kind" value={form.kind} onChange={(kind) => setForm({ ...form, kind })} options={[{ value: "secret", label: "Secret" }, { value: "publishable", label: "Publishable" }]} /></Field>
    </Sheet>
  );
}
function Team({ adding, onAdd }: { adding: boolean; onAdd: (on: boolean) => void }) {
  const url = useUrl();
  const me = useSession()?.admin.email;
  const query = useQuery(admins);
  const q = url.get("q").toLowerCase();
  const drop = useAction(removeAdmin, { refresh: [["admins"]], done: "Removed" });
  return (
    <>
      <Toolbar><SearchBox value={url.get("q")} onChange={(next) => url.set({ q: next })} placeholder="Search people" /></Toolbar>
      <List query={paged(query, url.page, (one) => one.email.includes(q))} filters={["q"]} id={(one) => one.id} empty={<Empty icon={UsersRound} title="Nobody here" />} columns={[
        { head: "Person", cell: (one) => <span className="font-medium">{one.email}</span> },
        { head: "Last signed in", cell: (one) => <Time at={one.last_sign_in_at} /> },
        { head: "Added", cell: (one) => <Time at={one.created_at} /> },
        { head: "", right: true, className: "w-12", cell: (one) => one.email !== me && <IconButton small icon={Trash2} label={`Remove ${one.email}`} onClick={async () => { if (await confirm({ title: `Remove ${one.email}?`, text: "They can no longer open Studio.", action: "Remove" })) drop.run(one.id); }} /> },
      ]} />
      {adding && <PersonSheet onClose={() => onAdd(false)} />}
    </>
  );
}
function PersonSheet({ onClose }: { onClose: () => void }) {
  const [form, setForm] = useState({ email: "", password: "" });
  const save = useAction(() => addAdmin(form), { form: true, refresh: [["admins"]], done: "Added", after: onClose });
  return (
    <Sheet title="Add person" submit="Add" onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!form.email.includes("@") || form.password.length < 10}>
      <Field label="Email"><Input autoFocus type="email" value={form.email} onChange={(event) => setForm({ ...form, email: event.target.value.trim() })} /></Field>
      <Field label="Password" hint="10 characters or more. Tell them yourself; it is not emailed."><Password autoComplete="new-password" value={form.password} onChange={(event) => setForm({ ...form, password: event.target.value })} /></Field>
    </Sheet>
  );
}
const PLACES: [string, string][] = [["table", "Tables"], ["column", "Columns"], ["index", "Indexes"], ["policy", "Policies"], ["sql", "SQL"], ["function", "Functions"], ["user", "Users"], ["files", "Files"], ["webhook", "Webhooks"], ["realtime", "Realtime"], ["key", "Keys"], ["admin", "Team"], ["settings", "Settings"]];
/** `table.changed` as a sentence starts: "Table changed". */
const say = (action: string) => action.replace(/[._]/g, " ").replace(/^./, (c) => c.toUpperCase());
function Activity() {
  const url = useUrl();
  const [open, setOpen] = useState<AuditEntry | null>(null);
  const [action, actor] = [url.get("action"), url.get("actor")];
  const team = useQuery(admins);
  const query = useList(audit({ action, actor, page: url.page }));
  return (
    <>
      <Toolbar>
        <Filter any="Any change" value={action} onChange={(next) => url.set({ action: next })} options={PLACES.map(([value, label]) => ({ value, label }))} />
        <Filter className="w-52" any="Anyone" value={actor} onChange={(next) => url.set({ actor: next })} options={(team.data ?? []).map((one) => one.email)} />
      </Toolbar>
      <List query={query} filters={["action", "actor"]} id={(entry) => String(entry.id)} onOpen={setOpen} empty={<Empty icon={History} title="Nothing has been changed yet" />} columns={[
        { head: "When", cell: (entry) => <Time at={entry.at} /> },
        { head: "What", cell: (entry) => say(entry.action) },
        { head: "On", cell: (entry) => <span className="font-medium">{entry.target || "–"}</span> },
        { head: "Who", cell: (entry) => <span className="text-muted">{entry.actor ?? "–"}</span> },
      ]} />
      {open && <Sheet title={say(open.action)} onClose={() => setOpen(null)}><Facts items={[["On", open.target || "–"], ["Who", open.actor ?? "–"], ["When", moment(open.at)], ["Address", open.ip ?? "–"]]} />{Object.keys(open.details ?? {}).length > 0 && <Code className="max-h-96">{pretty(open.details)!}</Code>}</Sheet>}
    </>
  );
}
