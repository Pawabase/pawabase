import { usePage } from "@inertiajs/react";
import { useState } from "react";
import Layout, { envHref, useSection } from "../../components/Layout";
import { Icon } from "../../components/icons";
import { Badge, Button, Card, Field, IconButton, JsonInput, Loading, Modal, PageHead, Section, Segmented, Sheet, SideMenu, Switch, Table, TagInput, useAction, when } from "../../components/ui";
import { PermissionPicker, RolePicker } from "../../components/AccessPickers";
import { api, del, envPath, patch, post, put, useApi } from "../../lib/api";
import Domains from "./auth/Domains";
import Invitations, { InviteSheet } from "./auth/Invitations";
import Mfa from "./auth/Mfa";
import Legal from "./auth/Legal";
import Brand from "./auth/Brand";
import EmailTemplates from "./auth/EmailTemplates";
import ApiKeys from "./directory/ApiKeys";
import Attributes from "./directory/Attributes";
import Devices from "./directory/Devices";
import Federation from "./directory/Federation";
import PasswordPolicy from "./directory/PasswordPolicy";
import Recovery from "./directory/Recovery";
import SignIn from "./directory/SignIn";
import Protection from "./auth/Protection";
import Restrictions from "./auth/Restrictions";
import Sessions from "./auth/Sessions";
import { AUTH, AUTH_DEFAULTS, Avatar, device } from "./auth/shared";
import Transfer from "./auth/Transfer";


// The secondary sidebar, in the order a person sets an environment's auth up.
const AUTH_GROUPS = [
  { items: [["users", "Users", "users"], ["orgs", "Organizations", "org"], ["invitations", "Invitations", "send"], ["roles", "Roles", "policies"]] },
  { title: "Sign-in", items: [["signin", "Sign-in & registration", "enter"], ["attributes", "Attributes", "braces"], ["providers", "Social providers", "external"], ["federation", "Company sign-in", "org"], ["oauth", "OAuth servers", "link"]] },
  { title: "Security", items: [["passwords", "Password policy", "secrets"], ["mfa", "Multi-factor", "keys"], ["recovery", "Account recovery", "refresh"], ["devices", "Devices", "terminal"], ["sessions", "Sessions", "clock"], ["protection", "Attack protection", "policies"], ["restrictions", "Restrictions", "audit"], ["domains", "Domains", "link"]] },
  { title: "Developers", items: [["apikeys", "User API keys", "keys"]] },
  { title: "Look & feel", items: [["brand", "Brand", "sparkle"], ["legal", "Legal", "book"], ["emails", "Email templates", "mail-templates"]] },
  { title: "Records", items: [["events", "Sign-in activity", "events"], ["transfer", "Import & export", "upload"]] },
];
const AUTH_PARTS = AUTH_GROUPS.flatMap((group) => group.items.map(([key, label]) => [key, label]));
const AUTH_LABELS = Object.fromEntries(AUTH_PARTS);
const AUTH_ABOUT = {
  users: "Everyone who has signed up to this environment. Open a person to manage their profile, security and access.",
  orgs: "Companies, teams and workspaces your users belong to.",
  invitations: "People who have been invited and have not joined yet.",
  roles: "Named bundles of permissions you can give to people.",
  providers: "Let people sign in with an account they already have. Choose a provider to set it up.",
  oauth: "Your own OAuth or OpenID Connect servers, for an identity provider that is not on the list.",
  signin: "How people register and which identifiers they sign in with.",
  attributes: "The details a person has: which sign-up asks for, which they may change, and which ride in their token.",
  federation: "Let a company's people sign in with their own identity provider: OpenID Connect or SAML 2.0.",
  passwords: "Strength, reuse, expiry and breach checks.",
  recovery: "How someone gets back into an account they cannot sign in to.",
  devices: "Which browsers and apps people sign in from, and which are trusted.",
  apikeys: "Keys people create for themselves to call the API as themselves.",
  legal: "Your terms, privacy policy and other documents: what people see and what they must accept.",
  brand: "Your name, colour and logo: how sign-in pages and emails look.",
  mfa: "Authenticator apps, emailed codes and backup codes; who must use them, and who has.",
  sessions: "Everyone who is signed in right now, and how long a sign-in lasts.",
  protection: "Slow down guessing: lock accounts after repeated failures, and see who is locked.",
  restrictions: "Who may create an account, and with which email addresses.",
  domains: "Where a browser may be sent after signing in.",
  events: "Every sign-in, refresh and failure, newest first.",
  transfer: "Move people, roles and organizations between environments.",
  emails: "Choose Pawabase's default wording or one of your mail templates for each message.",
};

