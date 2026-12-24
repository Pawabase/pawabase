import { usePage } from "@/app/core/nav";
import { useState } from "react";
import Layout, { envHref, useSection } from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { ProviderLogo } from "@/shared/components/ProviderLogo";
import { Badge, Button, buttonClass, cn, copyToClipboard, EmptyState, FlatSections, ExportMenu, Field, IconButton, JsonInput, Loading, Modal, PageHead, PageTabs, Popover, Section, SectionTabs, Segmented, Select, Sheet, SideMenu, Switch, Table, TagInput, useAction, when } from "@/shared/components/ui";
import { PermissionPicker, RolePicker } from "@/features/users/components/AccessPickers";
import { api, del, envPath, patch, post, put, uploadAvatar, useApi } from "@/app/core/api";
import AuthWebhooks from "@/features/users/auth/Webhooks";
import Domains from "@/features/users/auth/Domains";
import Flow from "@/features/users/auth/Flow";
import Invitations from "@/features/users/auth/Invitations";
import Orgs from "@/features/users/auth/Organizations";
import Mfa from "@/features/users/auth/Mfa";
import EmailTemplates from "@/features/users/auth/EmailTemplates";
import ApiKeys from "@/features/users/directory/ApiKeys";
import Machines from "@/features/users/directory/Machines";
import Attributes from "@/features/users/directory/Attributes";
import Devices from "@/features/users/directory/Devices";
import PasswordPolicy from "@/features/users/directory/PasswordPolicy";
import Recovery from "@/features/users/directory/Recovery";
import SignIn from "@/features/users/directory/SignIn";
import Protection from "@/features/users/auth/Protection";
import Restrictions from "@/features/users/auth/Restrictions";
import Sessions from "@/features/users/auth/Sessions";
import TokenProfiles from "@/features/users/auth/TokenProfiles";
import { AUTH, AUTH_DEFAULTS, Avatar, device } from "@/features/users/auth/shared";
import { DataTable, DockedPanel } from "@/shared/components/DockedTable";
import UserActivity from "@/features/users/components/UserActivity";
import Transfer from "@/features/users/auth/Transfer";


import { AUTH_GROUPS } from "@/app/core/authNavigation";

const AUTH_PARTS = AUTH_GROUPS.flatMap((group) => group.items.map(([key, label]) => [key, label]));
const AUTH_LABELS = Object.fromEntries(AUTH_PARTS);
const AUTH_ABOUT = {
  users: "Everyone who has signed up to this environment. Open a person to manage their profile, security and access.",
  orgs: "Companies and teams your users belong to.",
  "org-roles": "The roles every organization has and the permissions they grant. Organizations can also make roles of their own from these permissions.",
  invitations: "People who have been invited and have not joined yet.",
  roles: "Named bundles of permissions you can give to people.",
  providers: "Let people sign in with an account they already have. Choose a provider to set it up.",
  oauth: "Your own OAuth or OpenID Connect servers, for an identity provider that is not on the list.",
  flow: "The whole authentication journey: who may join, how they prove themselves, and how long they stay signed in.",
  signin: "How people register and which identifiers they sign in with.",
  attributes: "The details a person has: which sign-up asks for, which they may change, and which ride in their token.",
  passwords: "Strength, reuse, expiry and breach checks.",
  recovery: "How someone gets back into an account they cannot sign in to.",
  devices: "Which browsers and apps people sign in from, and which are trusted.",
  "token-profiles": "Connect other services with guided, short-lived tokens built from your users’ trusted identity and access data.",
  apikeys: "Keys people create for themselves to call the API as themselves.",
  machines: "Services and AI agents that call the API as themselves, with their own access and keys.",
  webhooks: "Send auth events — sign-ups, sign-ins, password and MFA changes — to your own URLs, signed and retried, or run a flow the moment they happen.",
  mfa: "Authenticator apps, emailed codes and backup codes; who must use them, and who has.",
  sessions: "Everyone who is signed in right now, and how long a sign-in lasts.",
  protection: "Slow down guessing: lock accounts after repeated failures, and see who is locked.",
  restrictions: "Who may create an account, and with which email addresses.",
  domains: "Where a browser may be sent after signing in.",
  events: "Every sign-in, refresh and failure, newest first.",
  privacy: "Exports and erasures of a person's data. Open a person, then Security, to make one. Each is kept as a record with no personal data in it.",
  transfer: "Move people, roles and organizations between environments.",
  emails: "Choose Pawabase's default wording or one of your mail templates for each message.",
};

export default function Users({ env }) {
  const [tab, setTab] = useSection(Object.keys(AUTH_LABELS), "users");
  const base = ``;
  const group = AUTH_GROUPS.find((item) => item.items.some(([key]) => key === tab)) || AUTH_GROUPS[0];
  return (
    <Layout title="Users & auth" full={tab === "users" || tab === "orgs"}>
      <AuthTabs env={env} group={group} value={tab} onChange={setTab} />
      <PageHead title={AUTH_LABELS[tab]} description={AUTH_ABOUT[tab]} tab={group.items.length > 1 ? AUTH_LABELS[tab] : undefined} />
      {tab === "users" && <UserList base={base} />}
      {tab === "orgs" && <Orgs base={base} env={env} />}
      {tab === "invitations" && <Invitations base={base} />}
      {tab === "roles" && <Roles base={base} />}
      {tab === "providers" && <Providers env={env} kind="social" />}
      {tab === "oauth" && <Providers env={env} kind="custom" />}
      {tab === "flow" && <Flow env={env} />}
      {tab === "signin" && <SignIn env={env} />}
      {tab === "attributes" && <Attributes env={env} />}
      {tab === "passwords" && <PasswordPolicy env={env} />}
      {tab === "recovery" && <Recovery env={env} />}
      {tab === "devices" && <Devices env={env} base={base} />}
      {tab === "apikeys" && <ApiKeys env={env} base={base} />}
      {tab === "machines" && <Machines env={env} base={base} />}
      {tab === "webhooks" && <AuthWebhooks env={env} />}
      {tab === "mfa" && <Mfa env={env} base={base} />}
      {tab === "token-profiles" && <TokenProfiles env={env} base={base} />}
      {tab === "sessions" && <Sessions env={env} base={base} />}
      {tab === "protection" && <Protection env={env} base={base} />}
      {tab === "restrictions" && <Restrictions env={env} />}
      {tab === "domains" && <Domains env={env} />}
      {tab === "events" && <Events base={base} />}
      {tab === "privacy" && <PrivacyRequests base={base} />}
      {tab === "transfer" && <Transfer env={env} base={base} />}
      {tab === "emails" && <EmailTemplates env={env} />}
    </Layout>
  );
}

