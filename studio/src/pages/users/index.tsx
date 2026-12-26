import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { Plus, UserRound } from "lucide-react";
import { useState } from "react";
import { createUser, roles, users } from "@/api/auth";
import { PROVIDERS, providerName } from "@/lib/providers";
import { useAction, useList } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Button, Empty, Field, Filter, Input, List, Page, Password, SearchBox, Sheet, State, Switch, Tags, Time, Toolbar } from "@/ui";
import { UserTabs } from "./tabs";

export default function Users() {
  const url = useUrl();
  const go = useNavigate();
  const [adding, setAdding] = useState(false);
  const [q, role, provider, blocked] = [url.get("q"), url.get("role"), url.get("provider"), url.get("blocked")];
  const known = useQuery(roles);
  const query = useList(users({ q, role, provider, blocked, page: url.page }));
  return (
    <Page title="Users" tabs={<UserTabs />} actions={<Button variant="primary" icon={Plus} onClick={() => setAdding(true)}>Add user</Button>}>
      <Toolbar>
        <SearchBox value={q} onChange={(next) => url.set({ q: next })} placeholder="Search by email or name" />
        <Filter any="Any role" value={role} onChange={(next) => url.set({ role: next })} options={(known.data ?? []).map((one) => ({ value: one.key, label: one.name || one.key }))} />
        <Filter any="Any sign-in" value={provider} onChange={(next) => url.set({ provider: next })} options={[{ value: "email", label: "Email" }, ...Object.entries(PROVIDERS).map(([value, label]) => ({ value, label }))]} />
        <Filter any="Blocked or not" value={blocked} onChange={(next) => url.set({ blocked: next })} options={[{ value: "false", label: "Not blocked" }, { value: "true", label: "Blocked" }]} />
      </Toolbar>
      <List
        query={query} filters={["q", "role", "provider", "blocked"]} id={(user) => user.id} onOpen={(user) => void go({ to: "/users/$id", params: { id: user.id } })}
        empty={<Empty icon={UserRound} title="No users yet" text="People who sign up in your app are listed here."><Button onClick={() => setAdding(true)}>Add user</Button></Empty>}
        columns={[
          { head: "User", cell: (user) => <span className="flex flex-col leading-tight"><span className="truncate font-medium">{user.email}</span>{user.name && <span className="truncate text-xs text-faint">{user.name}</span>}</span> },
          { head: "Roles", cell: (user) => <span className="text-muted">{user.roles.join(", ") || "–"}</span> },
          { head: "Signs in with", cell: (user) => <span className="text-muted">{(user.providers ?? []).map(providerName).join(", ") || "–"}</span> },
          { head: "State", cell: (user) => (user.blocked ? <State tone="danger">Blocked</State> : user.email_verified ? <State tone="ok">Active</State> : <State tone="warn">Email not confirmed</State>) },
          { head: "Last sign-in", cell: (user) => <Time at={user.last_sign_in_at} /> },
          { head: "Joined", cell: (user) => <Time at={user.created_at} /> },
        ]}
      />
      {adding && <AddUser onClose={() => setAdding(false)} />}
    </Page>
  );
}
function AddUser({ onClose }: { onClose: () => void }) {
  const go = useNavigate();
  const known = useQuery(roles);
  const [form, setForm] = useState({ email: "", password: "", name: "", roles: [] as string[], email_verified: true });
  const save = useAction(() => createUser({ ...form, name: form.name || undefined, password: form.password || undefined }), { form: true, refresh: [["users"], ["overview"]], done: "User added", after: (made) => (made?.id ? void go({ to: "/users/$id", params: { id: made.id } }) : onClose()) });
  return (
    <Sheet title="Add user" submit="Add user" onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!form.email.includes("@")}>
      <Field label="Email"><Input autoFocus type="email" value={form.email} onChange={(event) => setForm({ ...form, email: event.target.value })} /></Field>
      <Field label="Name" optional><Input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} /></Field>
      <Field label="Password" optional hint="Without one they sign in with an email link or code."><Password autoComplete="new-password" value={form.password} onChange={(event) => setForm({ ...form, password: event.target.value })} /></Field>
      <Field label="Roles" optional><Tags value={form.roles} onChange={(next) => setForm({ ...form, roles: next })} suggest={known.data?.map((role) => role.key)} /></Field>
      <Switch label="Email is confirmed" checked={form.email_verified} onChange={(email_verified) => setForm({ ...form, email_verified })} />
    </Sheet>
  );
}
