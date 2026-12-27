import { useState } from "react";
import { Icon } from "@/shared/components/icons";
import { DataTable, DockedPanel } from "@/shared/components/DockedTable";
import { Badge, Button, Card, CopyText, Empty, EmptyState, Field, IconButton, JsonInput, Loading, Modal, Section, Select, Sheet, Switch, Table, useAction, when, SearchInput } from "@/shared/components/ui";
import { filterRows } from "@/shared/lib/tableData";
import { del, patch, post, put, useApi } from "@/app/core/api";
import { AUTH, useAuthConfig, useSection } from "@/features/users/auth/shared";

const slugify = (text) => text.toLowerCase().trim().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 63);
const keyify = (text) => text.toLowerCase().trim().replace(/[^a-z0-9]+/g, "_").replace(/^[^a-z]+|_+$/g, "").slice(0, 63);
const SLUG = /^[a-z0-9][a-z0-9-]{1,62}$/;
const ROLE_KEY = /^[a-z][a-z0-9_-]{0,62}$/;
const JOIN_LABELS = { off: "Nobody joins on their own", suggest: "Offer to join", join: "Join at sign-in" };
const SOURCE = { "built-in": "Built in", environment: "Every organization", organization: "This organization" };

function roleSource(role) {
  if (role.key === "owner") return <Badge>Built in · fixed</Badge>;
  if (role.source === "built-in") return <Badge tone={role.customized ? "info" : undefined}>{role.customized ? "Built in · changed" : "Built in"}</Badge>;
  return <Badge tone={role.source === "organization" ? "brand" : "info"}>{SOURCE[role.source]}</Badge>;
}

function Grants({ permissions }) {
  if (permissions.includes("*")) return <span className="text-muted">Everything</span>;
  if (!permissions.length) return <span className="text-faint">Nothing extra</span>;
  return (
    <div className="flex flex-wrap gap-1">
      {permissions.slice(0, 3).map((p) => <code key={p}>{p}</code>)}
      {permissions.length > 3 && <span className="text-muted">+{permissions.length - 3} more</span>}
    </div>
  );
}

/** Tick the permissions a role grants: the organization's own management first, then the application's. */
function PermissionChecklist({ catalog, value, onChange }) {
  const known = new Set(catalog.map((p) => p.key));
  const extra = value.filter((p) => !known.has(p));
  const toggle = (key) => onChange(value.includes(key) ? value.filter((p) => p !== key) : [...value, key]);
  const group = (title, rows) => rows.length > 0 && (
    <div className="flex flex-col gap-1">
      <div className="text-xs font-semibold uppercase tracking-[0.04em] text-muted">{title}</div>
      {rows.map((p) => (
        <label key={p.key} className="flex cursor-pointer items-start gap-2 rounded-md px-1.5 py-1 hover:bg-sunken [&_input]:mt-0.5 [&_input]:size-3.5 [&_input]:accent-brand">
          <input type="checkbox" checked={value.includes(p.key)} onChange={() => toggle(p.key)} />
          <span className="min-w-0"><code>{p.key}</code>{p.description && <span className="block text-xs text-muted">{p.description}</span>}</span>
        </label>
      ))}
    </div>
  );
  return (
    <div className="flex flex-col gap-3">
      {group("Managing the organization", catalog.filter((p) => p.system))}
      {group("Your application", catalog.filter((p) => !p.system))}
      {!catalog.some((p) => !p.system) && <p className="m-0 text-xs text-muted">Your application has no permissions yet. Add them under Organization roles.</p>}
      {extra.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs text-muted">Also grants</span>
          {extra.map((p) => <Badge key={p}>{p} <button type="button" className="ml-1 text-muted hover:text-fg" aria-label={`Remove ${p}`} onClick={() => toggle(p)}>×</button></Badge>)}
        </div>
      )}
    </div>
  );
}