export default function Users({ env }) {
  const [tab, setTab] = useSection(Object.keys(AUTH_LABELS), "users");
  const base = `/envs/${env}`;
  const subnav = {
    title: "Users & auth",
    groups: [
      ...AUTH_GROUPS.map((group) => ({ title: group.title, items: group.items.map(([key, label, icon]) => ({ key, label, icon })) })),
      { pinned: true, items: [{ key: "policies", label: "Policies", icon: "policies", href: envHref(env, "policies"), external: true }] },
    ],
    active: tab,
    onSelect: setTab,
  };
  return (
    <Layout title="Users & auth" subnav={subnav}>
      <PageHead title={AUTH_LABELS[tab]} description={AUTH_ABOUT[tab]} />
      {tab === "users" && <UserList base={base} />}
      {tab === "orgs" && <Orgs base={base} />}
      {tab === "invitations" && <Invitations base={base} />}
      {tab === "roles" && <Roles base={base} />}
      {tab === "providers" && <Providers env={env} kind="social" />}
      {tab === "oauth" && <Providers env={env} kind="custom" />}
      {tab === "signin" && <SignIn env={env} />}
      {tab === "attributes" && <Attributes env={env} />}
      {tab === "federation" && <Federation env={env} />}
      {tab === "passwords" && <PasswordPolicy env={env} />}
      {tab === "recovery" && <Recovery env={env} />}
      {tab === "devices" && <Devices env={env} base={base} />}
      {tab === "apikeys" && <ApiKeys env={env} base={base} />}
      {tab === "brand" && <Brand env={env} />}
      {tab === "legal" && <Legal env={env} />}
      {tab === "mfa" && <Mfa env={env} base={base} />}
      {tab === "sessions" && <Sessions env={env} base={base} />}
      {tab === "protection" && <Protection env={env} base={base} />}
      {tab === "restrictions" && <Restrictions env={env} />}
      {tab === "domains" && <Domains env={env} />}
      {tab === "events" && <Events base={base} />}
      {tab === "transfer" && <Transfer env={env} base={base} />}
      {tab === "emails" && <EmailTemplates env={env} />}
    </Layout>
  );
}

const BRAND_ICONS = {
  github: <path d="M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729.084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.092 24 17.592 24 12.297c0-6.627-5.373-12-12-12" />,
  google: <path d="M12.48 10.92v3.28h7.84c-.24 1.84-.853 3.187-1.787 4.133-1.147 1.147-2.933 2.4-6.053 2.4-4.827 0-8.6-3.893-8.6-8.72s3.773-8.72 8.6-8.72c2.6 0 4.507 1.027 5.907 2.347l2.307-2.307C18.747 1.44 16.133 0 12.48 0 5.867 0 .307 5.387.307 12s5.56 12 12.173 12c3.573 0 6.267-1.173 8.373-3.36 2.16-2.16 2.84-5.213 2.84-7.667 0-.76-.053-1.467-.173-2.053H12.48z" />,
  microsoft: <path d="M1 1h10.5v10.5H1zM12.5 1H23v10.5H12.5zM1 12.5h10.5V23H1zM12.5 12.5H23V23H12.5z" />,
  discord: <path d="M20.317 4.37a19.791 19.791 0 0 0-4.885-1.515.074.074 0 0 0-.079.037c-.21.375-.444.864-.608 1.25a18.27 18.27 0 0 0-5.487 0 12.64 12.64 0 0 0-.617-1.25.077.077 0 0 0-.079-.037A19.736 19.736 0 0 0 3.677 4.37a.07.07 0 0 0-.032.027C.533 9.046-.32 13.58.099 18.057a.082.082 0 0 0 .031.057 19.9 19.9 0 0 0 5.993 3.03.078.078 0 0 0 .084-.028 14.09 14.09 0 0 0 1.226-1.994.076.076 0 0 0-.041-.106 13.107 13.107 0 0 1-1.872-.892.077.077 0 0 1-.008-.128 10.2 10.2 0 0 0 .372-.292.074.074 0 0 1 .077-.01c3.928 1.793 8.18 1.793 12.062 0a.074.074 0 0 1 .078.01c.12.098.246.198.373.292a.077.077 0 0 1-.006.127 12.299 12.299 0 0 1-1.873.892.077.077 0 0 0-.041.107c.36.698.772 1.362 1.225 1.993a.076.076 0 0 0 .084.028 19.839 19.839 0 0 0 6.002-3.03.077.077 0 0 0 .032-.054c.5-5.177-.838-9.674-3.549-13.66a.061.061 0 0 0-.031-.03zM8.02 15.33c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.956-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.956 2.418-2.157 2.418zm7.975 0c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.955-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.946 2.418-2.157 2.418z" />,
  gitlab: <path d="m23.6004 9.5927-.0337-.0862L20.3.9814a.851.851 0 0 0-.3362-.405.8748.8748 0 0 0-.9997.0539.8748.8748 0 0 0-.29.4399l-2.2055 6.748H7.5375l-2.2057-6.748a.8573.8573 0 0 0-.29-.4412.8748.8748 0 0 0-.9997-.0537.8585.8585 0 0 0-.3362.4049L.4332 9.5015l-.0325.0862a6.0657 6.0657 0 0 0 2.0119 7.0105l.0113.0087.03.0213 4.976 3.7264 2.462 1.8633 1.4995 1.1321a1.0085 1.0085 0 0 0 1.2197 0l1.4995-1.1321 2.4619-1.8633 5.006-3.7489.0125-.01a6.0682 6.0682 0 0 0 2.0094-7.003z" />,
  linkedin: <path d="M20.447 20.452h-3.554v-5.569c0-1.328-.027-3.037-1.852-3.037-1.853 0-2.136 1.445-2.136 2.939v5.667H9.351V9h3.414v1.561h.046c.477-.9 1.637-1.85 3.37-1.85 3.601 0 4.267 2.37 4.267 5.455v6.286zM5.337 7.433c-1.144 0-2.063-.926-2.063-2.065 0-1.138.92-2.063 2.063-2.063 1.14 0 2.064.925 2.064 2.063 0 1.139-.925 2.065-2.064 2.065zm1.782 13.019H3.555V9h3.564v11.452zM22.225 0H1.771C.792 0 0 .774 0 1.729v20.542C0 23.227.792 24 1.771 24h20.451C23.2 24 24 23.227 24 22.271V1.729C24 .774 23.2 0 22.222 0h.003z" />,
  slack: <path d="M5.042 15.165a2.528 2.528 0 0 1-2.52 2.523A2.528 2.528 0 0 1 0 15.165a2.527 2.527 0 0 1 2.522-2.52h2.52v2.52zM6.313 15.165a2.527 2.527 0 0 1 2.521-2.52 2.527 2.527 0 0 1 2.521 2.52v6.313A2.528 2.528 0 0 1 8.834 24a2.528 2.528 0 0 1-2.521-2.522v-6.313zM8.834 5.042a2.528 2.528 0 0 1-2.521-2.52A2.528 2.528 0 0 1 8.834 0a2.528 2.528 0 0 1 2.521 2.522v2.52H8.834zM8.834 6.313a2.528 2.528 0 0 1 2.521 2.521 2.528 2.528 0 0 1-2.521 2.521H2.522A2.528 2.528 0 0 1 0 8.834a2.528 2.528 0 0 1 2.522-2.521h6.312zM18.956 8.834a2.528 2.528 0 0 1 2.522-2.521A2.528 2.528 0 0 1 24 8.834a2.528 2.528 0 0 1-2.522 2.521h-2.522V8.834zM17.688 8.834a2.528 2.528 0 0 1-2.523 2.521 2.527 2.527 0 0 1-2.52-2.521V2.522A2.527 2.527 0 0 1 15.165 0a2.528 2.528 0 0 1 2.523 2.522v6.312zM15.165 18.956a2.528 2.528 0 0 1 2.523 2.522A2.528 2.528 0 0 1 15.165 24a2.527 2.527 0 0 1-2.52-2.522v-2.522h2.52zM15.165 17.688a2.527 2.527 0 0 1-2.52-2.523 2.526 2.526 0 0 1 2.52-2.52h6.313A2.527 2.527 0 0 1 24 15.165a2.528 2.528 0 0 1-2.522 2.523h-6.313z" />,
  facebook: <path d="M9.101 23.691v-7.98H6.627v-3.667h2.474v-1.58c0-4.085 1.848-5.978 5.858-5.978.401 0 .955.042 1.468.103a8.68 8.68 0 0 1 1.141.195v3.325a8.623 8.623 0 0 0-.653-.036 26.805 26.805 0 0 0-.733-.009c-.707 0-1.259.096-1.675.309a1.686 1.686 0 0 0-.679.622c-.258.42-.374.995-.374 1.752v1.297h3.919l-.386 2.103-.287 1.564h-3.246v8.245C19.396 23.238 24 18.179 24 12.044c0-6.627-5.373-12-12-12s-12 5.373-12 12c0 5.628 3.874 10.35 9.101 11.647Z" />,
  twitch: <path d="M11.571 4.714h1.715v5.143H11.57zm4.715 0H18v5.143h-1.714zM6 0L1.714 4.286v15.428h5.143V24l4.286-4.286h3.428L22.286 12V0zm14.571 11.143l-3.428 3.428h-3.429l-3 3v-3H6.857V1.714h13.714Z" />,
  apple: <path d="M12.152 6.896c-.948 0-2.415-1.078-3.96-1.04-2.04.027-3.91 1.183-4.961 3.014-2.117 3.675-.546 9.103 1.519 12.09 1.013 1.454 2.208 3.09 3.792 3.039 1.52-.065 2.09-.987 3.935-.987 1.831 0 2.35.987 3.96.948 1.637-.026 2.676-1.48 3.676-2.948 1.156-1.688 1.636-3.325 1.662-3.415-.039-.013-3.182-1.221-3.22-4.857-.026-3.04 2.48-4.494 2.597-4.559-1.429-2.09-3.623-2.324-4.39-2.376-2-.156-3.675 1.09-4.61 1.09zM15.53 3.83c.843-1.012 1.4-2.427 1.245-3.83-1.207.052-2.662.805-3.532 1.818-.78.896-1.454 2.338-1.273 3.714 1.338.104 2.715-.688 3.559-1.701" />,
};