/** Sign-in providers for an environment. `social` is a grid of the providers Pawabase ships; `custom` lists your own OAuth servers. */
function Providers({ env, kind }) {
  const envState = useApi(envPath(env, "/settings"));
  const [editing, setEditing] = useState(null);
  const [search, setSearch] = useState("");
  const [run, busy] = useAction();
  const auth = { ...AUTH_DEFAULTS, ...(envState.data?.auth || {}) };
  const providers = auth.providers || {};
  const save = async (next) => {
    if (await run(() => patch(envPath(env, "/settings"), { auth: { ...auth, providers: next } }), "Saved")) { envState.reload(); setEditing(null); return true; }
    return false;
  };
  const customNames = Object.keys(providers).filter((name) => !KNOWN_PROVIDERS.includes(name));
  const configured = (name) => providerReady(name, providers[name]);
  return (
    <>
      <Loading state={envState}>
        {() => kind === "social" ? (
          <div className="flex flex-col gap-4 mx-auto flex w-full max-w-[760px] flex-col gap-4 px-4 pb-24 pt-6">
            <section className="flex flex-col gap-4">
              <div className="flex flex-col items-start justify-between gap-3 sm:flex-row sm:items-center">
                <div className="flex items-center gap-2"><h2 className="m-0 text-base font-semibold">Providers</h2><Badge>{KNOWN_PROVIDERS.length}</Badge></div>
                <input aria-label="Search providers" className="w-full sm:max-w-[240px]" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search providers" />
              </div>
              <div className="flex flex-col gap-3">
                {KNOWN_PROVIDERS.filter((name) => providerLabel(name).toLowerCase().includes(search.trim().toLowerCase())).map((name) => {
                  const conf = providers[name];
                  const status = !conf ? "Not set up" : conf.enabled === false ? "Disabled" : configured(name) ? "Enabled" : "Needs credentials";
                  const tone = status === "Enabled" ? "green" : status === "Needs credentials" ? "yellow" : undefined;
                  return <div key={name} className="flex flex-col items-start gap-4 rounded-sm border border-[var(--color-line)] p-5 sm:flex-row sm:items-center">
                    <ProviderLogo name={name} />
                    <div className="flex min-w-0 flex-1 flex-col gap-1.5"><div className="flex flex-wrap items-center gap-2"><b>{providerLabel(name)}</b><Badge tone={tone}>{status}</Badge></div><p className="m-0 text-ui-sm leading-relaxed text-muted">{conf ? "Manage sign-in settings and credentials." : `Let users sign in with their ${providerLabel(name)} account.`}</p></div>
                    <Button size="sm" onClick={() => setEditing({ name })}>{conf ? "Manage" : "Set up"}</Button>
                  </div>;
                })}
                {!KNOWN_PROVIDERS.some((name) => providerLabel(name).toLowerCase().includes(search.trim().toLowerCase())) && <p className="m-0 rounded-sm border border-[var(--color-line)] p-5 text-ui-sm text-muted">No providers match your search.</p>}
              </div>
            </section>
          </div>
        ) : (
          <Table
              framed
              search="servers"
              filters={[{ any: "Any state", of: (r) => (r.enabled === false ? "off" : "on"), options: [["on", "On"], ["off", "Off"]] }]}
              actions={<Button variant="primary" onClick={() => setEditing({ name: "", isNew: true })}><Icon name="plus" size={14} /> Add OAuth server</Button>}
              rows={customNames.map((name) => ({ name, ...providers[name] }))}
              onRowClick={(row) => setEditing({ name: row.name })}
              empty="No OAuth servers. Add one with its authorize, token and userinfo endpoints."
              columns={[
                { label: "Name", render: (row) => <b>{row.name}</b> },
                { label: "Authorize endpoint", render: (row) => <code>{row.authorize_endpoint || "—"}</code> },
                { label: "State", render: (row) => (row.enabled === false ? <Badge>disabled</Badge> : <Badge tone="green">enabled</Badge>) },
              ]}
            />
        )}
      </Loading>
      {editing && <ProviderSheet env={env} name={editing.name} isNew={editing.isNew} shipped={KNOWN_PROVIDERS.includes(editing.name)} value={providers[editing.name]} busy={busy} taken={Object.keys(providers)} onClose={() => setEditing(null)} onSave={(name, value) => save({ ...providers, [name]: value })} onRemove={(name) => { const next = { ...providers }; delete next[name]; return save(next); }} />}
    </>
  );
}