/** Create or change a role: a name, what it is for, and what it grants. */
function RoleEditor({ title, role, catalog, isNew, onSave, onDelete, deleteLabel = "Delete role", onClose }) {
  const [draft, setDraft] = useState({ key: role?.key || "", name: role?.name || "", description: role?.description || "", permissions: role?.permissions || [] });
  const [keyTouched, setKeyTouched] = useState(false);
  const [run, busy] = useAction();
  const key = isNew && !keyTouched ? keyify(draft.name) : draft.key;
  const valid = draft.name.trim() && ROLE_KEY.test(key);
  return (
    <Modal title={title} onClose={onClose} footer={
      <>
        {onDelete && <Button variant="danger" disabled={busy} onClick={async () => { if (await run(onDelete, deleteLabel === "Delete role" ? "Role deleted" : "Back to the default")) onClose(); }}>{deleteLabel}</Button>}
        <Button variant="primary" disabled={busy || !valid} onClick={async () => { if (await run(() => onSave(key, { name: draft.name.trim(), description: draft.description, permissions: draft.permissions }), "Role saved")) onClose(); }}>{isNew ? "Create role" : "Save role"}</Button>
      </>
    }>
      <Field label="Name"><input autoFocus={isNew} value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="Billing" /></Field>
      <Field label="Key" hint="What tokens and your code see as the role. It cannot change later.">
        <input value={key} disabled={!isNew} onChange={(e) => { setKeyTouched(true); setDraft({ ...draft, key: keyify(e.target.value) }); }} placeholder="billing" />
      </Field>
      <Field label="What it is for" optional><input value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} placeholder="Sees and pays invoices." /></Field>
      <Field label="What it grants">
        <PermissionChecklist catalog={catalog} value={draft.permissions} onChange={(permissions) => setDraft({ ...draft, permissions })} />
      </Field>
    </Modal>
  );
}

// ── the environment's organization roles ──────────────────────────────

/** Roles every organization has, the permissions they can grant, and what organizations may do for themselves. */
export function OrgRoles({ env, base, part = "all" }) {
  const roles = useApi(`${base}/org-roles`, AUTH);
  const catalog = useApi(`${base}/org-permissions`, AUTH);
  const [editing, setEditing] = useState(null);
  const [adding, setAdding] = useState(false);
  const [configuring, setConfiguring] = useState(false);
  const [run, busy] = useAction();
  const reload = () => { roles.reload(); catalog.reload(); };
  const permissions = catalog.data?.data || [];
  const appPermissions = permissions.filter((p) => !p.system);
  return (
    <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5">
      <Card icon="keys" flush title="Your application's permissions" actions={<><Button size="sm" onClick={() => setConfiguring(true)}>Organization rules</Button><Button size="sm" onClick={() => setAdding(true)}><Icon name="plus" size={14} /> Add permission</Button></>}>
        <p className="m-0 px-4 pt-3 text-ui text-muted">Roles grant these inside an organization. Tokens carry what a member holds as <code>org_permissions</code>, and policies check them with <code>org_permission:invoices.write</code>.</p>
        <Loading state={catalog}>
          {() => (
            <Table
              rows={appPermissions}
              search="permissions"
              empty="None yet. Add one, or define a role that grants a new permission."
              columns={[
                { label: "Permission", render: (p) => <code>{p.key}</code> },
                { label: "What it allows", render: (p) => p.description || <span className="text-faint">No description</span> },
                { label: "", render: (p) => <IconButton icon="trash" label={`Remove ${p.key}`} disabled={busy} onClick={async () => { if (confirm(`Remove ${p.key} from every role?`) && await run(() => del(`${base}/org-permissions/${encodeURIComponent(p.key)}`, AUTH), "Permission removed")) reload(); }} /> },
              ]}
            />
          )}
        </Loading>
      </Card>
      {editing && (
        <RoleEditor
          title={editing.isNew ? "New role for every organization" : `${editing.role.name} role`}
          role={editing.role}
          isNew={editing.isNew}
          catalog={permissions}
          onClose={() => setEditing(null)}
          onSave={async (key, body) => { await put(`${base}/org-roles/${key}`, body, AUTH); reload(); }}
          onDelete={editing.role && (editing.role.source === "environment" || editing.role.customized) ? async () => { await del(`${base}/org-roles/${editing.role.key}`, AUTH); reload(); } : undefined}
          deleteLabel={editing.role?.source === "built-in" ? "Back to the default" : "Delete role"}
        />
      )}
      {adding && <AddPermission base={base} onClose={() => setAdding(false)} onAdded={reload} />}
      {configuring && <OrgRules env={env} onClose={() => setConfiguring(false)} />}
    </div>
  );
}

function AddPermission({ base, onClose, onAdded }) {
  const [data, setData] = useState({ key: "", description: "" });
  const [run, busy] = useAction();
  const valid = /^[a-z][a-z0-9_-]*(\.[a-z0-9_-]+)*$/.test(data.key) && !data.key.startsWith("org:");
  return (
    <Modal title="Add a permission" onClose={onClose} footer={<Button variant="primary" disabled={busy || !valid} onClick={async () => { if (await run(() => put(`${base}/org-permissions/${encodeURIComponent(data.key)}`, { description: data.description }, AUTH), "Permission added")) { onAdded(); onClose(); } }}>Add permission</Button>}>
      <Field label="Permission" hint="Lowercase words joined by dots."><input autoFocus value={data.key} onChange={(e) => setData({ ...data, key: e.target.value.toLowerCase().replace(/\s+/g, ".") })} placeholder="invoices.write" /></Field>
      <Field label="What it allows" optional><input value={data.description} onChange={(e) => setData({ ...data, description: e.target.value })} placeholder="Create and pay invoices" /></Field>
    </Modal>
  );
}

