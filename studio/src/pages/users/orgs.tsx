import { useQuery } from "@tanstack/react-query";
import { Building2, Trash2 } from "lucide-react";
import { useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { changeOrg, deleteOrg, org, orgs, type Org } from "@/api/auth";
import { count } from "@/lib/format";
import { useAction, useList } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { confirm, Empty, ErrorNote, Field, Filter, IconButton, Input, List, Loading, Page, SearchBox, Sheet, State, Switch, Table, Time, Toolbar } from "@/ui";
import { UserTabs } from "./tabs";

const size = (one: Org) => (typeof one.members === "number" ? one.members : one.members?.length);
export default function Orgs() {
  const url = useUrl();
  const [q, suspended, open] = [url.get("q"), url.get("suspended"), url.get("org")];
  const query = useList(orgs({ q, suspended, page: url.page }));
  return (
    <Page title="Users" tabs={<UserTabs />}>
      <Toolbar>
        <SearchBox value={q} onChange={(next) => url.set({ q: next })} placeholder="Search organisations" />
        <Filter any="Any state" value={suspended} onChange={(next) => url.set({ suspended: next })} options={[{ value: "false", label: "Active" }, { value: "true", label: "Suspended" }]} />
      </Toolbar>
      <List query={query} filters={["q", "suspended"]} id={(one) => one.id} onOpen={(one) => url.set({ org: one.id, page: url.page })} empty={<Empty icon={Building2} title="No organisations yet" text="People make them in your app." />} columns={[
        { head: "Name", cell: (one) => <span className="font-medium">{one.name}</span> },
        { head: "Short name", cell: (one) => <code className="text-xs text-muted">{one.slug}</code> },
        { head: "Members", right: true, cell: (one) => count(size(one)) },
        { head: "State", cell: (one) => (one.suspended ? <State tone="danger">Suspended</State> : <State tone="ok">Active</State>) },
        { head: "Made", cell: (one) => <Time at={one.created_at} /> },
      ]} />
      {open && <OrgSheet key={open} id={open} onClose={() => url.set({ org: null, page: url.page })} />}
    </Page>
  );
}
function OrgSheet({ id, onClose }: { id: string; onClose: () => void }) {
  const found = useQuery(org(id));
  return found.data ? <OrgForm one={found.data} onClose={onClose} /> : <Sheet title="Organisation" onClose={onClose}>{found.error ? <ErrorNote error={found.error} /> : <Loading />}</Sheet>;
}
function OrgForm({ one, onClose }: { one: Org; onClose: () => void }) {
  const go = useNavigate();
  const [form, setForm] = useState({ name: one.name, max: one.max_members ? String(one.max_members) : "", require_mfa: !!one.require_mfa, suspended: !!one.suspended });
  const refresh = [["orgs"], ["org", one.id]];
  const save = useAction(() => changeOrg(one.id, { name: form.name, max_members: form.max ? Number(form.max) : null, require_mfa: form.require_mfa, suspended: form.suspended }), { form: true, refresh, done: "Saved", after: onClose });
  const drop = useAction(() => deleteOrg(one.id), { refresh, done: "Deleted", after: onClose });
  const members = Array.isArray(one.members) ? one.members : [];
  return (
    <Sheet wide title={one.name} onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!form.name} actions={<IconButton icon={Trash2} label="Delete organisation" busy={drop.busy} onClick={async () => { if (await confirm({ title: `Delete ${one.name}?`, text: "Its members keep their accounts.", action: "Delete", type: one.slug })) drop.run(); }} />}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name"><Input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} /></Field>
        <Field label="Most members" optional><Input inputMode="numeric" placeholder="No limit" value={form.max} onChange={(event) => setForm({ ...form, max: event.target.value.replace(/\D/g, "") })} /></Field>
      </div>
      <Switch label="Members need a second step to sign in" checked={form.require_mfa} onChange={(require_mfa) => setForm({ ...form, require_mfa })} />
      <Switch label="Suspended" hint="Nobody can use it until this is off." checked={form.suspended} onChange={(suspended) => setForm({ ...form, suspended })} />
      <section className="overflow-hidden rounded-card border border-line">
        {members.length === 0 ? <Empty title="No members" /> : <Table rows={members} id={(member) => member.user_id} onOpen={(member) => void go({ to: "/users/$id", params: { id: member.user_id } })} columns={[
          { head: "Member", cell: (member) => <span className="font-medium">{member.email}</span> }, { head: "Role", cell: (member) => member.role }, { head: "Joined", cell: (member) => <Time at={member.joined_at} /> },
        ]} />}
      </section>
    </Sheet>
  );
}
