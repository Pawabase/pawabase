import { useRef, useState } from "react";
import { Alert, Badge, Button, Card, Field, JsonInput, Loading, Modal, Section, Select, Sheet, Switch, Table, copyToClipboard, useAction } from "@/shared/components/ui";
import { envPath, patch, post, useApi } from "@/app/core/api";
import { connectionNow } from "@/app/core/host";
import { AUTH, SettingsColumn, duration, useAuthConfig } from "@/features/users/auth/shared";

const SOURCES = [
  ["user.id", "User ID"], ["user.email", "Email address"], ["user.name", "Full name"],
  ["user.email_verified", "Email verified"], ["user.avatar_url", "Avatar URL"],
  ["organization.slug", "Active organization"], ["membership.role", "Organization role"],
  ["roles", "Assigned roles"], ["permissions", "Granted permissions"], ["session.aal", "MFA assurance"],
  ["user.app_metadata.plan", "Account plan (admin data)"],
];
const sourceClaim = (name, source, required = false) => ({ name, kind: "source", source, required, fallback: null, value: null });
const PRESETS = [
  { name: "backend", title: "Custom backend", description: "Send identity and access to your own API.", claims: [sourceClaim("user_id", "user.id", true), sourceClaim("email", "user.email"), sourceClaim("roles", "roles")] },
  { name: "workspace", title: "Organization service", description: "Carry verified workspace membership to another service.", require_org: true, claims: [sourceClaim("user_id", "user.id", true), sourceClaim("organization", "organization.slug", true), sourceClaim("role", "membership.role", true)] },
  { name: "analytics", title: "Analytics service", description: "Identify people and their account plan.", claims: [sourceClaim("user_id", "user.id", true), sourceClaim("name", "user.name"), sourceClaim("plan", "user.app_metadata.plan")] },
  { name: "custom", title: "Start from scratch", description: "Choose exactly which claims a service receives.", claims: [] },
];
const RESERVED = new Set(["sub", "iss", "aud", "iat", "exp", "nbf", "jti", "sid", "env", "typ", "profile", "aal"]);
const blank = (preset) => ({ name: preset.name === "custom" ? "" : preset.name, description: "", audience: "", ttl: 300, enabled: true, require_org: false, require_mfa: false, ...structuredClone(preset), claims: structuredClone(preset.claims) });
const wire = (p) => Object.fromEntries(["name", "description", "audience", "ttl", "enabled", "require_org", "require_mfa", "claims"].map((k) => [k, p[k]]));