function ProviderSheet({ env, name, isNew, shipped, value, busy, taken, onClose, onSave, onRemove }) {
  const { gateway_url: gatewayUrl } = usePage().props;
  const [label, setLabel] = useState(name);
  const [draft, setDraft] = useState({ client_id: "", client_secret: "", enabled: true, scopes: [], ...(value || {}) });
  const [tab, setTab] = useState("settings");
  const [run, copying] = useAction();
  const set = (patchValues) => setDraft((d) => ({ ...d, ...patchValues }));
  const key = isNew ? label.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "-") : name;
  const nameTaken = isNew && taken.includes(key);
  const needsEndpoints = !shipped;
  const isApple = name === "apple";
  const callback = gatewayUrl ? `${gatewayUrl.replace(/\/$/, "")}/auth/v1/callback/${env}/${key || name}` : "";
  const complete = key && !nameTaken && draft.client_id && (!isApple || (draft.team_id && draft.key_id && draft.private_key)) && (!needsEndpoints || (draft.authorize_endpoint && draft.token_endpoint && draft.userinfo_endpoint));
  const copy = () => run(async () => { if (!await copyToClipboard(callback)) throw new Error("Copy failed. Select the address and copy it manually."); }, "Copied");
  return <Sheet title={isNew ? "Add OAuth server" : shipped ? `${providerLabel(name)} sign-in` : name} icon="enter" tabsPlacement="top" tabs={[{ value: "settings", label: "Settings" }, { value: "redirect", label: "Redirect address" }, { value: "advanced", label: "Advanced" }]} tab={tab} onTab={setTab} onClose={onClose} footer={!isNew && value ? <Button variant="danger" disabled={busy} onClick={() => confirm(`Remove ${name}?`) && onRemove(name)}>Remove</Button> : undefined}
    changes={1} saveMessage={isNew ? "New OAuth server" : `Editing ${name}`} busy={busy} canSave={complete} onSave={() => onSave(key, draft)} onDiscard={onClose}>
    <>
      {tab === "settings" && <>
        <Section title={shipped ? providerLabel(name) : "OAuth server"} description="Add the credentials from your provider's application settings." actions={<ProviderLogo name={shipped ? name : undefined} />}>
          {isNew && <Field label="Name" hint="Used in the sign-in address." error={nameTaken ? "That name is taken." : undefined}><input aria-label="Name" autoFocus value={label} onChange={(e) => setLabel(e.target.value)} placeholder="acme-sso" /></Field>}
          <Switch checked={draft.enabled !== false} onChange={(v) => set({ enabled: v })} label="Enable sign-in" hint="Allow users to sign in with this provider." />
        </Section>
        <Section icon="keys" title="Credentials" description={isApple ? "From your Apple developer account." : "Store secrets in Secrets and reference them with secret://NAME."}>
          <Field label={isApple ? "Services ID" : "Client ID"}><input aria-label={isApple ? "Services ID" : "Client ID"} value={draft.client_id || ""} onChange={(e) => set({ client_id: e.target.value })} placeholder={isApple ? "com.example.app.web" : ""} /></Field>
          {!isApple && <Field label="Client secret"><input aria-label="Client secret" value={draft.client_secret || ""} onChange={(e) => set({ client_secret: e.target.value })} placeholder="secret://CLIENT_SECRET" /></Field>}
          {isApple && <Field label="Team ID"><input aria-label="Team ID" value={draft.team_id || ""} onChange={(e) => set({ team_id: e.target.value })} /></Field>}
          {isApple && <Field label="Key ID" hint="The key you made for Sign in with Apple."><input aria-label="Key ID" value={draft.key_id || ""} onChange={(e) => set({ key_id: e.target.value })} /></Field>}
          {isApple && <Field label="Private key" hint="Store the .p8 file contents in Secrets and reference it here."><input aria-label="Private key" value={draft.private_key || ""} onChange={(e) => set({ private_key: e.target.value })} placeholder="secret://APPLE_PRIVATE_KEY" /></Field>}
          {name === "gitlab" && <Field label="GitLab address" optional hint="Leave empty for gitlab.com. For your own server, enter its address."><input aria-label="GitLab address" value={draft.base_url || ""} onChange={(e) => set({ base_url: e.target.value })} placeholder="https://gitlab.example.com" /></Field>}
        </Section>
      </>}
      {tab === "redirect" && (
        <Section icon="link" title="Connect your provider app" description={`Add this address to the provider's application settings as a redirect or callback address.${isApple ? " Apple requires HTTPS on a verified domain." : ""}`}>
          {callback
            ? <Field label="Redirect address"><div className="flex gap-2"><input aria-label="Redirect address" readOnly value={callback} onFocus={(e) => e.target.select()} className="font-mono text-ui-sm" /><Button disabled={copying} onClick={copy}>Copy</Button></div></Field>
            : <p className="m-0 text-ui-sm text-muted">The gateway address is unavailable. Reopen Studio through your project's gateway to get the full address.</p>}
        </Section>
      )}
      {tab === "advanced" && <>
        {needsEndpoints && (
          <Section icon="routes" title="Endpoints" description="Where your provider signs people in and hands back who they are.">
            <Field label="Authorize endpoint"><input aria-label="Authorize endpoint" value={draft.authorize_endpoint || ""} onChange={(e) => set({ authorize_endpoint: e.target.value })} placeholder="https://idp.example.com/oauth/authorize" /></Field>
            <Field label="Token endpoint"><input aria-label="Token endpoint" value={draft.token_endpoint || ""} onChange={(e) => set({ token_endpoint: e.target.value })} placeholder="https://idp.example.com/oauth/token" /></Field>
            <Field label="Userinfo endpoint"><input aria-label="Userinfo endpoint" value={draft.userinfo_endpoint || ""} onChange={(e) => set({ userinfo_endpoint: e.target.value })} placeholder="https://idp.example.com/oauth/userinfo" /></Field>
          </Section>
        )}
        <Section icon="policies" title="Scopes" description={`Extra permissions to ask the provider for${needsEndpoints ? "" : ", if your application needs them"}.`}>
          <Field label="Scopes" hint="Press Enter after each scope. Leave empty to use the provider defaults."><TagInput value={draft.scopes || []} onChange={(v) => set({ scopes: v })} placeholder="openid" /></Field>
        </Section>
      </>}
    </>
  </Sheet>;
}

const USER_FILTERS = [["", "All"], ["unverified", "Unverified"], ["disabled", "Disabled"], ["locked", "Locked"], ["mfa", "MFA on"], ["no_mfa", "MFA off"]];
const USER_PAGE = 50;
const USER_SEARCH_FIELDS = [["any", "Anything", "Email, name or username"], ["email", "Email", "Search by email"], ["name", "Name", "Search by name"], ["username", "Username", "Search by username"], ["id", "User ID", "Paste a user ID"]];

