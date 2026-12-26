import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import { Ban, ChevronLeft, CircleCheck, Ellipsis, LogOut, ShieldOff, Trash2 } from "lucide-react";
import { useState } from "react";
import { changeUser, deleteUser, history, removeMfa, roles, signOutUser, user, userSessions, type User } from "@/api/auth";
import { methodName, sayKind, waysIn } from "@/lib/providers";
import { useAction, useList } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Button, Card, confirm, CopyButton, Empty, ErrorNote, Facts, Field, IconButton, Input, List, Loading, Menu, Page, Password, State, Switch, Table, Tags, Textarea, Time } from "@/ui";

export default function UserPage() {
  const { id } = useParams({ strict: false }) as { id: string };
  const go = useNavigate();
  const found = useQuery(user(id));
  const refresh = [["user", id], ["users"]];
  const block = useAction((blocked: boolean) => changeUser(id, { blocked }), { refresh, done: "Saved" });
  const out = useAction(() => signOutUser(id), { refresh, done: "Signed out everywhere" });
  const plain = useAction(() => removeMfa(id), { refresh, done: "Second step removed" });
  const drop = useAction(() => deleteUser(id), { refresh: [["users"], ["overview"]], done: "User deleted", after: () => void go({ to: "/users" }) });
  const one = found.data;
  return (
    <Page
      title={<span className="flex items-center gap-1"><Link to="/users" aria-label="All users" className="-ml-1.5 grid size-7 place-items-center rounded-chip text-faint hover:bg-hover hover:text-fg"><ChevronLeft size={17} /></Link><span className="truncate">{one?.email ?? "User"}</span></span>}
      actions={one && <Menu label="User" trigger={(props) => <IconButton {...props} icon={Ellipsis} label="More" />} items={[
        { label: "Sign out everywhere", icon: LogOut, onSelect: () => out.run() },
        ...(one.mfa_enabled ? [{ label: "Remove second step", icon: ShieldOff, onSelect: async () => { if (await confirm({ title: `Remove the second step of ${one.email}?`, text: "For someone who lost their phone. They sign in without it until they set it up again.", action: "Remove" })) plain.run(); } }] : []),
        one.blocked ? { label: "Unblock", icon: CircleCheck, onSelect: () => block.run(false) } : { label: "Block", icon: Ban, onSelect: async () => { if (await confirm({ title: `Block ${one.email}?`, text: "They are signed out and cannot sign in until you unblock them.", action: "Block" })) block.run(true); } },
        { label: "Delete user", icon: Trash2, danger: true, onSelect: async () => { if (await confirm({ title: `Delete ${one.email}?`, text: "Their account is gone for good. Rows they own stay.", action: "Delete user", type: one.email })) drop.run(); } },
      ]} />}
    >
      {found.error ? <ErrorNote error={found.error} retry={() => void found.refetch()} /> : !one ? <Loading /> : (
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
          <div className="flex min-w-0 flex-col gap-4"><Profile key={one.id} one={one} /><Sessions id={id} /><SignIns id={id} /></div>
          <Card title="About" className="max-lg:order-first">
            <Facts items={[
              ["State", one.blocked ? <State tone="danger">Blocked</State> : <State tone="ok">Active</State>],
              ["Id", <span className="flex items-center gap-1"><code className="truncate text-xs">{one.id}</code><CopyButton text={one.id} /></span>],
              ["Signs in with", waysIn(one)],
              ["Second step", one.mfa_enabled ? "On" : "Off"],
              ["Last sign-in", <Time at={one.last_sign_in_at} />],
              ["Joined", <Time at={one.created_at} />],
            ]} />
          </Card>
        </div>
      )}
    </Page>
  );
}
function Profile({ one }: { one: User }) {
  const known = useQuery(roles);
  const start = { email: one.email, name: one.name ?? "", roles: one.roles, email_verified: one.email_verified, app: JSON.stringify(one.app_metadata ?? {}, null, 2), own: JSON.stringify(one.user_metadata ?? {}, null, 2) };
  const [form, setForm] = useState(start);
  const [password, setPassword] = useState("");
  const read = (text: string) => { try { const value = JSON.parse(text) as unknown; return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : null; } catch { return null; } };
  const [app, own] = [read(form.app), read(form.own)];
  const save = useAction(() => changeUser(one.id, { email: form.email, name: form.name, roles: form.roles, email_verified: form.email_verified, ...(form.app !== start.app && app && { app_metadata: app }), ...(form.own !== start.own && own && { user_metadata: own }), ...(password && { password }) }), { refresh: [["user", one.id], ["users"]], done: "Saved", after: () => setPassword("") });
  const changed = !!password || JSON.stringify(form) !== JSON.stringify(start);
  return (
    <Card title="Profile" footer={<Button variant="primary" busy={save.busy} disabled={!changed || !app || !own} onClick={() => save.run()}>Save</Button>}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Email"><Input type="email" value={form.email} onChange={(event) => setForm({ ...form, email: event.target.value })} /></Field>
        <Field label="Name"><Input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} /></Field>
        <Field label="Roles"><Tags value={form.roles} onChange={(next) => setForm({ ...form, roles: next })} suggest={known.data?.map((role) => role.key)} placeholder="None" /></Field>
        <Field label="New password" optional><Password autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)} /></Field>
      </div>
      <Switch label="Email is confirmed" checked={form.email_verified} onChange={(email_verified) => setForm({ ...form, email_verified })} />
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Your app's data" hint="Only your app changes this." error={!app && "This is not a JSON object yet."}><Textarea mono value={form.app} onChange={(event) => setForm({ ...form, app: event.target.value })} /></Field>
        <Field label="Their data" hint="They can change this themselves." error={!own && "This is not a JSON object yet."}><Textarea mono value={form.own} onChange={(event) => setForm({ ...form, own: event.target.value })} /></Field>
      </div>
    </Card>
  );
}
/** A browser in a few words. */
export function browser(agent: string | null | undefined): string {
  if (!agent) return "–";
  const name = /Edg/.test(agent) ? "Edge" : /Chrome/.test(agent) ? "Chrome" : /Firefox/.test(agent) ? "Firefox" : /Safari/.test(agent) ? "Safari" : (agent.split("/")[0] ?? agent);
  const on = /iPhone|iPad/.test(agent) ? "iOS" : /Android/.test(agent) ? "Android" : /Mac/.test(agent) ? "macOS" : /Windows/.test(agent) ? "Windows" : /Linux/.test(agent) ? "Linux" : "";
  return on ? `${name} on ${on}` : name;
}
function Sessions({ id }: { id: string }) {
  const { data, error } = useQuery(userSessions(id));
  return (
    <Card flush title="Signed in on">
      {error ? <div className="p-4"><ErrorNote error={error} /></div> : !data ? <Loading rows={2} /> : data.length === 0 ? <Empty title="Not signed in anywhere" /> : (
        <Table rows={data} id={(session) => session.id} columns={[
          { head: "Device", cell: (session) => browser(session.user_agent) },
          { head: "With", cell: (session) => <span className="text-muted">{methodName(session.method)}</span> },
          { head: "Address", cell: (session) => <span className="text-muted">{session.ip ?? "–"}</span> },
          { head: "Since", cell: (session) => <Time at={session.created_at} /> },
          { head: "Last used", cell: (session) => <Time at={session.last_refreshed_at} /> },
        ]} />
      )}
    </Card>
  );
}
function SignIns({ id }: { id: string }) {
  const url = useUrl();
  const query = useList(history({ user: id, page: url.page, per_page: 10 }));
  return (
    <section className="flex flex-col gap-2"><h2 className="px-1 text-body">History</h2>
      <List query={query} id={(entry) => entry.id ?? entry.at} empty={<Empty title="Nothing yet" />} columns={[
        { head: "When", cell: (entry) => <Time at={entry.at} /> },
        { head: "What", cell: (entry) => sayKind(entry.kind) },
        { head: "With", cell: (entry) => <span className="text-muted">{methodName(entry.method)}</span> },
        { head: "Result", cell: (entry) => (entry.success ? <State tone="ok">Succeeded</State> : <State tone="danger">{entry.reason || "Refused"}</State>) },
        { head: "Address", cell: (entry) => <span className="text-muted">{entry.ip ?? "–"}</span> },
      ]} />
    </section>
  );
}