function problems(profile, profiles, original) {
  const result = [];
  if (!/^[a-z][a-z0-9-]{0,62}$/.test(profile.name)) result.push("Use a name starting with a letter, followed by lowercase letters, numbers or hyphens.");
  if (profiles.some((p) => p.name === profile.name && p.name !== original)) result.push("A profile already uses this name.");
  if (!profile.audience.trim() || profile.audience !== profile.audience.trim() || profile.audience.length > 255) result.push("Enter the audience expected by the receiving service (up to 255 characters).");
  if (!Number.isInteger(profile.ttl) || profile.ttl < 30 || profile.ttl > 3600) result.push("Lifetime must be between 30 and 3,600 seconds.");
  const names = new Set();
  for (const c of profile.claims) {
    if (!/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(c.name) || RESERVED.has(c.name) || names.has(c.name)) result.push("Each claim needs a unique name. Pawabase's built-in claim names are reserved.");
    names.add(c.name);
    if (c.kind === "source" && !SOURCES.some(([s]) => s === c.source) && !/^user\.app_metadata\.[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$/.test(c.source)) result.push("Choose a source or enter a valid admin data field path.");
  }
  return [...new Set(result)];
}

export default function TokenProfiles({ env, base }) {
  const config = useAuthConfig(env);
  const profiles = config.value.token_profiles || [];
  const [editor, setEditor] = useState(null);
  const [removing, setRemoving] = useState(null);
  const [run, busy] = useAction();
  const save = async (profile, original) => {
    const next = original ? profiles.map((p) => p.name === original ? profile : p) : [...profiles, profile];
    if (await run(() => patch(envPath(env, "/settings"), { auth: { token_profiles: next } }), "Token profile saved")) {
      config.state.reload(); setEditor(null);
    }
  };
  const remove = async () => {
    if (await run(() => patch(envPath(env, "/settings"), { auth: { token_profiles: profiles.filter((p) => p.name !== removing.name) } }), "Token profile removed")) {
      config.state.reload(); setRemoving(null);
    }
  };
  return <SettingsColumn>
    <Loading state={config.state}>{() => <>
      <Card className="gap-4" title="Connect another service" icon="external" description="Issue short-lived signed tokens with exactly the claims another service needs. Your users keep their existing Pawabase sign-in.">
        <div className="flex flex-col gap-3">
          {PRESETS.map((p) => <div key={p.name} className="flex flex-col items-start gap-4 rounded-sm border border-[var(--color-line)] p-5 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex min-w-0 flex-col gap-1.5"><b>{p.title}</b><p className="text-muted text-ui-sm m-0">{p.description}</p></div>
            <Button size="sm" disabled={busy || profiles.length >= 50} onClick={() => setEditor({ profile: blank(p) })}>Use this setup</Button>
          </div>)}
        </div>
      </Card>
      <Card className="gap-4" title="Token profiles" icon="keys" actions={<span className="text-muted text-ui-sm">{profiles.length} / 50 profiles</span>}>
        <div className="overflow-hidden rounded-sm border border-[var(--color-line)]">
        <Table rows={profiles} empty="No token profiles yet. Choose a setup above to connect your first service." columns={[
          { label: "Profile", render: (p) => <div><b>{p.name}</b>{p.description && <div className="text-muted text-ui-sm">{p.description}</div>}</div> },
          { label: "Audience", render: (p) => <code>{p.audience}</code> },
          { label: "Lifetime", render: (p) => duration(p.ttl) },
          { label: "Status", render: (p) => <Badge tone={p.enabled ? "green" : undefined}>{p.enabled ? "Enabled" : "Disabled"}</Badge> },
          { label: "", render: (p) => <div className="flex gap-2">
            <Button size="sm" disabled={busy} onClick={() => setEditor({ profile: structuredClone(p), original: p.name })}>Edit</Button>
            <Button size="sm" disabled={busy || profiles.length >= 50} onClick={() => setEditor({ profile: { ...structuredClone(p), name: "" } })}>Duplicate</Button>
            <Button size="sm" disabled={busy} onClick={() => setRemoving(p)}>Delete</Button>
          </div> },
        ]} />
        </div>
      </Card>
      <p className="text-muted text-ui-sm m-0">Disabling or deleting a profile stops new tokens. Tokens already issued remain valid until they expire.</p>
    </>}</Loading>
    {editor && <ProfileEditor key={editor.original || "new"} {...editor} profiles={profiles} base={base} env={env} busy={busy} onSave={save} onClose={() => setEditor(null)} />}
    {removing && <Modal title={`Delete ${removing.name}?`} onClose={() => !busy && setRemoving(null)} footer={<><Button disabled={busy} onClick={() => setRemoving(null)}>Cancel</Button><Button disabled={busy} onClick={remove}>Delete profile</Button></>}><p>Apps requesting this profile will no longer receive new tokens. Existing tokens expire normally.</p></Modal>}
  </SettingsColumn>;
}

function ProfileEditor({ profile: initial, original, profiles, base, env, busy, onSave, onClose }) {
  const [profile, setProfile] = useState(() => wire(initial));
  const revision = useRef(0);
  const [tab, setTab] = useState("settings");
  const [userId, setUserId] = useState("");
  const [search, setSearch] = useState("");
  const [org, setOrg] = useState("");
  const [preview, setPreview] = useState(null);
  const [previewError, setPreviewError] = useState("");
  const [previewBusy, setPreviewBusy] = useState(false);
  const users = useApi(`${base}/users`, { ...AUTH, params: { search, limit: 30 } });
  const orgs = useApi(userId ? `${base}/users/${encodeURIComponent(userId)}` : null, AUTH);
  const adminSources = new Set();
  const discover = (value, path = "user.app_metadata", depth = 0) => {
    if (!value || typeof value !== "object" || Array.isArray(value) || depth > 5) return;
    for (const [key, child] of Object.entries(value)) {
      if (!/^[A-Za-z0-9_]+$/.test(key)) continue;
      adminSources.add(`${path}.${key}`);
      discover(child, `${path}.${key}`, depth + 1);
    }
  };
  for (const user of users.data?.data || []) discover(user.app_metadata);
  if (orgs.data) discover(orgs.data.app_metadata);
  const availableSources = [...SOURCES, ...[...adminSources].filter((s) => !SOURCES.some(([known]) => known === s)).map((s) => [s, `Admin data: ${s.slice(18)}`])];
  const [run, copying] = useAction();
  const set = (change) => { revision.current++; setProfile((p) => ({ ...p, ...change })); setPreview(null); setPreviewError(""); };
  const changeClaim = (index, changes) => set({ claims: profile.claims.map((c, i) => i === index ? { ...c, ...changes } : c) });
  const errors = problems(profile, profiles, original);
  const copy = (value) => run(async () => { if (!await copyToClipboard(value)) throw new Error("Copy failed; select and copy the text manually."); }, "Copied");
  const apiUrl = connectionNow()?.apiUrl || "https://YOUR-PAWABASE-SERVER";
  const jwksUrl = `${apiUrl}/auth/v1/token-keys/${encodeURIComponent(env)}/jwks`;
  const snippet = `const { token } = await pawabase.auth.issueToken(${JSON.stringify(profile.name || "your-profile")});\n\nawait fetch("https://your-service.example/api", {\n  headers: { Authorization: \`Bearer \${token}\` },\n});`;
  const resolvePreview = async () => {
    const version = revision.current;
    setPreviewBusy(true); setPreviewError(""); setPreview(null);
    try {
      const result = await post(`${base}/token-profiles/preview`, { profile, user_id: userId, org: org || null }, AUTH);
      if (version === revision.current) setPreview(result);
    }
    catch (e) { if (version === revision.current) setPreviewError(e.message); }
    finally { setPreviewBusy(false); }
  };
  return <Sheet title={original ? `Edit ${original}` : "Create token profile"} icon="keys"
    subtitle="Choose the identity and access information your service receives. No token syntax required."
    tabsPlacement="top"
    tabs={[{ value: "settings", label: "Settings" }, { value: "claims", label: "Claims" }, { value: "preview", label: "Preview & connect" }]} tab={tab} onTab={setTab}
    onClose={() => !busy && onClose()} changes={1} saveMessage={original ? `Editing ${original}` : "New token profile"} saveLabel="Save profile" busy={busy || previewBusy} canSave={errors.length === 0} onSave={() => onSave(wire(profile), original)} onDiscard={onClose}>
    <>
      {tab === "settings" && <>
        <Section icon="keys" title="Profile" description="What your app asks for, and who receives it.">
        <Field label="Profile name" hint="Your app uses this name when requesting a token."><input aria-label="Profile name" maxLength={63} value={profile.name} onChange={(e) => set({ name: e.target.value })} placeholder="analytics" /></Field>
        {original && original !== profile.name && <p className="text-muted text-ui-sm">Renaming a profile requires updating apps that request it by its previous name.</p>}
        <Field label="Description"><input aria-label="Description" maxLength={300} value={profile.description} onChange={(e) => set({ description: e.target.value })} placeholder="What is this connection for?" /></Field>
        <Field label="Audience" hint="The identifier your receiving service checks. Usually an API name or URL."><input aria-label="Audience" maxLength={255} value={profile.audience} onChange={(e) => set({ audience: e.target.value })} placeholder="https://analytics.example.com" /></Field>
        </Section>
        <Section icon="clock" title="Issuing" description="How long a token lasts, and when one may be issued.">
        <Field label="Token lifetime" hint="Keep tokens short-lived. Your app can request another while signed in."><Select aria-label="Token lifetime" value={String(profile.ttl)} onChange={(e) => set({ ttl: Number(e.target.value) })}>{[[60, "1 minute"], [300, "5 minutes"], [900, "15 minutes"], [1800, "30 minutes"], [3600, "1 hour"]].map(([value, label]) => <option key={value} value={value}>{label}</option>)}{![60, 300, 900, 1800, 3600].includes(profile.ttl) && <option value={profile.ttl}>{profile.ttl} seconds</option>}</Select></Field>
        <Switch label="Enabled" hint="Allow signed-in users to request this profile." checked={profile.enabled} onChange={(v) => set({ enabled: v })} />
        <Switch label="Require an organization" hint="Only issue tokens for users signed in to an organization they belong to." checked={profile.require_org} onChange={(v) => set({ require_org: v })} />
        <Switch label="Require multi-factor authentication" hint="Only issue tokens from a session verified with a second factor." checked={profile.require_mfa} onChange={(v) => set({ require_mfa: v })} />
        </Section>
      </>}
      {tab === "claims" && <>
        <Section icon="braces" title="Add a claim" description="A claim is a named piece of information. Pick its source and Pawabase fills it in for each user. Identity, expiry, audience and session claims are included automatically.">
        <div className="flex flex-wrap gap-2">{availableSources.filter(([source]) => !profile.claims.some((c) => c.source === source)).map(([source, label]) => <Button key={source} size="sm" disabled={profile.claims.length >= 32} onClick={() => {
          const root = source === "roles" || source === "permissions" ? source : source.split(".").at(-1);
          let name = root; let n = 2;
          while (RESERVED.has(name) || profile.claims.some((c) => c.name === name)) name = `${root}_${n++}`;
          set({ claims: [...profile.claims, sourceClaim(name, source)] });
        }}>+ {label}</Button>)}</div>
        {profile.claims.length === 0 && <p className="m-0 text-ui-sm text-muted">No additional claims. Add a field above or create a custom claim.</p>}
        <Button className="self-start" disabled={profile.claims.length >= 32} onClick={() => set({ claims: [...profile.claims, { ...sourceClaim("", "user.id"), kind: "value", value: "" }] })}>Add custom claim</Button>
        </Section>
        {profile.claims.map((c, index) => <Section key={index} icon="tag" title={c.name || "New claim"} actions={<Button size="sm" onClick={() => set({ claims: profile.claims.filter((_, i) => i !== index) })}>Remove</Button>}>
          <Field label="Claim name"><input value={c.name} maxLength={64} onChange={(e) => changeClaim(index, { name: e.target.value })} /></Field>
          <Field label="Value comes from"><Select value={c.kind === "value" ? "constant" : availableSources.some(([s]) => s === c.source) ? c.source : "admin-field"} onChange={(e) => changeClaim(index, e.target.value === "constant" ? { kind: "value", value: "" } : { kind: "source", source: e.target.value === "admin-field" ? "user.app_metadata." : e.target.value })}>
            {availableSources.map(([s, label]) => <option key={s} value={s}>{label}</option>)}<option value="admin-field">Another admin data field…</option><option value="constant">Fixed value</option>
          </Select></Field>
          {c.kind === "source" && !availableSources.some(([s]) => s === c.source) && <Field label="Admin data field" hint="Use a field path such as user.app_metadata.billing.plan. User-editable data is excluded."><input value={c.source} onChange={(e) => changeClaim(index, { source: e.target.value })} /></Field>}
          {c.kind === "value" ? <ConstantValue claim={c} onChange={(value) => changeClaim(index, { value })} /> : <>
            <Switch label="Require a value" hint="Refuse issuance when this field has no value or fallback." checked={c.required} onChange={(required) => changeClaim(index, { required })} />
            <Field label="Fallback text (optional)" hint="Used only when the source is missing. Arrays and booleans from sources keep their types."><input value={c.fallback ?? ""} onChange={(e) => changeClaim(index, { fallback: e.target.value || null })} /></Field>
          </>}
        </Section>)}
      </>}
      {tab === "preview" && <>
        <Section icon="users" title="Preview" description="See the claims a real person would get.">
        <Field label="Find a test user"><input aria-label="Find a test user" value={search} onChange={(e) => { revision.current++; setSearch(e.target.value); setUserId(""); setOrg(""); setPreview(null); }} placeholder="Search by name or email" /></Field>
        <Loading state={users}>{() => <Field label="Preview as"><Select aria-label="Preview as" value={userId} onChange={(e) => { revision.current++; setUserId(e.target.value); setOrg(""); setPreview(null); }}><option value="">Choose a user</option>{(users.data?.data || []).map((u) => <option key={u.id} value={u.id}>{u.email || u.name || u.id}</option>)}</Select></Field>}</Loading>
        {userId && <Loading state={orgs}>{() => <Field label="Organization context"><Select aria-label="Organization context" value={org} onChange={(e) => { revision.current++; setOrg(e.target.value); setPreview(null); }}><option value="">No organization</option>{(orgs.data?.organizations || []).map((m) => <option key={m.org || m.slug} value={m.org || m.slug}>{m.name || m.org || m.slug}</option>)}</Select></Field>}</Loading>}
        <Button className="self-start" disabled={!userId || errors.length > 0 || previewBusy || busy} onClick={resolvePreview}>{previewBusy ? "Resolving…" : "Preview claims"}</Button>
        {previewError && <p role="alert" className="m-0 text-ui-sm text-danger">{previewError}</p>}
        </Section>
        {preview && <Section icon="braces" title="Resolved payload" actions={<Badge>Unsigned preview</Badge>}><pre className="m-0 overflow-auto rounded-control bg-sunken p-4 text-ui-sm whitespace-pre-wrap break-all">{JSON.stringify(preview.claims, null, 2)}</pre>{preview.notes.map((note) => <p key={note} className="m-0 text-ui-sm text-muted">{note}</p>)}{profile.require_mfa && <p className="m-0 text-ui-sm text-muted">This profile requires an actual MFA session before a token can be issued.</p>}</Section>}
        <Section icon="code" title="Use in your app" actions={<Button size="sm" disabled={copying} onClick={() => copy(snippet)}>Copy code</Button>}><pre className="m-0 overflow-auto rounded-control bg-sunken p-4 text-ui-sm whitespace-pre-wrap break-all">{snippet}</pre></Section>
        <Section icon="secrets" title="Verify in your service" description="Ed25519 (EdDSA) signing. The receiving service must check the signature, issuer, audience and expiry.">
          <Field label="Public verification keys (JWKS)"><input readOnly value={jwksUrl} /></Field>
          <Button className="self-start" size="sm" disabled={copying} onClick={() => copy(jwksUrl)}>Copy keys URL</Button>
          <p className="text-muted text-ui-sm">Expected audience: <code>{profile.audience || "Set an audience in Settings"}</code></p>
          {preview && <p className="text-muted text-ui-sm break-all">Expected issuer: <code>{preview.claims.iss}</code></p>}
          <p className="text-muted text-ui-sm">Logout prevents new tokens. A service verifying tokens offline accepts existing tokens until expiry. Token contents are readable; include only data this service needs.</p>
        </Section>
      </>}
      {errors.length > 0 && <Alert tone="warn"><div className="flex flex-col gap-1">{errors.map((e) => <p key={e} className="m-0">{e}</p>)}</div></Alert>}
    </>
  </Sheet>;
}

function ConstantValue({ claim, onChange }) {
  const type = claim.value && typeof claim.value === "object" && !Array.isArray(claim.value) ? "json" : typeof claim.value === "boolean" ? "boolean" : typeof claim.value === "number" ? "number" : Array.isArray(claim.value) ? "list" : "text";
  return <>
    <Field label="Value type"><Select value={type} onChange={(e) => onChange(({ text: "", number: 0, boolean: true, list: [], json: {} })[e.target.value])}><option value="text">Text</option><option value="number">Number</option><option value="boolean">True / false</option><option value="list">Text list</option><option value="json">JSON object (advanced)</option></Select></Field>
    {type === "json" ? <Field label="Object value"><JsonInput value={claim.value} onChange={onChange} /></Field> : type === "boolean" ? <Switch label="Value is true" checked={claim.value} onChange={onChange} /> : type === "list" ? <Field label="List values" hint="One item per line."><textarea rows={3} value={claim.value.join("\n")} onChange={(e) => onChange(e.target.value.split("\n"))} /></Field> : <Field label="Fixed value"><input type={type === "number" ? "number" : "text"} value={claim.value ?? ""} onChange={(e) => onChange(type === "number" ? Number(e.target.value) : e.target.value)} /></Field>}
  </>;
}