/** The one word for where a user stands, for sorting and exports. */
function userState(u) {
  if (u.disabled) return "disabled";
  if (u.locked_until && new Date(u.locked_until) > new Date()) return "locked";
  return !u.email_verified && !u.is_anonymous ? "unverified" : "active";
}

function UserStatus({ u }) {
  return (
    <span className="min-w-0 flex-wrap flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 6 }}>
      {u.disabled ? <Badge tone="red">disabled</Badge> : u.locked_until && new Date(u.locked_until) > new Date() ? <Badge tone="yellow">locked</Badge> : <Badge tone="green">active</Badge>}
      {u.is_anonymous ? <Badge>guest</Badge> : !u.email_verified && <Badge tone="yellow">unverified</Badge>}
      {u.mfa_enabled && <Badge tone="blue">MFA</Badge>}
    </span>
  );
}

function UserList({ base }) {
  const [search, setSearch] = useState("");
  const [field, setField] = useState("any");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(0);
  const users = useApi(`${base}/users`, { ...AUTH, params: { search, field, status, limit: USER_PAGE, offset: page * USER_PAGE } });
  const [selected, setSelected] = useState(null);
  const [creating, setCreating] = useState(false);
  const total = users.data?.total ?? 0;
  const from = total ? page * USER_PAGE + 1 : 0;
  const to = Math.min(total, (page + 1) * USER_PAGE);
  const [visible, setVisible] = useState(readColumns);
  const [widths, setWidths] = useState({});
  const shownColumns = USER_COLUMNS.filter((c) => visible.includes(c.key));
  const columns = shownColumns;
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-2 px-gutter pt-4 pb-4">
        <div className="flex h-control w-[min(360px,100%)] items-center overflow-hidden rounded-control border border-field-line bg-field focus-within:border-brand focus-within:ring-3 focus-within:ring-brand/15">
          <Select aria-label="Search by" value={field} menuWidth={180} className="h-full w-auto shrink-0 [&_button]:h-full [&_button]:rounded-none [&_button]:border-0 [&_button]:bg-transparent [&_button]:pr-2 [&_button]:text-ui-sm [&_button]:text-muted [&_button]:shadow-none [&_button]:focus:ring-0" onChange={(e) => { setField(e.target.value); setPage(0); }}>
            {USER_SEARCH_FIELDS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </Select>
          <span className="h-5 w-px shrink-0 bg-line" aria-hidden="true" />
          <input className="h-full min-w-0 flex-1 border-0 bg-transparent px-3 text-ui shadow-none focus:ring-0" placeholder={USER_SEARCH_FIELDS.find(([value]) => value === field)?.[2] || "Search"} value={search} onChange={(e) => { setSearch(e.target.value); setPage(0); }} aria-label="Search users" />
        </div>
        <div className="relative flex w-[150px] items-center [&>svg]:pointer-events-none [&>svg]:absolute [&>svg]:left-2.5 [&>svg]:z-1 [&>svg]:text-faint">
          <Select aria-label="Filter by status" value={status} menuWidth={220} onChange={(e) => { setStatus(e.target.value); setPage(0); }}>
            {USER_FILTERS.map(([value, label]) => <option key={value} value={value}>{value ? label : "All users"}</option>)}
          </Select>
        </div>
        {status && <Button size="sm" variant="ghost" onClick={() => { setStatus(""); setPage(0); }}><Icon name="x" size={13} />Clear filter</Button>}
        <span className="flex-1 min-w-0" />
        <span className="mr-1 text-ui-sm text-muted tabular-nums">{users.data ? `${total.toLocaleString()} ${total === 1 ? "user" : "users"}` : ""}</span>
        <ColumnsMenu visible={visible} onChange={(next) => { setVisible(next); writeColumns(next); }} />
        <ExportMenu name="users" columns={columns} rows={users.data?.data} />
        <Button variant="primary" onClick={() => setCreating(true)}><Icon name="plus" size={14} />New user</Button>
      </div>
      <div className="relative flex min-h-0 flex-1 flex-col">
      <section className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden border-y border-line">
        <Loading state={users}>
          {(data) => (
            <>
              {data.data.length === 0 && !search && !status ? (
                <div className="px-gutter py-4"><EmptyState title="No users yet" action={<Button onClick={() => setCreating(true)}><Icon name="plus" size={14} />New user</Button>}>People appear here when they sign up from your app.</EmptyState></div>
              ) : (
                <DataTable rows={data.data} columns={shownColumns} widths={widths} onWidth={(key, w) => setWidths((cur) => ({ ...cur, [key]: w }))} selectedId={selected?.id} onRowClick={setSelected} />
              )}
              {total > USER_PAGE && (
                <div className="pager flex items-center justify-between p-[0_var(--spacing-gutter)] border-t border-t-line gap-3 min-h-12 text-muted text-ui-sm">
                  <span className="text-muted small text-ui-sm">{from}–{to} of {total}</span>
                  <span className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5"><Button size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</Button><Button size="sm" disabled={to >= total} onClick={() => setPage(page + 1)}>Next</Button></span>
                </div>
              )}
            </>
          )}
        </Loading>
      </section>
      {selected && <div className="absolute inset-y-0 right-0 z-10 flex w-[480px] max-w-[46%]">
      <UserDetail key={selected.id} base={base} id={selected.id} onClose={() => { setSelected(null); users.reload(); }} />
      </div>}
      </div>
      {creating && <NewUser base={base} onClose={() => setCreating(false)} onCreated={() => { setCreating(false); users.reload(); }} />}
    </div>
  );
}

/** The tabs of one Users & auth entry: underlines under the page head. An item that is its own page takes you there. */
function AuthTabs({ env, group, value, onChange }) {
  if (group.items.length < 2) return null;
  return (
    <PageTabs
      tabs={group.items.map(([key, label, icon]) => ({ value: key, label, icon }))}
      value={value}
      onChange={(key) => {
        const item = group.items.find(([k]) => k === key);
        if (item?.[3]) window.location.assign(envHref(env, item[3]));
        else onChange(key);
      }}
    />
  );
}