function OrgRules({ env, onClose }) {
  const config = useAuthConfig(env);
  const [rules, setRules] = useSection(config, "organizations");
  return (
    <Modal size="large" title="What organizations may do" onClose={config.busy ? () => {} : onClose} changes={config.count} busy={config.busy} onSave={config.save} onDiscard={config.discard}>
      <Loading state={config.state}>
        {() => (
          <Section icon="org" title="Organizations" description="What people may do with organizations, and how many.">
            <Switch checked={rules.create} onChange={(v) => setRules({ create: v })} label="People can create organizations" hint="Off, only Studio and your server create them." />
            <Field label="Organizations one person can create" hint="0 for no limit."><input type="number" min={0} max={1000} value={rules.max_per_user} onChange={(e) => setRules({ max_per_user: Math.min(1000, Math.max(0, Number(e.target.value) || 0)) })} style={{ maxWidth: 140 }} /></Field>
            <Switch checked={rules.custom_roles} onChange={(v) => setRules({ custom_roles: v })} label="Organizations can make their own roles" hint="From your permissions. Nobody can make a role that grants more than they hold." />
            {rules.custom_roles && <Field label="Roles of its own per organization"><input type="number" min={0} max={200} value={rules.max_custom_roles} onChange={(e) => setRules({ max_custom_roles: Math.min(200, Math.max(0, Number(e.target.value) || 0)) })} style={{ maxWidth: 140 }} /></Field>}
            <Switch checked={rules.domains} onChange={(v) => setRules({ domains: v })} label="Organizations can claim email domains" hint="After proving the domain with a DNS record, people with an address there can join." />
          </Section>
        )}
      </Loading>
    </Modal>
  );
}

// ── organizations ──────────────────────────────────────────────────────

export default function Orgs({ base, env }) {
  const orgs = useApi(`${base}/orgs`, AUTH);
  const [selected, setSelected] = useState(null);
  const [creating, setCreating] = useState(false);
  const [settings, setSettings] = useState(false);
  const [widths, setWidths] = useState({});
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const filters = [{ of: (o) => [o.suspended ? "suspended" : "active", o.require_mfa ? "mfa" : null] }];
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-2 px-gutter pt-4 pb-4">
        <SearchInput className="w-[min(280px,100%)]" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search organizations" aria-label="Search organizations" />
        <div className="w-[150px]"><Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}><option value="">Any status</option><option value="active">Active</option><option value="suspended">Suspended</option><option value="mfa">Second factor</option></Select></div>
        <span className="flex-1 min-w-0" />
        <span className="mr-1 text-ui-sm text-muted tabular-nums">{orgs.data ? `${(orgs.data.total ?? orgs.data.data.length).toLocaleString()} ${(orgs.data.total ?? orgs.data.data.length) === 1 ? "organization" : "organizations"}` : ""}</span>
        <Button onClick={() => setSettings(true)}><Icon name="keys" size={14} />Settings</Button>
        <Button variant="primary" onClick={() => setCreating(true)}><Icon name="plus" size={14} />New organization</Button>
      </div>
      <div className="relative flex min-h-0 flex-1 flex-col">
        <Loading state={orgs} empty={<div className="px-gutter"><EmptyState title="No organizations yet" action={<Button onClick={() => setCreating(true)}><Icon name="plus" size={14} />New organization</Button>}>Teams of your users, each with its own members and roles.</EmptyState></div>}>
          {(data) => (
            <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden border-y border-line">
              <DataTable
                rows={filterRows(data.data, { query, text: (o) => `${o.name} ${o.slug}`, filters, picked: { 0: status } })}
                columns={ORG_COLUMNS}
                widths={widths}
                onWidth={(key, w) => setWidths((cur) => ({ ...cur, [key]: w }))}
                selectedId={selected}
                onRowClick={(o) => setSelected(o.slug)}
              />
            </div>
          )}
        </Loading>
        {selected && (
          <div className="absolute inset-y-0 right-0 z-10 flex w-[480px] max-w-[46%]">
            <OrgDetail base={base} slug={selected} onClose={() => { setSelected(null); orgs.reload(); }} />
          </div>
        )}
      </div>
      {settings && (
        <Modal size="large" title="Organization settings" onClose={() => setSettings(false)}>
          <OrgRoles env={env} base={base} part="settings" />
        </Modal>
      )}
      {creating && <NewOrg base={base} onClose={() => setCreating(false)} onCreated={(slug) => { setCreating(false); orgs.reload(); setSelected(slug); }} />}
    </div>
  );
}

