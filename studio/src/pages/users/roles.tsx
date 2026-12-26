import { useQuery } from "@tanstack/react-query";
import { Plus, Trash2, UserRoundCog } from "lucide-react";
import { useState } from "react";
import { changeRole, createRole, deleteRole, roles, type Role } from "@/api/auth";
import { count } from "@/lib/format";
import { useAction } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Button, confirm, Empty, Field, IconButton, Input, List, Page, paged, SearchBox, Sheet, Tags, Toolbar } from "@/ui";
import { UserTabs } from "./tabs";

export default function Roles() {
  const url = useUrl();
  const query = useQuery(roles);
  const [open, setOpen] = useState<Role | "new" | null>(null);
  const q = url.get("q").toLowerCase();
  const known = [...new Set(query.data?.flatMap((role) => role.permissions))].sort();
  return (
    <Page title="Users" tabs={<UserTabs />} actions={<Button variant="primary" icon={Plus} onClick={() => setOpen("new")}>New role</Button>}>
      <Toolbar><SearchBox value={url.get("q")} onChange={(next) => url.set({ q: next })} placeholder="Search roles and permissions" /></Toolbar>
      <List query={paged(query, url.page, (role) => `${role.key} ${role.name} ${role.permissions.join(" ")}`.toLowerCase().includes(q))} filters={["q"]} id={(role) => role.key} onOpen={setOpen} empty={<Empty icon={UserRoundCog} title="No roles yet"><Button onClick={() => setOpen("new")}>New role</Button></Empty>} columns={[
        { head: "Role", cell: (role) => <span className="font-medium">{role.name || role.key}</span> },
        { head: "Key", cell: (role) => <code className="text-xs text-muted">{role.key}</code> },
        { head: "Permissions", cell: (role) => <span className="text-muted">{role.permissions.join(", ") || "–"}</span> },
        { head: "Users", right: true, cell: (role) => count(role.users) },
      ]} />
      {open && <RoleSheet role={open === "new" ? undefined : open} known={known} onClose={() => setOpen(null)} />}
    </Page>
  );
}
function RoleSheet({ role, known, onClose }: { role?: Role; known: string[]; onClose: () => void }) {
  const [form, setForm] = useState({ key: role?.key ?? "", name: role?.name ?? "", permissions: role?.permissions ?? [] });
  const save = useAction(() => (role ? changeRole(role.key, { name: form.name, permissions: form.permissions }) : createRole(form)), { form: true, refresh: [["roles"]], done: "Saved", after: onClose });
  const drop = useAction(() => deleteRole(role!.key), { refresh: [["roles"], ["users"]], done: "Deleted", after: onClose });
  return (
    <Sheet title={role ? role.name || role.key : "New role"} onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!form.key} actions={role && <IconButton icon={Trash2} label="Delete role" busy={drop.busy} onClick={async () => { if (await confirm({ title: `Delete ${role.name || role.key}?`, text: role.users ? "Everyone who has it loses it." : undefined, action: "Delete role" })) drop.run(); }} />}>
      <Field label="Name"><Input autoFocus value={form.name} placeholder="Support agent" onChange={(event) => { const name = event.target.value; const key = (text: string) => text.toLowerCase().trim().replace(/[^a-z0-9]+/g, "_"); setForm({ ...form, name, key: role || (form.key && form.key !== key(form.name)) ? form.key : key(name) }); }} /></Field>
      <Field label="Key" hint={role ? undefined : "Policies and tokens use this. It cannot be changed later."}><Input className="font-mono text-xs" disabled={!!role} value={form.key} onChange={(event) => setForm({ ...form, key: event.target.value.replace(/\s/g, "_") })} /></Field>
      <Field label="Permissions" optional hint="A star covers everything under it: orders.*"><Tags value={form.permissions} onChange={(permissions) => setForm({ ...form, permissions })} suggest={known} placeholder="orders.read" /></Field>
    </Sheet>
  );
}