const USER_TABS = [{ value: "profile", label: "Profile" }, { value: "security", label: "Security" }, { value: "access", label: "Access" }, { value: "orgs", label: "Organizations" }, { value: "activity", label: "Activity" }];

const COLUMNS_KEY = "pawabase.users.columns";
const DEFAULT_COLUMNS = ["id", "name", "email", "phone", "providers", "status", "last", "created"];

function readColumns() {
  try {
    const saved = JSON.parse(localStorage.getItem(COLUMNS_KEY) || "null");
    return Array.isArray(saved) ? saved : DEFAULT_COLUMNS;
  } catch { return DEFAULT_COLUMNS; }
}

function writeColumns(list) {
  try { localStorage.setItem(COLUMNS_KEY, JSON.stringify(list)); } catch { /* lasts for this page only */ }
}

const USER_COLUMNS = [
  { key: "id", label: "User ID", width: 230, csv: (u) => u.id, render: (u) => <span className="block truncate font-mono text-ui-sm text-muted" title={u.id}>{u.id}</span> },
  { key: "name", label: "Display name", width: 200, csv: (u) => u.name || "", render: (u) => <span className="flex min-w-0 items-center gap-2.5"><Avatar text={u.name || u.email || "Guest"} src={u.avatar_url} /><span className="truncate font-medium">{u.name || <span className="font-normal text-faint">—</span>}</span></span> },
  { key: "username", label: "Username", width: 160, csv: (u) => u.username || "", render: (u) => u.username ? <span className="truncate">{u.username}</span> : <span className="text-faint">—</span> },
  { key: "email", label: "Email", width: 260, csv: (u) => u.email || "", render: (u) => u.email ? <span className="truncate">{u.email}</span> : <span className="text-faint">—</span> },
  { key: "phone", label: "Phone", width: 150, csv: (u) => u.phone || "", render: (u) => u.phone ? <span className="truncate">{u.phone}</span> : <span className="text-faint">—</span> },
  { key: "providers", label: "Providers", width: 200, csv: (u) => (u.identities || []).map((i) => i.provider).join("; "), render: (u) => <span className="flex min-w-0 flex-wrap gap-1.5">{(u.identities || []).map((i) => <Badge key={i.id}>{i.provider}</Badge>)}{u.has_password !== false && <Badge>password</Badge>}</span> },
  { key: "roles", label: "Roles", width: 170, csv: (u) => (u.roles || []).join("; "), render: (u) => (u.roles || []).length ? <span className="flex min-w-0 flex-wrap gap-1.5">{u.roles.map((r) => <Badge key={r}>{r}</Badge>)}</span> : <span className="text-faint">—</span> },
  { key: "mfa", label: "MFA", width: 100, csv: (u) => (u.mfa_enabled ? "on" : "off"), render: (u) => <span className={u.mfa_enabled ? "text-ui-sm" : "text-ui-sm text-faint"}>{u.mfa_enabled ? "On" : "Off"}</span> },
  { key: "status", label: "Status", width: 130, csv: (u) => userState(u), render: (u) => <UserStatus u={u} /> },
  { key: "last", label: "Last sign-in", width: 170, csv: (u) => u.last_sign_in_at || "", render: (u) => (u.last_sign_in_at ? when(u.last_sign_in_at) : <span className="text-faint">never</span>) },
  { key: "created", label: "Created", width: 170, csv: (u) => u.created_at || "", render: (u) => when(u.created_at) },
];

/** Columns to show or hide, kept in this browser. */
function ColumnsMenu({ visible, onChange }) {
  const toggle = (key) => onChange(visible.includes(key) ? visible.filter((k) => k !== key) : USER_COLUMNS.map((c) => c.key).filter((k) => k === key || visible.includes(k)));
  return (
    <Popover
      label="Columns"
      width={220}
      align="end"
      trigger={(props) => (
        <Button {...props} size="md"><Icon name="resources" size={14} />Columns</Button>
      )}
    >
      {() => (
        <div className="flex flex-col gap-0.5 p-2" role="menu">
          {USER_COLUMNS.map((c) => (
            <label key={c.key} className="flex cursor-pointer items-center gap-2.5 rounded-control px-2 py-1.5 text-ui-sm hover:bg-hover">
              <input type="checkbox" checked={visible.includes(c.key)} onChange={() => toggle(c.key)} />
              {c.label}
            </label>
          ))}
        </div>
      )}
    </Popover>
  );
}