const ORG_COLUMNS = [
  { key: "name", label: "Name", width: 220, render: (o) => <span className="truncate font-medium">{o.name}</span> },
  { key: "slug", label: "Slug", width: 200, render: (o) => <code className="truncate">{o.slug}</code> },
  { key: "members", label: "Members", width: 140, render: (o) => <span className="tabular-nums">{o.max_members ? `${o.members} of ${o.max_members}` : o.members}</span> },
  { key: "flags", label: "Status", width: 200, render: (o) => <div className="flex flex-wrap gap-1.5">{o.suspended && <Badge tone="danger">Suspended</Badge>}{o.require_mfa && <Badge tone="info">Second factor</Badge>}{!o.suspended && !o.require_mfa && <span className="text-faint">Active</span>}</div> },
  { key: "created", label: "Created", width: 170, render: (o) => when(o.created_at) },
];

function NewOrg({ base, onClose, onCreated }) {
  const [data, setData] = useState({ name: "", slug: "", owner_email: "", max_members: "" });
  const [touched, setTouched] = useState(false);
  const [run, busy] = useAction();
  const slug = touched ? data.slug : slugify(data.name);
  const valid = data.name.trim() && SLUG.test(slug);
  return (
    <Modal title="New organization" onClose={onClose} footer={<Button variant="primary" disabled={busy || !valid} onClick={async () => {
      const made = await run(() => post(`${base}/orgs`, { name: data.name.trim(), slug, owner_email: data.owner_email.trim() || null, max_members: Number(data.max_members) || null }, AUTH), "Organization created");
      if (made) onCreated(slug);
    }}>Create organization</Button>}>
      <Field label="Name"><input autoFocus value={data.name} onChange={(e) => setData({ ...data, name: e.target.value })} placeholder="Acme Inc" /></Field>
      <Field label="Slug" hint="Lowercase letters, digits and hyphens. It appears in URLs and in the organization claim of a session.">
        <input value={slug} onChange={(e) => { setTouched(true); setData({ ...data, slug: slugify(e.target.value) }); }} placeholder="acme-inc" />
      </Field>
      <Field label="Owner's email" optional hint="An existing user to make the owner. Without one the organization starts with no members.">
        <input type="email" value={data.owner_email} onChange={(e) => setData({ ...data, owner_email: e.target.value })} placeholder="ada@example.com" />
      </Field>
      <Field label="Seats" optional hint="The most members it may have, pending invitations included. Empty for no limit.">
        <input type="number" min={1} value={data.max_members} onChange={(e) => setData({ ...data, max_members: e.target.value })} style={{ maxWidth: 140 }} />
      </Field>
    </Modal>
  );
}

const ORG_TABS = [
  { value: "members", label: "Members" },
  { value: "roles", label: "Roles" },
  { value: "teams", label: "Teams" },
  { value: "domains", label: "Domains" },
  { value: "settings", label: "Settings" },
  { value: "activity", label: "Activity" },
];

function OrgDetail({ base, slug, onClose }) {
  const org = useApi(`${base}/orgs/${slug}`, AUTH);
  const [tab, setTab] = useState("members");
  const [run, busy] = useAction();
  const o = org.data;
  const act = async (fn, label) => { if (await run(fn, label)) { org.reload(); return true; } return false; };
  const props = { base: `${base}/orgs/${slug}`, o, act, busy, reload: org.reload };
  return (
    <DockedPanel
      title={o?.name || slug}
      subtitle={o?.suspended ? "Suspended" : undefined}
      tabs={ORG_TABS}
      tab={tab}
      onTab={setTab}
      onClose={onClose}
    >
      <Loading state={org}>
        {() => (
          <>
            {tab === "members" && <OrgMembers {...props} envBase={base} />}
            {tab === "roles" && <OrgOwnRoles {...props} envBase={base} />}
            {tab === "teams" && <OrgTeams {...props} />}
            {tab === "domains" && <OrgDomains {...props} />}
            {tab === "settings" && <OrgSettings {...props} onDeleted={onClose} />}
            {tab === "activity" && <OrgActivity base={props.base} />}
          </>
        )}
      </Loading>
    </DockedPanel>
  );
}

function RoleSelect({ roles, value, onChange, disabled, exclude = [], className }) {
  return (
    <Select value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)} className={className || "w-[150px] shrink-0"}>
      {roles.filter((r) => !exclude.includes(r.key)).map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}
    </Select>
  );
}