function BrandIcon({ name, size = 28 }) {
  return BRAND_ICONS[name] ? <svg viewBox="0 0 24 24" width={size} height={size} fill="currentColor" aria-hidden>{BRAND_ICONS[name]}</svg> : <Icon name="keys" size={size - 4} />;
}

/** Sign-in providers for an environment. `social` is a grid of the providers Pawabase ships; `custom` lists your own OAuth servers. */
function Providers({ env, kind }) {
  const envState = useApi(envPath(env));
  const [editing, setEditing] = useState(null);
  const [run, busy] = useAction();
  const auth = { ...AUTH_DEFAULTS, ...(envState.data?.auth || {}) };
  const providers = auth.providers || {};
  const save = async (next) => {
    if (await run(() => patch(envPath(env), { auth: { ...auth, providers: next } }), "Saved")) { envState.reload(); setEditing(null); return true; }
    return false;
  };
  const customNames = Object.keys(providers).filter((name) => !KNOWN_PROVIDERS.includes(name));
  const configured = (name) => providerReady(name, providers[name]);
  return (
    <>
      <Loading state={envState}>
        {() => kind === "social" ? (
          <div className="provider-grid grid grid-cols-[repeat(auto-fill,_minmax(180px,_1fr))] gap-3">
            {KNOWN_PROVIDERS.map((name) => (
              <button key={name} type="button" className="provider-tile grid justify-items-center gap-2.5 p-[26px_16px_20px] [border:1px_solid_var(--line)] rounded-sm bg-surface text-text font-inherit cursor-pointer text-center [&:hover]:border-faint [&:hover]:bg-sunken [&:hover_.provider-icon]:bg-surface" onClick={() => setEditing({ name })}>
                <span className="provider-icon grid place-items-center w-14 h-14 rounded-sm bg-sunken text-text"><BrandIcon name={name} /></span>
                <b>{providerLabel(name)}</b>
                {providers[name] ? (providers[name].enabled === false ? <Badge>disabled</Badge> : configured(name) ? <Badge tone="green">enabled</Badge> : <Badge tone="yellow">needs credentials</Badge>) : <span className="faint text-faint small text-ui-sm">Not set up</span>}
              </button>
            ))}
          </div>
        ) : (
          <Card bleed icon="enter" flush title="OAuth servers" actions={<Button variant="primary" size="sm" onClick={() => setEditing({ name: "", isNew: true })}><Icon name="plus" size={14} /> Add OAuth server</Button>}>
            <Table
              rows={customNames.map((name) => ({ name, ...providers[name] }))}
              onRowClick={(row) => setEditing({ name: row.name })}
              empty="No OAuth servers. Add one with its authorize, token and userinfo endpoints."
              columns={[
                { label: "Name", render: (row) => <b>{row.name}</b> },
                { label: "Authorize endpoint", render: (row) => <code>{row.authorize_endpoint || "—"}</code> },
                { label: "State", render: (row) => (row.enabled === false ? <Badge>disabled</Badge> : <Badge tone="green">enabled</Badge>) },
              ]}
            />
          </Card>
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
  const set = (patchValues) => setDraft((d) => ({ ...d, ...patchValues }));
  const key = isNew ? label.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "-") : name;
  const nameTaken = isNew && taken.includes(key);
  const needsEndpoints = !shipped;
  const isApple = name === "apple";
  const callback = `${(gatewayUrl || "").replace(/\/$/, "")}/auth/v1/callback/${env}/${key || name}`;
  const complete = key && !nameTaken && draft.client_id && (!isApple || (draft.team_id && draft.key_id && draft.private_key)) && (!needsEndpoints || (draft.authorize_endpoint && draft.token_endpoint && draft.userinfo_endpoint));
  return (
    <Modal title={isNew ? "Add OAuth server" : shipped ? `${providerLabel(name)} sign-in` : name} onClose={onClose} footer={<>
      {!isNew && value && <Button variant="danger" disabled={busy} onClick={() => confirm(`Remove ${name}?`) && onRemove(name)}>Remove</Button>}
      <span className="grow flex-1 min-w-0" />
      <Button variant="primary" disabled={busy || !complete} onClick={() => onSave(key, draft)}>Save</Button>
    </>}>
      {shipped && <div className="provider-head flex items-center gap-3.5 [&_p]:m-0 [&_p]:text-ui"><span className="provider-icon grid place-items-center w-14 h-14 rounded-sm bg-sunken text-text"><BrandIcon name={name} /></span><p className="muted text-muted">Reference credentials as <code>secret://NAME</code> rather than pasting them here.</p></div>}
      {isNew && <Field label="Name" hint="Used in the sign-in address, like /auth/v1/authorize/{environment}/name."><input autoFocus value={label} onChange={(e) => setLabel(e.target.value)} placeholder="acme-sso" />{nameTaken && <span className="error-text text-danger text-ui-sm font-medium">That name is taken.</span>}</Field>}
      <Switch checked={draft.enabled !== false} onChange={(v) => set({ enabled: v })} label="Enabled" hint="Off hides the provider without losing its settings." />
      <div className="grid grid gap-3.5 grid-cols-[repeat(auto-fill,_minmax(220px,_1fr))] [&.wide]:grid-cols-[repeat(auto-fill,_minmax(320px,_1fr))] [&.two]:grid-cols-2 [&.three]:grid-cols-3 max-wide:[&.three.insights]:grid-cols-2 max-navigation:[&.two]:grid-cols-1 max-navigation:[&.three]:grid-cols-1 max-navigation:[&.three.insights]:grid-cols-1 [&:has(>_.tile)]:grid [&:has(>_.tile)]:grid-cols-[repeat(auto-fit,_minmax(160px,_1fr))] [&:has(>_.tile)]:gap-0 [&:has(>_.tile)]:[border:1px_solid_var(--line)] [&:has(>_.tile)]:rounded-sm [&:has(>_.tile)]:overflow-hidden [&:has(>_.tile)]:mb-4 [&:has(>_.stat-tile)]:grid [&:has(>_.stat-tile)]:grid-cols-[repeat(auto-fit,_minmax(160px,_1fr))] [&:has(>_.stat-tile)]:gap-0 [&:has(>_.stat-tile)]:[border:1px_solid_var(--line)] [&:has(>_.stat-tile)]:rounded-sm [&:has(>_.stat-tile)]:overflow-hidden [&:has(>_.stat-tile)]:mb-4 two">
        <Field label={isApple ? "Services ID" : "Client ID"}><input value={draft.client_id || ""} onChange={(e) => set({ client_id: e.target.value })} placeholder={isApple ? "com.example.app.web" : ""} /></Field>
        {!isApple && <Field label="Client secret"><input value={draft.client_secret || ""} onChange={(e) => set({ client_secret: e.target.value })} placeholder="secret://CLIENT_SECRET" /></Field>}
        {isApple && <Field label="Team ID" hint="From your Apple developer account."><input value={draft.team_id || ""} onChange={(e) => set({ team_id: e.target.value })} /></Field>}
        {isApple && <Field label="Key ID" hint="The key you made for Sign in with Apple."><input value={draft.key_id || ""} onChange={(e) => set({ key_id: e.target.value })} /></Field>}
      </div>
      {isApple && <Field label="Private key" hint="The contents of the .p8 file. Keep it in Secrets and name it here."><input value={draft.private_key || ""} onChange={(e) => set({ private_key: e.target.value })} placeholder="secret://APPLE_PRIVATE_KEY" /></Field>}
      {name === "gitlab" && <Field label="GitLab address" optional hint="Leave empty for gitlab.com. For your own server, its address."><input value={draft.base_url || ""} onChange={(e) => set({ base_url: e.target.value })} placeholder="https://gitlab.example.com" /></Field>}
      {shipped && gatewayUrl && <Field label="Redirect address" hint={isApple ? "Register this with Apple as a return URL. Apple needs an https address on a domain you have verified." : "Register this with the provider as the redirect or callback address."}><input readOnly value={callback} onFocus={(e) => e.target.select()} className="mono font-mono text-ui-sm" /></Field>}
      {needsEndpoints && (
        <>
          <Field label="Authorize endpoint"><input value={draft.authorize_endpoint || ""} onChange={(e) => set({ authorize_endpoint: e.target.value })} placeholder="https://idp.example.com/oauth/authorize" /></Field>
          <Field label="Token endpoint"><input value={draft.token_endpoint || ""} onChange={(e) => set({ token_endpoint: e.target.value })} placeholder="https://idp.example.com/oauth/token" /></Field>
          <Field label="Userinfo endpoint"><input value={draft.userinfo_endpoint || ""} onChange={(e) => set({ userinfo_endpoint: e.target.value })} placeholder="https://idp.example.com/oauth/userinfo" /></Field>
        </>
      )}
      <Field label="Scopes"><TagInput value={draft.scopes || []} onChange={(v) => set({ scopes: v })} placeholder="openid" /></Field>
    </Modal>
  );
}

const USER_FILTERS = [["", "All"], ["unverified", "Unverified"], ["disabled", "Disabled"], ["locked", "Locked"], ["mfa", "MFA on"], ["no_mfa", "MFA off"]];
const USER_PAGE = 50;

function UserStatus({ u }) {
  return (
    <span className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5 wrap" style={{ gap: 6 }}>
      {u.disabled ? <Badge tone="red">disabled</Badge> : u.locked_until && new Date(u.locked_until) > new Date() ? <Badge tone="yellow">locked</Badge> : <Badge tone="green">active</Badge>}
      {u.is_anonymous ? <Badge>guest</Badge> : !u.email_verified && <Badge tone="yellow">unverified</Badge>}
      {u.mfa_enabled && <Badge tone="blue">MFA</Badge>}
    </span>
  );
}

function UserList({ base }) {
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(0);
  const users = useApi(`${base}/users`, { ...AUTH, params: { search, status, limit: USER_PAGE, offset: page * USER_PAGE } });
  const [selected, setSelected] = useState(null);
  const [creating, setCreating] = useState(false);
  const total = users.data?.total ?? 0;
  const from = total ? page * USER_PAGE + 1 : 0;
  const to = Math.min(total, (page + 1) * USER_PAGE);
  return (
    <div className="stack flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5 lg">
      <div className="user-bar flex items-center gap-3 flex-wrap">
        <div className="subnav-search flex items-center gap-2 m-[12px_12px_4px] p-[0_10px] [border:1px_solid_var(--line-2)] rounded-sm bg-transparent text-faint [&_input]:flex-1 [&_input]:min-w-0 [&_input]:border-0 [&_input]:outline-none [&_input]:shadow-none [&_input]:bg-transparent [&_input]:p-[8px_0] [&_input]:text-ui [&:focus-within]:border-brand h-control user-search m-0 min-w-[280px]">
          <Icon name="search" size={14} />
          <input placeholder="Search by email, name or username" value={search} onChange={(e) => { setSearch(e.target.value); setPage(0); }} aria-label="Search users" />
        </div>
        <Segmented options={USER_FILTERS} value={status} onChange={(v) => { setStatus(v); setPage(0); }} />
        <span className="grow flex-1 min-w-0" />
        <Button variant="primary" size="sm" onClick={() => setCreating(true)}><Icon name="plus" size={14} /> New user</Button>
      </div>
      <Card bleed flush>
        <Loading state={users} empty="No users match.">
          {(data) => (
            <>
              <Table
                rows={data.data}
                onRowClick={setSelected}
                empty={search || status ? "No users match." : "No users yet. They appear here when someone signs up, or you create one."}
                columns={[
                  { label: "User", render: (u) => <span className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 12 }}><Avatar text={u.name || u.email || "Guest"} /><span className="stack flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5 sm" style={{ gap: 0 }}><b>{u.name || u.email || "Guest"}</b>{u.name && <span className="muted text-muted small text-ui-sm">{u.email}</span>}</span></span> },
                  { label: "Roles", render: (u) => <div className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5 wrap" style={{ gap: 4 }}>{(u.roles || []).length ? u.roles.map((r) => <Badge key={r}>{r}</Badge>) : <span className="faint text-faint">—</span>}</div> },
                  { label: "Status", render: (u) => <UserStatus u={u} /> },
                  { label: "Sign-in", render: (u) => <span className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 6 }}>{(u.identities || []).map((i) => <Badge key={i.id}>{i.provider}</Badge>)}{u.has_password !== false && <Badge>password</Badge>}</span> },
                  { label: "Last sign-in", render: (u) => (u.last_sign_in_at ? when(u.last_sign_in_at) : <span className="faint text-faint">never</span>) },
                  { label: "Joined", render: (u) => when(u.created_at) },
                ]}
              />
              {total > USER_PAGE && (
                <div className="pager flex items-center justify-between p-[0_var(--gutter)] [border-top:1px_solid_var(--line)] gap-3 min-h-12 text-muted text-ui-sm">
                  <span className="muted text-muted small text-ui-sm">{from}–{to} of {total}</span>
                  <span className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5"><Button size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</Button><Button size="sm" disabled={to >= total} onClick={() => setPage(page + 1)}>Next</Button></span>
                </div>
              )}
            </>
          )}
        </Loading>
      </Card>
      {selected && <UserDetail base={base} id={selected.id} onClose={() => { setSelected(null); users.reload(); }} />}
      {creating && <NewUser base={base} onClose={() => setCreating(false)} onCreated={() => { setCreating(false); users.reload(); }} />}
    </div>
  );
}