function UserDetail({ base, id, onClose }) {
  const user = useApi(`${base}/users/${id}`, AUTH);
  const [tab, setTab] = useState("profile");
  const [run, busy] = useAction();
  const act = async (fn, label) => { if (await run(fn, label)) user.reload(); };
  const u = user.data;
  const locked = u?.locked_until && new Date(u.locked_until) > new Date();
  return (
    <DockedPanel
      title={u ? (u.name || u.email || "Guest") : "User"}
      subtitle={u?.name ? u.email : undefined}
      tabs={USER_TABS}
      tabsPlacement="top"
      tab={tab}
      onTab={setTab}
      onClose={onClose}
    >
      <Loading state={user}>
        {() => (
          <>
            {tab === "profile" && <UserProfile base={base} id={id} u={u} act={act} busy={busy} />}
            {tab === "security" && (
              <>
                <Section title="Account" description={<><UserStatus u={u} /></>} icon="settings">
                  <div className="min-w-0 flex-wrap flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">
                    <Button disabled={busy} onClick={() => act(() => patch(`${base}/users/${id}`, { disabled: !u.disabled }, AUTH), u.disabled ? "Enabled" : "Disabled")}>{u.disabled ? "Enable account" : "Disable account"}</Button>
                    {locked && <Button disabled={busy} onClick={() => act(() => patch(`${base}/users/${id}`, { unlock: true }, AUTH), "Unlocked")}>Unlock</Button>}
                    {!u.email_verified && <Button disabled={busy} onClick={() => act(() => patch(`${base}/users/${id}`, { email_verified: true }, AUTH), "Marked verified")}>Mark email verified</Button>}
                  </div>
                  {locked && <p className="text-xs font-book text-muted leading-[1.45]" style={{ margin: "10px 0 0" }}>Locked until {when(u.locked_until)} after repeated failed sign-ins.</p>}
                </Section>
                <Section icon="secrets" title="Password" description={<>{u.has_password ? "This person signs in with a password." : "No password is set. They sign in with a link or a social account."}</>} icon="settings">
                  <SetPassword busy={busy} onSet={(password) => act(() => patch(`${base}/users/${id}`, { password }, AUTH), "Password set")} />
                </Section>
                <Section icon="policies" title="Second factor" description={<>{u.mfa_enabled ? "An authenticator app is set up." : "None set up."}</>} icon="settings">
                  {u.mfa_enabled && <Button disabled={busy} onClick={() => confirm("Remove this person's second factors?") && act(() => post(`${base}/users/${id}/mfa/reset`, {}, AUTH), "Second factors removed")}>Remove second factors</Button>}
                </Section>
                <Section title="Sessions" description={<>Where this person is signed in.</>} icon="terminal" actions={<Button size="sm" disabled={busy || !(u.sessions || []).length} onClick={() => act(() => post(`${base}/users/${id}/sessions/revoke`, {}, AUTH), "Signed out everywhere")}>Sign out everywhere</Button>}>
                  <Table rows={u.sessions || []} empty="No active sessions." columns={[
                    { label: "Device", render: (s) => device(s.user_agent) },
                    { label: "IP", render: (s) => <code>{s.ip || "—"}</code> },
                    { label: "Last active", render: (s) => when(s.last_seen_at || s.created_at) },
                    { label: "", render: (s) => <Button size="sm" disabled={busy} onClick={() => act(() => del(`${base}/users/${id}/sessions/${s.id}`, AUTH), "Session ended")}>End</Button> },
                  ]} />
                </Section>
                <Section icon="audit" title="Data requests" description={<>Hand the person what you hold about them, or erase them. Each is recorded under Data requests.</>} icon="settings">
                  <DataRequests base={base} user={u} busy={busy} run={run} onErased={onClose} />
                </Section>
                <Section icon="trash" title="Delete user" description={<>Signs them out, removes their linked accounts and releases the email address. Their history stays.</>} icon="settings">
                  <Button variant="danger" disabled={busy} onClick={async () => { if (confirm(`Delete ${u.email}?`) && await run(() => del(`${base}/users/${id}`, AUTH), "Deleted")) onClose(); }}>Delete user</Button>
                </Section>
              </>
            )}
            {tab === "access" && <Grants base={base} id={id} user={u} onDone={user.reload} />}
            {tab === "orgs" && (
              <Table rows={u.organizations || []} empty="Not a member of any organization." columns={[
                { label: "Organization", render: (o) => <b>{o.name}</b> },
                { label: "Slug", render: (o) => <code>{o.slug}</code> },
                { label: "Role", render: (o) => <Badge>{o.role}</Badge> },
              ]} />
            )}
            {tab === "activity" && <div className="flex min-w-0 flex-col px-5 py-4"><UserActivity base={base} id={id} /></div>}
          </>
        )}
      </Loading>
    </DockedPanel>
  );
}

/** Export or erase one person's data. The export downloads as JSON; erasing is final and asks for the email address to be typed. */
function DataRequests({ base, user, busy, run, onErased }) {
  const [confirming, setConfirming] = useState(false);
  const [typed, setTyped] = useState("");
  const matches = typed.trim().toLowerCase() === (user.email || "").toLowerCase();
  async function download() {
    const answer = await run(() => post(`${base}/users/${user.id}/privacy/export`, {}, AUTH), "Export ready");
    if (!answer) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(answer.data, null, 2)], { type: "application/json" }));
    const link = Object.assign(document.createElement("a"), { href: url, download: `user-${user.id}-data.json` });
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }
  return (
    <div className="flex flex-col gap-3">
      <div className="min-w-0 flex-wrap flex items-center gap-2">
        <Button disabled={busy} onClick={download}><Icon name="arrowDown" size={14} /> Export their data</Button>
        {!confirming && <Button variant="danger" disabled={busy} onClick={() => setConfirming(true)}>Erase their data…</Button>}
      </div>
      <p className="text-xs font-book text-muted leading-[1.45]" style={{ margin: 0 }}>The export covers what sign-in keeps: profile, linked accounts, sessions, devices, sign-in history and the requests they made. Rows in your own tables are yours to export.</p>
      {confirming && (
        <div className="flex flex-col gap-2">
          <p className="text-xs font-book text-muted leading-[1.45]" style={{ margin: 0 }}>This deletes the account and clears their name, address, devices and sign-in and request history. It cannot be undone. Type <b>{user.email}</b> to confirm.</p>
          <div className="min-w-0 flex-wrap flex items-center gap-2">
            <input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={user.email} aria-label="Type the email address to confirm" autoComplete="off" />
            <Button variant="danger" disabled={busy || !matches} onClick={async () => { if (await run(() => post(`${base}/users/${user.id}/privacy/erase`, { confirm: typed.trim() }, AUTH), "Erased")) onErased(); }}>Erase for good</Button>
            <Button disabled={busy} onClick={() => { setConfirming(false); setTyped(""); }}>Cancel</Button>
          </div>
        </div>
      )}
    </div>
  );
}