function OrgMembers({ base, envBase, o, act, busy }) {
  const [add, setAdd] = useState({ email: "", role: "member" });
  const [inviting, setInviting] = useState(false);
  const teamsOf = (userId) => o.teams.filter((t) => t.members.includes(userId)).map((t) => t.name);
  const seats = o.max_members ? `${o.seats_used} of ${o.max_members} seats used, pending invitations included.` : "No seat limit.";
  return (
    <>
      <Section title="Members" description={<>Who belongs to this organization. {seats}</>} icon="users" actions={<Button size="sm" onClick={() => setInviting(true)}>Invite by email</Button>}>
        <div className="flex min-w-0 items-center gap-2 max-tablet:flex-wrap">
          <input type="email" value={add.email} onChange={(e) => setAdd({ ...add, email: e.target.value })} placeholder="Existing user's email" aria-label="Email to add" />
          <RoleSelect roles={o.roles} value={add.role} onChange={(role) => setAdd({ ...add, role })} />
          <Button variant="primary" disabled={busy || !add.email.trim()} onClick={() => act(async () => { await post(`${base}/members`, { email: add.email.trim(), role: add.role }, AUTH); setAdd({ email: "", role: "member" }); }, "Member added")}>Add member</Button>
        </div>
        <Table
          rows={o.members}
          empty="No members yet."
          columns={[
            { label: "Person", render: (m) => <span><b>{m.email}</b>{m.name && <span className="block text-xs text-muted">{m.name}</span>}</span> },
            { label: "Role", render: (m) => <RoleSelect roles={o.roles} value={m.role} disabled={busy} onChange={(role) => act(() => patch(`${base}/members/${m.user_id}`, { role }, AUTH), "Role changed")} /> },
            { label: "Teams", render: (m) => teamsOf(m.user_id).join(", ") || <span className="text-faint">None</span> },
            { label: "Joined", render: (m) => when(m.joined_at) },
            { label: "", render: (m) => <IconButton icon="trash" label={`Remove ${m.email}`} disabled={busy} onClick={async () => { if (confirm(`Remove ${m.email} from ${o.name}?`)) await act(() => del(`${base}/members/${m.user_id}`, AUTH), "Removed"); }} /> },
          ]}
        />
      </Section>
      {inviting && <InviteToOrg base={base} envBase={envBase} roles={o.roles} onClose={() => setInviting(false)} />}
    </>
  );
}

function InviteToOrg({ base, roles, onClose }) {
  const [data, setData] = useState({ email: "", role: "member" });
  const [run, busy] = useAction();
  return (
    <Modal title="Invite by email" onClose={onClose} footer={<Button variant="primary" disabled={busy || !data.email.includes("@")} onClick={async () => { if (await run(() => post(`${base}/invitations`, data, AUTH), "Invitation sent")) onClose(); }}>Send invitation</Button>}>
      <Field label="Email"><input autoFocus type="email" value={data.email} onChange={(e) => setData({ ...data, email: e.target.value })} placeholder="grace@example.com" /></Field>
      <Field label="Role they join with"><RoleSelect roles={roles} value={data.role} onChange={(role) => setData({ ...data, role })} className="w-full" /></Field>
    </Modal>
  );
}

function OrgOwnRoles({ base, envBase, o, reload }) {
  const catalog = useApi(`${envBase}/org-permissions`, AUTH);
  const [editing, setEditing] = useState(null);
  return (
    <>
      <Section flush title="Roles" description={`Shared roles apply to every organization. ${o.name} can also have its own.`} icon="policies" actions={<Button size="sm" onClick={() => setEditing({ isNew: true })}><Icon name="plus" size={14} /> New role</Button>}>
        <Table
              rows={o.roles || []}
              onRowClick={(r) => r.source === "organization" && setEditing({ role: r })}
              columns={[
                { label: "Role", render: (r) => <span className="flex min-w-0 flex-col"><b className="truncate">{r.name}</b><code className="truncate text-ui-sm text-muted">{r.key}</code></span> },
                { label: "Permissions", render: (r) => <span className="tabular-nums">{(r.permissions || []).length}</span> },
                { label: "Members", key: "members" },
                { label: "", render: roleSource },
              ]}
        />
      </Section>
      {editing && (
        <RoleEditor
          title={editing.isNew ? `New role for ${o.name}` : `${editing.role.name} role`}
          role={editing.role}
          isNew={editing.isNew}
          catalog={catalog.data?.data || []}
          onClose={() => setEditing(null)}
          onSave={async (key, body) => { await put(`${base}/roles/${key}`, body, AUTH); reload(); }}
          onDelete={editing.role ? async () => { await del(`${base}/roles/${editing.role.key}`, AUTH); reload(); } : undefined}
        />
      )}
    </>
  );
}