const USER_TABS = [{ value: "profile", label: "Profile" }, { value: "security", label: "Security" }, { value: "access", label: "Access" }, { value: "orgs", label: "Organizations" }, { value: "activity", label: "Activity" }];

function UserDetail({ base, id, onClose }) {
  const user = useApi(`${base}/users/${id}`, AUTH);
  const history = useApi(`${base}/users/${id}/history`, AUTH);
  const [tab, setTab] = useState("profile");
  const [run, busy] = useAction();
  const act = async (fn, label) => { if (await run(fn, label)) user.reload(); };
  const u = user.data;
  const locked = u?.locked_until && new Date(u.locked_until) > new Date();
  return (
    <Sheet
      title={u ? (u.name || u.email || "Guest") : "User"}
      subtitle={u?.name ? u.email : undefined}
      icon="users"
      tabs={USER_TABS}
      tabsPlacement="top"
      tab={tab}
      onTab={setTab}
      onClose={onClose}
      footer={<Button onClick={onClose}>Done</Button>}
    >
      <Loading state={user}>
        {() => (
          <>
            {tab === "profile" && <UserProfile base={base} id={id} u={u} act={act} busy={busy} />}
            {tab === "security" && (
              <>
                <Section title="Account" description={<><UserStatus u={u} /></>} icon="settings">
                  <div className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5 wrap">
                    <Button disabled={busy} onClick={() => act(() => patch(`${base}/users/${id}`, { disabled: !u.disabled }, AUTH), u.disabled ? "Enabled" : "Disabled")}>{u.disabled ? "Enable account" : "Disable account"}</Button>
                    {locked && <Button disabled={busy} onClick={() => act(() => patch(`${base}/users/${id}`, { unlock: true }, AUTH), "Unlocked")}>Unlock</Button>}
                    {!u.email_verified && <Button disabled={busy} onClick={() => act(() => patch(`${base}/users/${id}`, { email_verified: true }, AUTH), "Marked verified")}>Mark email verified</Button>}
                  </div>
                  {locked && <p className="hint text-xs font-book text-muted leading-[1.45]" style={{ margin: "10px 0 0" }}>Locked until {when(u.locked_until)} after repeated failed sign-ins.</p>}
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
            {tab === "activity" && (
              <Loading state={history} empty="No activity.">
                {(h) => <Table rows={h.data} empty="No activity." columns={[{ label: "When", render: (e) => when(e.created_at) }, { label: "Event", key: "kind" }, { label: "Method", key: "method" }, { label: "Result", render: (e) => <Badge tone={e.success ? "green" : "red"}>{e.success ? "ok" : e.reason || "failed"}</Badge> }, { label: "IP", render: (e) => <code>{e.ip || "—"}</code> }]} />}
              </Loading>
            )}
          </>
        )}
      </Loading>
    </Sheet>
  );
}

function SetPassword({ busy, onSet }) {
  const [value, setValue] = useState("");
  return (
    <div className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">
      <input type="password" value={value} onChange={(e) => setValue(e.target.value)} placeholder="New password" autoComplete="new-password" aria-label="New password" />
      <Button disabled={busy || !value} onClick={() => { onSet(value); setValue(""); }}>Set password</Button>
    </div>
  );
}

function UserProfile({ base, id, u, act, busy }) {
  const [name, setName] = useState(u.name || "");
  const [meta, setMeta] = useState({ user: u.user_metadata || {}, app: u.app_metadata || {} });
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  return (
    <>
      <Section title="Profile" description={<>{u.email}{u.email_verified ? " · verified" : " · not verified"}</>} icon="settings">
        <div className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Name" aria-label="Name" />
          <Button disabled={busy || name === (u.name || "")} onClick={() => act(() => patch(`${base}/users/${id}`, { name }, AUTH), "Saved")}>Save name</Button>
        </div>
        <dl className="kv grid grid-cols-[160px_minmax(0,_1fr)] gap-0 text-ui [&_dt]:text-muted [&_dd]:m-0 [&_dd]:min-w-0 [&_dd]:wrap-anywhere [border-top:1px_solid_var(--line)] [&_dt]:p-[10px_0] [&_dt]:[border-bottom:1px_solid_var(--line)] [&_dd]:p-[10px_0] [&_dd]:[border-bottom:1px_solid_var(--line)]" style={{ marginTop: 14 }}>
          <dt>Username</dt><dd>{u.username}</dd>
          <dt>Joined</dt><dd>{when(u.created_at)}</dd>
          <dt>Last sign-in</dt><dd>{u.last_sign_in_at ? `${when(u.last_sign_in_at)}${u.last_sign_in_ip ? ` from ${u.last_sign_in_ip}` : ""}` : "never"}</dd>
          <dt>Linked accounts</dt><dd>{(u.identities || []).length ? <span className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5 wrap" style={{ gap: 6 }}>{u.identities.map((i) => <Badge key={i.id}>{i.provider}</Badge>)}</span> : "none"}</dd>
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
    <div className="stack flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5" style={{ gap: 14 }}>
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
      <Field label="Password" hint="Leave empty to have the user set one through a recovery link."><input type="password" value={data.password} onChange={(e) => setData({ ...data, password: e.target.value })} /></Field>
    </Modal>
  );
}

function Roles({ base }) {
  const roles = useApi(`${base}/roles`, AUTH);
  const resources = useApi(`${base}/resources`, { params: { limit: 500 } });
  const [editing, setEditing] = useState(null);
  const [run, busy] = useAction();
  return (
    <Card bleed icon="policies" flush title="Roles" actions={<Button size="sm" variant="primary" onClick={() => setEditing({ isNew: true, name: "", description: "", permissions: [] })}>New role</Button>}>
      <Loading state={roles} empty="No roles yet.">
        {(data) => <Table rows={data.data} onRowClick={(r) => setEditing({ ...r, permissions: r.permissions || [] })} columns={[
          { label: "Role", render: (r) => <b>{r.name}</b> }, { label: "Description", key: "description" },
          { label: "Permissions", render: (r) => <div className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5 wrap">{(r.permissions || []).map((p) => <Badge key={p}>{p}</Badge>)}</div> },
          { label: "Members", key: "members" },
        ]} />}
      </Loading>
      {editing && (
        <Modal title={editing.isNew ? "New role" : editing.name} onClose={() => setEditing(null)} footer={<>
          {!editing.isNew && <Button variant="danger" onClick={async () => { if (await run(() => del(`${base}/roles/${editing.name}`, AUTH), "Deleted")) { setEditing(null); roles.reload(); } }}>Delete</Button>}
          <span className="grow flex-1 min-w-0" />
          <Button variant="primary" disabled={busy || !editing.name} onClick={async () => {
            const body = { name: editing.name, description: editing.description || "", permissions: editing.permissions };
            if (await run(() => put(`${base}/roles`, body, AUTH), "Saved")) { setEditing(null); roles.reload(); }
          }}>Save</Button>
        </>}>
          <Field label="Name"><input value={editing.name} disabled={!editing.isNew} onChange={(e) => setEditing({ ...editing, name: e.target.value })} placeholder="editor" /></Field>
          <Field label="Description"><input value={editing.description || ""} onChange={(e) => setEditing({ ...editing, description: e.target.value })} /></Field>
          <Field label="Permissions" hint="Click to allow. * grants everything.">
            <PermissionPicker value={editing.permissions} onChange={(permissions) => setEditing({ ...editing, permissions })} known={roles.data?.permissions || []} resources={(resources.data?.data || []).map((r) => r.name)} />
          </Field>
        </Modal>
      )}
    </Card>
  );
}

const ORG_ROLES = ["owner", "admin", "member", "viewer"];
const slugify = (text) => text.toLowerCase().trim().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 63);

function Orgs({ base }) {
  const orgs = useApi(`${base}/orgs`, AUTH);
  const [selected, setSelected] = useState(null);
  const [creating, setCreating] = useState(false);
  return (
    <div className="stack flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5 lg">
      <Card bleed icon="org" flush title="Organizations" actions={<Button variant="primary" size="sm" onClick={() => setCreating(true)}><Icon name="plus" size={14} /> New organization</Button>}>
        <Loading state={orgs} empty="No organizations yet. Create one here, or users create them through /auth/v1/orgs.">
          {(data) => <Table rows={data.data} onRowClick={(o) => setSelected(o.slug)} empty="No organizations yet. Create one here, or users create them through /auth/v1/orgs." columns={[{ label: "Name", render: (o) => <b>{o.name}</b> }, { label: "Slug", render: (o) => <code>{o.slug}</code> }, { label: "Members", key: "members" }, { label: "Created", render: (o) => when(o.created_at) }]} />}
        </Loading>
      </Card>
      {selected && <OrgDetail base={base} slug={selected} onClose={() => { setSelected(null); orgs.reload(); }} />}
      {creating && <NewOrg base={base} onClose={() => setCreating(false)} onCreated={(slug) => { setCreating(false); orgs.reload(); setSelected(slug); }} />}
    </div>
  );
}

function NewOrg({ base, onClose, onCreated }) {
  const [data, setData] = useState({ name: "", slug: "", owner_email: "" });
  const [touched, setTouched] = useState(false);
  const [run, busy] = useAction();
  const slug = touched ? data.slug : slugify(data.name);
  const valid = data.name.trim() && /^[a-z0-9][a-z0-9-]{1,62}$/.test(slug);
  return (
    <Modal title="New organization" onClose={onClose} footer={<Button variant="primary" disabled={busy || !valid} onClick={async () => {
      const made = await run(() => post(`${base}/orgs`, { name: data.name.trim(), slug, owner_email: data.owner_email.trim() || null }, AUTH), "Organization created");
      if (made) onCreated(slug);
    }}>Create organization</Button>}>
      <Field label="Name"><input autoFocus value={data.name} onChange={(e) => setData({ ...data, name: e.target.value })} placeholder="Acme Inc" /></Field>
      <Field label="Slug" hint="Lowercase letters, digits and hyphens. It appears in URLs and in the organization claim of a session.">
        <input value={slug} onChange={(e) => { setTouched(true); setData({ ...data, slug: slugify(e.target.value) }); }} placeholder="acme-inc" />
      </Field>
      <Field label="Owner's email" optional hint="An existing user to make the owner. Without one the organization starts with no members.">
        <input type="email" value={data.owner_email} onChange={(e) => setData({ ...data, owner_email: e.target.value })} placeholder="ada@example.com" />
      </Field>
    </Modal>
  );
}

function OrgDetail({ base, slug, onClose }) {
  const org = useApi(`${base}/orgs/${slug}`, AUTH);
  const [name, setName] = useState(null);
  const [add, setAdd] = useState({ email: "", role: "member" });
  const [inviting, setInviting] = useState(false);
  const [run, busy] = useAction();
  const o = org.data;
  const act = async (fn, label) => { if (await run(fn, label)) org.reload(); };
  return (
    <Modal title={o?.name || slug} onClose={onClose} footer={<Button onClick={onClose}>Done</Button>}>
      <Loading state={org}>
        {() => (
          <>
            <Section title="Details" description={<>The slug <code>{slug}</code> cannot change.</>} icon="secrets">
              <div className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">
                <input value={name ?? o.name} onChange={(e) => setName(e.target.value)} aria-label="Organization name" />
                <Button variant="primary" disabled={busy || name === null || !name.trim() || name === o.name} onClick={() => act(async () => { await patch(`${base}/orgs/${slug}`, { name: name.trim() }, AUTH); setName(null); }, "Renamed")}>Rename</Button>
              </div>
            </Section>
            <Section title="Members" description={<>Owners and admins manage the organization from the application. Here an operator can change roles directly.</>} icon="users" actions={<Button size="sm" onClick={() => setInviting(true)}>Invite by email</Button>}>
              <Table
                rows={o.members}
                empty="No members yet."
                columns={[
                  { label: "Email", render: (m) => <b>{m.email}</b> },
                  { label: "Role", render: (m) => <select value={m.role} disabled={busy} onChange={(e) => act(() => patch(`${base}/orgs/${slug}/members/${m.user_id}`, { role: e.target.value }, AUTH), "Role changed")} style={{ width: 130 }}>{ORG_ROLES.map((r) => <option key={r}>{r}</option>)}</select> },
                  { label: "", render: (m) => <Button size="sm" variant="danger" disabled={busy} onClick={async () => { if (confirm(`Remove ${m.email} from ${o.name}?`)) await act(() => del(`${base}/orgs/${slug}/members/${m.user_id}`, AUTH), "Removed"); }}>Remove</Button> },
                ]}
              />
              <div className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ marginTop: 12 }}>
                <Button onClick={() => setInviting(true)}>Invite by email</Button>
                <input type="email" value={add.email} onChange={(e) => setAdd({ ...add, email: e.target.value })} placeholder="Existing user's email" aria-label="Email to add" />
                <select value={add.role} onChange={(e) => setAdd({ ...add, role: e.target.value })} style={{ width: 130 }}>{ORG_ROLES.map((r) => <option key={r}>{r}</option>)}</select>
                <Button variant="primary" disabled={busy || !add.email.trim()} onClick={() => act(async () => { await post(`${base}/orgs/${slug}/members`, { email: add.email.trim(), role: add.role }, AUTH); setAdd({ email: "", role: "member" }); }, "Member added")}>Add member</Button>
              </div>
            </Section>
            {o.teams?.length > 0 && (
              <Section title="Teams" icon="team">
                <div className="row flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5 wrap">{o.teams.map((t) => <Badge key={t.slug}>{t.name}</Badge>)}</div>
              </Section>
            )}
            <Section title="Delete organization" description={<>Removes its memberships, teams and invitations for good. The users stay.</>} icon="trash">
              <Button variant="danger" disabled={busy} onClick={async () => { if (confirm(`Delete ${o.name}? This cannot be undone.`) && await run(() => del(`${base}/orgs/${slug}`, AUTH), "Organization deleted")) onClose(); }}>Delete organization</Button>
            </Section>
          </>
        )}
      </Loading>
      {inviting && <InviteSheet base={base} org={slug} onClose={() => setInviting(false)} onSent={() => {}} />}
    </Modal>
  );
}

function Events({ base }) {
  const [failed, setFailed] = useState(false);
  const events = useApi(`${base}/events`, { ...AUTH, params: { failed: failed ? "true" : "" } });
  return (
    <Card bleed icon="enter" flush title="Sign-in activity" actions={<label className="check [label&]:flex [label&]:items-center [label&]:gap-2 [label&]:text-text [label&]:text-ui"><input type="checkbox" checked={failed} onChange={(e) => setFailed(e.target.checked)} /> failures only</label>}>
      <Loading state={events} empty="No activity yet.">
        {(data) => <Table rows={data.data} columns={[{ label: "When", render: (e) => when(e.created_at) }, { label: "Event", key: "kind" }, { label: "Email", key: "email" }, { label: "Result", render: (e) => <Badge tone={e.success ? "green" : "red"}>{e.success ? "ok" : e.reason || "failed"}</Badge> }, { label: "IP", key: "ip" }]} />}
      </Loading>
    </Card>
  );
}

const KNOWN_PROVIDERS = ["google", "github", "discord", "microsoft", "gitlab", "linkedin", "slack", "facebook", "twitch", "apple"];
const PROVIDER_LABELS = { github: "GitHub", gitlab: "GitLab", linkedin: "LinkedIn" };
const providerLabel = (name) => PROVIDER_LABELS[name] || name[0].toUpperCase() + name.slice(1);
/** What a provider needs before it can be offered: Apple signs its own secret from a key, so it needs a team and a key. */
const providerReady = (name, conf) => Boolean(conf?.client_id) && (name !== "apple" || Boolean(conf.team_id && conf.key_id && conf.private_key));