/** The exports and erasures handled in this environment. A record holds no personal data: the person's id and what was found or removed. */
function PrivacyRequests({ base }) {
  const requests = useApi(`${base}/privacy/requests`, AUTH);
  const sum = (r) => Object.entries(r.result || {}).filter(([, n]) => n).map(([k, n]) => `${n} ${k.replace(/_/g, " ")}`).join(", ") || "nothing held";
  return (
    <>
            <Table
              framed
              state={requests}
              rows={requests.data?.data}
              search="requests"
              filters={[{ any: "Any request", of: (r) => r.kind, options: [["export", "Exported"], ["erase", "Erased"]] }]}
              empty="No data requests yet."
              columns={[
                { label: "When", sort: (r) => r.created_at, render: (r) => when(r.created_at) },
                { label: "Request", sort: (r) => r.kind, render: (r) => <Badge tone={r.kind === "erase" ? "red" : "blue"}>{r.kind === "erase" ? "erased" : "exported"}</Badge> },
                { label: "Person", sort: (r) => r.subject_id, render: (r) => <code>{r.subject_id}</code> },
                { label: "What was found or removed", render: (r) => sum(r), csv: (r) => sum(r) },
              ]}
            />
    </>
  );
}

function SetPassword({ busy, onSet }) {
  const [value, setValue] = useState("");
  return (
    <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">
      <input type="password" value={value} onChange={(e) => setValue(e.target.value)} placeholder="New password" autoComplete="new-password" aria-label="New password" />
      <Button disabled={busy || !value} onClick={() => { onSet(value); setValue(""); }}>Set password</Button>
    </div>
  );
}

function UserProfile({ base, id, u, act, busy }) {
  const env = base.split("/").pop();
  const [name, setName] = useState(u.name || "");
  const [meta, setMeta] = useState({ user: u.user_metadata || {}, app: u.app_metadata || {} });
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  return (
    <>
      <Section title="Profile" description={<>{u.email}{u.email_verified ? " · verified" : " · not verified"}</>} icon="settings">
        <div className="min-w-0 flex items-center gap-3 [&.wrap]:flex-wrap" style={{ marginBottom: 14 }}>
          <Avatar text={u.name || u.email || "Guest"} src={u.avatar_url} size={56} />
          <label className={buttonClass()} style={busy ? { opacity: 0.45, cursor: "not-allowed" } : undefined}>
            {u.avatar_url ? "Change picture" : "Upload picture"}
            <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden disabled={busy} onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ""; if (file) act(() => uploadAvatar(env, id, file), "Picture saved"); }} />
          </label>
          {u.avatar_url && <Button disabled={busy} onClick={() => act(() => del(`${base}/users/${id}/avatar`, AUTH), "Picture removed")}>Remove</Button>}
        </div>
        <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Name" aria-label="Name" />
          <Button disabled={busy || name === (u.name || "")} onClick={() => act(() => patch(`${base}/users/${id}`, { name }, AUTH), "Saved")}>Save name</Button>
        </div>
        <dl className="kv grid grid-cols-[160px_minmax(0,_1fr)] gap-0 text-ui [&_dt]:text-muted [&_dd]:m-0 [&_dd]:min-w-0 [&_dd]:wrap-anywhere border-t border-t-line [&_dt]:p-[10px_0] [&_dt]:border-b [&_dt]:border-b-line [&_dd]:p-[10px_0] [&_dd]:border-b [&_dd]:border-b-line" style={{ marginTop: 14 }}>
          <dt>Username</dt><dd>{u.username}</dd>
          <dt>Joined</dt><dd>{when(u.created_at)}</dd>
          <dt>Last sign-in</dt><dd>{u.last_sign_in_at ? `${when(u.last_sign_in_at)}${u.last_sign_in_ip ? ` from ${u.last_sign_in_ip}` : ""}` : "never"}</dd>
          <dt>Linked accounts</dt><dd>{(u.identities || []).length ? <span className="min-w-0 flex-wrap flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 6 }}>{u.identities.map((i) => <Badge key={i.id}>{i.provider}</Badge>)}</span> : "none"}</dd>
        </dl>
      </Section>
      <Section title="Public metadata" description={<>Their own profile data. The person and your application can read and change it.</>} icon="users">
        <JsonInput value={meta.user} onChange={(v) => setMeta((m) => ({ ...m, user: v }))} rows={6} />
        <div style={{ marginTop: 10 }}><Button disabled={busy || same(meta.user, u.user_metadata || {})} onClick={() => act(() => patch(`${base}/users/${id}`, { user_metadata: meta.user }, AUTH), "Metadata saved")}>Save public metadata</Button></div>
      </Section>
      <Section title="Private metadata" description={<>Only your servers can change this. It travels in the person's access token, so keep it small.</>} icon="database">
        <JsonInput value={meta.app} onChange={(v) => setMeta((m) => ({ ...m, app: v }))} rows={6} />
        <div style={{ marginTop: 10 }}><Button disabled={busy || same(meta.app, u.app_metadata || {})} onClick={() => act(() => patch(`${base}/users/${id}`, { app_metadata: meta.app }, AUTH), "Metadata saved")}>Save private metadata</Button></div>
      </Section>
    </>
  );
}

function Grants({ base, id, user, onDone }) {
  const roleList = useApi(`${base}/roles`, AUTH);
  const resources = useApi(`${base}/resources`, { params: { limit: 500 } });
  const [roles, setRoles] = useState(user.roles || []);
  const [permissions, setPermissions] = useState(user.permissions || []);
  const [run, busy] = useAction();
  const sameSet = (x, y) => x.length === y.length && x.every((v) => y.includes(v));
  const saveRoles = async () => { if (await run(() => patch(`${base}/users/${id}`, { roles }, AUTH), "Roles saved")) onDone(); };
  const savePermissions = async () => {
    const before = user.permissions || [];
    const add = permissions.filter((p) => !before.includes(p));
    const remove = before.filter((p) => !permissions.includes(p));
    const steps = [];
    if (add.length) steps.push(() => post(`${base}/users/${id}/permissions`, { permissions: add }, AUTH));
    if (remove.length) steps.push(() => api("DELETE", `${base}/users/${id}/permissions`, { permissions: remove }, AUTH));
    if (await run(async () => { for (const step of steps) await step(); return true; }, "Permissions saved")) onDone();
  };
  return (
    <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5" style={{ gap: 14 }}>
      <Field label="Roles" hint="Click to give or take away a role. Hover a role to see what it allows.">
        <RolePicker value={roles} onChange={setRoles} roles={roleList.data?.data || []} />
      </Field>
      <div><Button disabled={busy || sameSet(roles, user.roles || [])} onClick={saveRoles}>Save roles</Button></div>
      <Field label="Direct permissions" hint="On top of what the roles allow.">
        <PermissionPicker value={permissions} onChange={setPermissions} known={roleList.data?.permissions || []} resources={(resources.data?.data || []).map((r) => r.name)} />
      </Field>
      <div><Button disabled={busy || sameSet(permissions, user.permissions || [])} onClick={savePermissions}>Save permissions</Button></div>
    </div>
  );
}