function OrgTeams({ base, o, reload }) {
  const [editing, setEditing] = useState(null);
  return (
    <>
      <Section title="Teams" description={<>Groups inside the organization. A team can carry a role: its members gain that role's permissions on top of their own, and tokens list their teams as <code>org_teams</code>.</>} icon="team" actions={<Button size="sm" onClick={() => setEditing({ isNew: true })}><Icon name="plus" size={14} /> New team</Button>}>
        <Table
          rows={o.teams}
          empty="No teams yet."
          onRowClick={(t) => setEditing({ team: t })}
          columns={[
            { label: "Team", render: (t) => <span><b>{t.name}</b> <code className="ml-1">{t.slug}</code></span> },
            { label: "Adds the role", render: (t) => (t.role ? o.roles.find((r) => r.key === t.role)?.name || t.role : <span className="text-faint">None</span>) },
            { label: "Members", render: (t) => t.members.length },
          ]}
        />
      </Section>
      {editing && <TeamEditor base={base} o={o} team={editing.team} onClose={() => setEditing(null)} onSaved={reload} />}
    </>
  );
}

function TeamEditor({ base, o, team, onClose, onSaved }) {
  const [draft, setDraft] = useState({ name: team?.name || "", slug: team?.slug || "", description: team?.description || "", role: team?.role || "", members: team?.members || [] });
  const [touched, setTouched] = useState(false);
  const [run, busy] = useAction();
  const slug = team ? team.slug : touched ? draft.slug : slugify(draft.name);
  const valid = draft.name.trim() && SLUG.test(slug);
  const toggle = (id) => setDraft({ ...draft, members: draft.members.includes(id) ? draft.members.filter((m) => m !== id) : [...draft.members, id] });
  const save = async () => {
    await put(`${base}/teams/${slug}`, { name: draft.name.trim(), description: draft.description, role: draft.role || null }, AUTH);
    const before = new Set(team?.members || []);
    const after = new Set(draft.members);
    for (const id of after) if (!before.has(id)) await put(`${base}/teams/${slug}/members/${id}`, {}, AUTH);
    for (const id of before) if (!after.has(id)) await del(`${base}/teams/${slug}/members/${id}`, AUTH);
    onSaved();
  };
  return (
    <Modal size="large" title={team ? team.name : "New team"} onClose={onClose} footer={
      <>
        {team && <Button variant="danger" disabled={busy} onClick={async () => { if (confirm(`Delete the ${team.name} team?`) && await run(async () => { await del(`${base}/teams/${team.slug}`, AUTH); onSaved(); }, "Team deleted")) onClose(); }}>Delete team</Button>}
        <Button variant="primary" disabled={busy || !valid} onClick={async () => { if (await run(save, "Team saved")) onClose(); }}>{team ? "Save team" : "Create team"}</Button>
      </>
    }>
      <Section icon="team" title="Team" description="A group of members, and the role they all gain.">
      <Field label="Name"><input autoFocus={!team} value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="Finance" /></Field>
      {!team && <Field label="Slug"><input value={slug} onChange={(e) => { setTouched(true); setDraft({ ...draft, slug: slugify(e.target.value) }); }} placeholder="finance" /></Field>}
      <Field label="Adds the role" optional hint="Members gain this role's permissions as well as their own.">
        <Select value={draft.role} onChange={(e) => setDraft({ ...draft, role: e.target.value })}>
          <option value="">No extra role</option>
          {o.roles.filter((r) => r.key !== "owner").map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}
        </Select>
      </Field>
      </Section>
      <Section icon="users" title="Members" description="Who is in the team." flush>
        <div className="flex max-h-80 flex-col overflow-auto py-1">
          {o.members.length === 0 && <span className="text-faint">The organization has no members yet.</span>}
          {o.members.map((m) => (
            <label key={m.user_id} className="flex cursor-pointer items-center gap-2.5 px-4 py-2 text-ui hover:bg-hover">
              <input type="checkbox" checked={draft.members.includes(m.user_id)} onChange={() => toggle(m.user_id)} /> {m.email}
            </label>
          ))}
        </div>
      </Section>
    </Modal>
  );
}

function JoinSelect({ value, onChange, disabled }) {
  return (
    <Select value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)} className="w-full">
      {Object.entries(JOIN_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
    </Select>
  );
}

function OrgDomains({ base, o, act, busy }) {
  const [add, setAdd] = useState({ domain: "", join: "suggest", role: "member", verified: false });
  const roles = o.roles.filter((r) => r.key !== "owner");
  return (
    <>
      <Section title="Claim a domain" description={<>People with a confirmed address at a verified domain can join {o.name}. The organization proves a domain is theirs with a DNS record; you can also mark it verified yourself.</>} icon="link">
        <div className="flex flex-col gap-3">
          <Field label="Domain"><input value={add.domain} onChange={(e) => setAdd({ ...add, domain: e.target.value.trim().toLowerCase() })} placeholder="acme.com" /></Field>
          <div className="grid grid-cols-2 gap-3 max-phone:grid-cols-1">
            <Field label="Who joins"><JoinSelect value={add.join} onChange={(join) => setAdd({ ...add, join })} /></Field>
            <Field label="They join as"><RoleSelect roles={roles} value={add.role} onChange={(role) => setAdd({ ...add, role })} className="w-full" /></Field>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="flex cursor-pointer items-center gap-2 text-ui text-muted [&_input]:size-3.5 [&_input]:accent-brand"><input type="checkbox" checked={add.verified} onChange={(e) => setAdd({ ...add, verified: e.target.checked })} /> I know it is theirs: mark it verified</label>
            <Button variant="primary" disabled={busy || !add.domain.includes(".")} onClick={() => act(async () => { await post(`${base}/domains`, add, AUTH); setAdd({ ...add, domain: "", verified: false }); }, "Domain claimed")}>Claim domain</Button>
          </div>
        </div>
      </Section>
      <Section title="Domains" description={o.domains.length ? `${o.domains.length} claimed` : undefined} icon="link">
        {o.domains.length === 0 ? (
          <Empty art="orgs">No domains claimed yet.</Empty>
        ) : (
          <div className="flex flex-col gap-3">
            {o.domains.map((d) => <DomainCard key={d.id} d={d} base={base} roles={roles} act={act} busy={busy} />)}
          </div>
        )}
      </Section>
    </>
  );
}

/** One claimed domain: its name and state, the DNS record still to add, who joins through it, and what can be done. */
function DomainCard({ d, base, roles, act, busy }) {
  const path = `${base}/domains/${encodeURIComponent(d.domain)}`;
  return (
    <div className="flex min-w-0 flex-col gap-3.5 rounded-card border border-line bg-surface p-4">
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="grid size-8 shrink-0 place-items-center rounded-control border border-line bg-sunken text-muted"><Icon name="link" size={15} /></span>
          <b className="truncate font-mono text-ui">{d.domain}</b>
          {d.verified ? <Badge tone="ok">Verified</Badge> : <Badge tone="warn">Waiting for DNS</Badge>}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {!d.verified && <Button size="sm" disabled={busy} onClick={() => act(() => post(`${path}/verify`, {}, AUTH), "Verified")}>Check DNS</Button>}
          {!d.verified && <Button size="sm" variant="ghost" disabled={busy} onClick={() => act(() => patch(path, { verified: true }, AUTH), "Marked verified")}>Mark verified</Button>}
          <IconButton icon="trash" label={`Stop claiming ${d.domain}`} disabled={busy} onClick={() => confirm(`Stop claiming ${d.domain}?`) && act(() => del(path, AUTH), "Domain removed")} />
        </div>
      </div>
      {d.dns_record && (
        <div className="min-w-0 rounded-control border border-line bg-sunken p-3">
          <p className="m-0 mb-2.5 text-ui-sm text-muted">Add this record at the domain's DNS provider, then choose Check DNS. Changes can take a while to appear.</p>
          <dl className="m-0 grid min-w-0 grid-cols-[64px_minmax(0,1fr)] items-center gap-x-3 gap-y-2 text-ui-sm">
            <dt className="text-faint">Type</dt><dd className="m-0"><code>{d.dns_record.type}</code></dd>
            <dt className="text-faint">Name</dt><dd className="m-0 min-w-0"><CopyText text={d.dns_record.name} label="record name" /></dd>
            <dt className="text-faint">Value</dt><dd className="m-0 min-w-0"><CopyText text={d.dns_record.value} label="record value" /></dd>
          </dl>
        </div>
      )}
      <div className="grid grid-cols-2 gap-3 max-phone:grid-cols-1">
        <Field label="Who joins"><JoinSelect value={d.join} disabled={busy} onChange={(join) => act(() => patch(path, { join }, AUTH), "Saved")} /></Field>
        <Field label="They join as"><RoleSelect roles={roles} value={d.role} disabled={busy} onChange={(role) => act(() => patch(path, { role }, AUTH), "Saved")} className="w-full" /></Field>
      </div>
    </div>
  );
}

function OrgSettings({ base, o, act, busy, onDeleted }) {
  const initial = { name: o.name, max_members: o.max_members ?? "", require_mfa: o.require_mfa, suspended: o.suspended, metadata: o.metadata, app_metadata: o.app_metadata };
  const [draft, setDraft] = useState(initial);
  const [run] = useAction();
  const changed = JSON.stringify(draft) !== JSON.stringify(initial);
  const save = () => act(() => patch(base, { ...draft, name: draft.name.trim(), max_members: draft.max_members === "" ? null : Number(draft.max_members) }, AUTH), "Saved");
  return (
    <>
      <Section title="Details" description={<>The slug <code>{o.slug}</code> cannot change.</>} icon="settings" actions={<Button variant="primary" size="sm" disabled={busy || !changed || !draft.name.trim()} onClick={save}>Save changes</Button>}>
        <div className="flex flex-col gap-4">
          <Field label="Name"><input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></Field>
          <Field label="Seats" optional hint={`The most members, pending invitations included. ${o.seats_used} in use. Empty for no limit.`}>
            <input type="number" min={1} value={draft.max_members} onChange={(e) => setDraft({ ...draft, max_members: e.target.value })} style={{ maxWidth: 140 }} />
          </Field>
          <Switch checked={draft.require_mfa} onChange={(v) => setDraft({ ...draft, require_mfa: v })} label="Members must use a second factor" hint="Without one, a member cannot sign in to the organization or use its pages in your app." />
          <Switch checked={draft.suspended} onChange={(v) => setDraft({ ...draft, suspended: v })} label="Suspended" hint="Nobody can sign in to it or change it. Members still see it in their list." />
          <Field label="Details only your app sets" optional hint="JSON such as a plan. Members can read it; tokens carry it as org_app, so policies can check it.">
            <JsonInput rows={4} value={draft.app_metadata} onChange={(app_metadata) => setDraft({ ...draft, app_metadata })} placeholder='{"plan": "team"}' />
          </Field>
          <Field label="Details its managers edit" optional hint="JSON the organization's own managers can change too.">
            <JsonInput rows={4} value={draft.metadata} onChange={(metadata) => setDraft({ ...draft, metadata })} />
          </Field>
        </div>
      </Section>
      <Section title="Delete organization" description={<>Removes its memberships, roles, teams, domains and invitations for good. The users stay.</>} icon="trash">
        <Button variant="danger" disabled={busy} onClick={async () => { if (confirm(`Delete ${o.name}? This cannot be undone.`) && await run(() => del(base, AUTH), "Organization deleted")) onDeleted(); }}>Delete organization</Button>
      </Section>
    </>
  );
}

const ACTIONS = {
  "org.created": "created the organization",
  "org.updated": "changed its details",
  "member.added": "added a member",
  "member.joined": "joined",
  "member.left": "left",
  "member.removed": "removed a member",
  "member.role_changed": "changed a role",
  "owner.transferred": "handed over ownership",
  "role.saved": "saved a role",
  "role.deleted": "deleted a role",
  "invitation.created": "invited someone",
  "invitation.revoked": "withdrew an invitation",
  "team.created": "created a team",
  "team.updated": "changed a team",
  "team.deleted": "deleted a team",
  "team.member_added": "added someone to a team",
  "team.member_removed": "took someone out of a team",
  "domain.added": "claimed a domain",
  "domain.verified": "verified a domain",
  "domain.updated": "changed a domain",
  "domain.removed": "stopped claiming a domain",
  "security.updated": "changed security settings",
};

function detail(e) {
  const d = e.data || {};
  if (e.action === "member.role_changed") return `${d.before} → ${d.after}`;
  if (d.role) return `as ${d.role}`;
  if (d.team) return `team ${d.team}`;
  if (d.fields?.length) return d.fields.join(", ");
  return "";
}

function OrgActivity({ base }) {
  const [before, setBefore] = useState(null);
  const page = useApi(`${base}/audit`, { ...AUTH, params: before ? { before } : {} });
  return (
    <Section title="Activity" description={<>What changed in the organization, from your app and from here. Members with the <code>org:audit.read</code> permission see the same list in your app.</>} icon="audit" flush>
      <Loading state={page} empty="Nothing has happened yet.">
        {(data) => (
          <>
            <Table
              rows={data.data}
              empty="Nothing has happened yet."
              columns={[
                { label: "When", render: (e) => when(e.created_at) },
                { label: "Who", render: (e) => (e.actor === "admin" ? <Badge>Studio or your server</Badge> : e.actor_email || <code>{e.actor}</code>) },
                { label: "What", render: (e) => <span>{ACTIONS[e.action] || e.action} {e.target && <code className="ml-1">{e.target}</code>} <span className="text-muted">{detail(e)}</span></span> },
              ]}
            />
            <div className="flex justify-end gap-2 p-3">
              {before && <Button size="sm" onClick={() => setBefore(null)}>Newest</Button>}
              {data.next && <Button size="sm" onClick={() => setBefore(data.next)}>Older</Button>}
            </div>
          </>
        )}
      </Loading>
    </Section>
  );
}