function NewUser({ base, onClose, onCreated }) {
  const [data, setData] = useState({ email: "", password: "", name: "" });
  const [run, busy] = useAction();
  return (
    <Modal title="New user" onClose={onClose} footer={<Button variant="primary" disabled={busy || !data.email} onClick={async () => { if (await run(() => post(`${base}/users`, { ...data, password: data.password || null }, AUTH), "User created")) onCreated(); }}>Create</Button>}>
      <Field label="Email"><input autoFocus value={data.email} onChange={(e) => setData({ ...data, email: e.target.value })} /></Field>
      <Field label="Name"><input value={data.name} onChange={(e) => setData({ ...data, name: e.target.value })} /></Field>
      <Field label="Password" hint="Optional. No email is sent: without a password they get in with Forgot password, a sign-in link or social sign-in."><input type="password" value={data.password} onChange={(e) => setData({ ...data, password: e.target.value })} /></Field>
    </Modal>
  );
}

function Roles({ base }) {
  const roles = useApi(`${base}/roles`, AUTH);
  const resources = useApi(`${base}/resources`, { params: { limit: 500 } });
  const [editing, setEditing] = useState(null);
  const [run, busy] = useAction();
  return (
    <>
        <Table framed state={roles} rows={roles.data?.data} search="roles" filters={[{ any: "Any permission", of: (r) => r.permissions }]} empty="No roles yet."
          actions={<Button variant="primary" onClick={() => setEditing({ isNew: true, name: "", description: "", permissions: [] })}><Icon name="plus" size={14} />New role</Button>} onRowClick={(r) => setEditing({ ...r, permissions: r.permissions || [] })} columns={[
          { label: "Role", render: (r) => <b>{r.name}</b> }, { label: "Description", key: "description" },
          { label: "Permissions", render: (r) => <div className="min-w-0 flex-wrap flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">{(r.permissions || []).map((p) => <Badge key={p}>{p}</Badge>)}</div> },
          { label: "Members", key: "members" },
        ]} />
      {editing && (
        <Modal size="large" title={editing.isNew ? "New role" : editing.name} onClose={() => setEditing(null)} footer={!editing.isNew ? <Button variant="danger" onClick={async () => { if (await run(() => del(`${base}/roles/${editing.name}`, AUTH), "Deleted")) { setEditing(null); roles.reload(); } }}>Delete</Button> : undefined}
          changes={1} saveMessage={editing.isNew ? "New role" : `Editing ${editing.name}`} busy={busy} canSave={Boolean(editing.name)} onDiscard={() => setEditing(null)} onSave={async () => {
            const body = { name: editing.name, description: editing.description || "", permissions: editing.permissions };
            if (await run(() => put(`${base}/roles`, body, AUTH), "Saved")) { setEditing(null); roles.reload(); }
          }}>
          <Section icon="policies" title="Role" description="A name people are given, and what it lets them do.">
          <Field label="Name"><input value={editing.name} disabled={!editing.isNew} onChange={(e) => setEditing({ ...editing, name: e.target.value })} placeholder="editor" /></Field>
          <Field label="Description"><input value={editing.description || ""} onChange={(e) => setEditing({ ...editing, description: e.target.value })} /></Field>
          </Section>
          <Section icon="keys" title="Permissions" description="Click to allow. * grants everything.">
            <PermissionPicker value={editing.permissions} onChange={(permissions) => setEditing({ ...editing, permissions })} known={roles.data?.permissions || []} resources={(resources.data?.data || []).map((r) => r.name)} />
          </Section>
        </Modal>
      )}
    </>
  );
}

function Events({ base }) {
  const [failed, setFailed] = useState(false);
  const events = useApi(`${base}/events`, { ...AUTH, params: { failed: failed ? "true" : "" } });
  return (
    <Table
      framed
      state={events}
      rows={events.data?.data}
      search="entries"
      filters={[{ any: "Any event", of: (e) => e.kind }]}
      tools={<div className="w-[150px]"><Select aria-label="Result" value={failed ? "failed" : ""} onChange={(e) => setFailed(e.target.value === "failed")}><option value="">Any result</option><option value="failed">Failed</option></Select></div>}
      empty={failed ? "No failed sign-ins." : "No activity yet."}
      columns={[{ label: "When", render: (e) => when(e.at) }, { label: "Event", key: "kind" }, { label: "Email", key: "email" }, { label: "Result", render: (e) => <Badge tone={e.success ? "green" : "red"}>{e.success ? "ok" : e.reason || "failed"}</Badge> }, { label: "IP", key: "ip" }]} />
  );
}

const KNOWN_PROVIDERS = ["google", "github", "discord", "microsoft", "gitlab", "linkedin", "slack", "facebook", "twitch", "apple"];
const PROVIDER_LABELS = { github: "GitHub", gitlab: "GitLab", linkedin: "LinkedIn" };
const providerLabel = (name) => PROVIDER_LABELS[name] || name[0].toUpperCase() + name.slice(1);
/** What a provider needs before it can be offered: Apple signs its own secret from a key, so it needs a team and a key. */
const providerReady = (name, conf) => Boolean(conf?.client_id) && (name !== "apple" || Boolean(conf.team_id && conf.key_id && conf.private_key));
