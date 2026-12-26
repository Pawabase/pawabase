import { inPlan, NotInPlan } from "@/app/core/plan";
import { useState } from "react";
import Layout, { envHref } from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { ProviderLogo } from "@/shared/components/ProviderLogo";
import { Badge, Button, CopyText, EmptyState, Field, Loading, Modal, PageHead, Section, Select, Sheet, Switch, Table, useAction, when } from "@/shared/components/ui";
import { del, patch, post, useApi } from "@/app/core/api";
import { Link } from "@/app/core/nav";
import { AUTH } from "@/features/users/auth/shared";

/** Where people start: the provider a company uses. Each preset is OpenID Connect or SAML with a logo; the details are the same. */
const PRESETS = [
  { id: "entra", name: "Microsoft Entra ID", type: "oidc", brand: "microsoft", issuer: "https://login.microsoftonline.com/<tenant-id>/v2.0" },
  { id: "google", name: "Google Workspace", type: "oidc", brand: "google", issuer: "https://accounts.google.com" },
  { id: "okta", name: "Okta", type: "oidc", brand: "okta", issuer: "https://<company>.okta.com" },
  { id: "keycloak", name: "Keycloak", type: "oidc", brand: "keycloak", issuer: "https://<host>/realms/<realm>" },
  { id: "oidc", name: "Other OpenID Connect", type: "oidc" },
  { id: "saml", name: "SAML 2.0", type: "saml" },
];

const NAME = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const STATES = {
  active: ["On", "ok"],
  disabled: ["Off", undefined],
  needs_setup: ["Needs provider details", "warn"],
  needs_domain: ["Needs a verified domain", "warn"],
  needs_organization: ["Needs an organization", "danger"],
};
const protocol = (type) => (type === "saml" ? "SAML 2.0" : "OpenID Connect");
const brandName = (connection) => PRESETS.find((p) => p.brand && p.brand === connection.settings?.provider_brand)?.name || protocol(connection.type);
const slugify = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 63);

export default function EnterpriseSignInPage({ env }) {
  const base = ``;
  const connections = useApi(`${base}/sso-connections`, AUTH);
  const [picking, setPicking] = useState(false);
  const [editing, setEditing] = useState(null);
  const done = () => { setEditing(null); connections.reload(); };
  const add = <Button variant="primary" onClick={() => setPicking(true)}><Icon name="plus" size={14} />New connection</Button>;
  return (
    <Layout title="Enterprise sign-in">
      <PageHead title="Enterprise sign-in" description="Let an organization's people sign in with their company account." actions={inPlan("sso") && add} />
            <Table
              framed
              state={connections}
              rows={connections.data?.data}
              search="connections"
              filters={[
                { any: "Any provider", of: (c) => c.type, options: [["saml", "SAML 2.0"], ["oidc", "OpenID Connect"]] },
                { any: "Any status", of: (c) => c.state, options: Object.entries(STATES).map(([value, [label]]) => [value, label]) },
              ]}
              empty={inPlan("sso") ? <EmptyState title="No connections yet" action={<Button onClick={() => setPicking(true)}><Icon name="plus" size={14} />New connection</Button>}>Connect Okta, Microsoft Entra ID, Google Workspace or any SAML or OpenID Connect provider.</EmptyState> : <NotInPlan title="Enterprise sign-in" />}
              onRowClick={(c) => setEditing({ name: c.name })}
              columns={[
                { label: "Connection", render: (c) => <div className="flex items-center gap-3"><ProviderLogo name={c.settings?.provider_brand} /><div className="flex flex-col"><b>{c.name}</b><span className="text-ui-sm text-muted">{brandName(c)}</span></div></div> },
                { label: "Organization", render: (c) => (c.organization ? c.organization.name : <span className="text-faint">None</span>) },
                { label: "Domains", render: (c) => (c.domains.length ? c.domains.join(", ") : <span className="text-faint">None verified</span>) },
                { label: "", render: (c) => <div className="flex gap-1"><Badge tone={STATES[c.state][1]}>{STATES[c.state][0]}</Badge>{c.required && <Badge tone="info">Required</Badge>}</div> },
                { label: "Created", render: (c) => when(c.created_at) },
              ]}
            />
      {picking && <Picker onClose={() => setPicking(false)} onChoose={(preset) => { setPicking(false); setEditing({ preset }); }} />}
      {editing?.preset && <NewConnection env={env} base={base} preset={editing.preset} taken={(connections.data?.data || []).map((c) => c.organization?.slug)} onClose={() => setEditing(null)} onCreated={(name) => { connections.reload(); setEditing({ name }); }} />}
      {editing?.name && <ConnectionSheet env={env} base={base} name={editing.name} onClose={done} />}
    </Layout>
  );
}

function Picker({ onChoose, onClose }) {
  return (
    <Modal title="Which provider does the company use?" onClose={onClose}>
      <div className="flex flex-col gap-2">
        {PRESETS.map((preset) => (
          <button key={preset.id} type="button" onClick={() => onChoose(preset)} className="flex w-full items-center gap-3 rounded-control border border-line bg-transparent p-3 text-left text-fg hover:border-brand hover:bg-hover">
            <ProviderLogo name={preset.brand} />
            <b className="flex-1">{preset.name}</b>
            <Badge>{preset.type === "saml" ? "SAML" : "OIDC"}</Badge>
          </button>
        ))}
      </div>
    </Modal>
  );
}

function NewConnection({ env, base, preset, taken, onClose, onCreated }) {
  const orgs = useApi(`${base}/orgs`, AUTH);
  const [org, setOrg] = useState("");
  const [name, setName] = useState("");
  const [run, busy] = useAction();
  const free = (orgs.data?.data || []).filter((o) => !taken.includes(o.slug));
  const chosen = name || (org ? slugify(`${org}-${preset.id}`) : "");
  const valid = org && NAME.test(chosen);
  const create = async () => {
    const made = await run(() => post(`${base}/sso-connections`, { name: chosen, type: preset.type, organization: org, settings: preset.brand ? { provider_brand: preset.brand } : {} }, AUTH), "Connection created");
    if (made) onCreated(chosen);
  };
  return (
    <Modal title={`New ${preset.name} connection`} onClose={onClose} footer={<Button variant="primary" disabled={busy || !valid} onClick={create}>Create and set up</Button>}>
      <Loading state={orgs} empty={<p className="m-0 text-muted">Create an organization first: a connection signs people in to one. <Link href={envHref(env, "users", "orgs")}>Organizations</Link></p>}>
        {() => (
          <>
            <Field label="Organization" hint="Its verified email domains decide who signs in through this connection. One connection per organization.">
              <Select value={org} onChange={(e) => setOrg(e.target.value)} aria-label="Organization">
                <option value="">Choose an organization</option>
                {free.map((o) => <option key={o.slug} value={o.slug}>{o.name}</option>)}
              </Select>
            </Field>
            <Field label="Connection name" hint="Lowercase letters, digits and hyphens. It is part of the addresses you give the provider, so it cannot change later." error={chosen && !NAME.test(chosen) ? "Use lowercase letters, digits and hyphens." : undefined}>
              <input value={chosen} onChange={(e) => setName(slugify(e.target.value))} placeholder="acme-okta" maxLength={63} />
            </Field>
          </>
        )}
      </Loading>
    </Modal>
  );
}

const TABS = [
  { value: "provider", label: "Provider" },
  { value: "roles", label: "Roles" },
  { value: "access", label: "Access" },
];

function ConnectionSheet({ env, base, name, onClose }) {
  const path = `${base}/sso-connections/${name}`;
  const connection = useApi(path, AUTH);
  return (
    <Loading state={connection}>
      {(c) => <Editor key={c.name} env={env} base={base} path={path} connection={c} onSaved={connection.reload} onClose={onClose} />}
    </Loading>
  );
}

function Editor({ env, base, path, connection, onSaved, onClose }) {
  const [tab, setTab] = useState("provider");
  const [draft, setDraft] = useState({});
  const [settings, setSettings] = useState({});
  const [mapping, setMapping] = useState(() => Object.entries(connection.role_mapping || {}).map(([group, role]) => ({ group, role })));
  const [mappingChanged, setMappingChanged] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [tested, setTested] = useState(null);
  const [run, busy] = useAction();
  const org = useApi(connection.organization ? `${base}/orgs/${connection.organization.slug}` : null, AUTH);
  const roles = (org.data?.roles || []).filter((r) => r.key !== "owner");
  const saml = connection.type === "saml";
  const value = { ...connection, ...draft, settings: { ...connection.settings, ...settings } };
  const changes = Object.keys(draft).length + Object.keys(settings).length + (mappingChanged ? 1 : 0);
  const set = (field, v) => setDraft((d) => ({ ...d, [field]: v }));
  const setting = (field, v) => setSettings((s) => ({ ...s, [field]: v }));
  const updateMapping = (rows) => { setMapping(rows); setMappingChanged(true); };
  const save = async () => {
    const body = { ...draft, ...(Object.keys(settings).length ? { settings } : {}), ...(mappingChanged ? { role_mapping: Object.fromEntries(mapping.filter((m) => m.group.trim() && m.role).map((m) => [m.group.trim(), m.role])) } : {}) };
    if (await run(() => patch(path, body, AUTH), "Saved")) { setDraft({}); setSettings({}); setMappingChanged(false); onSaved(); }
  };
  const test = () => run(async () => setTested(await post(`${path}/test`, {}, AUTH)));
  const remove = async () => { if (await run(() => del(path, AUTH), "Connection removed")) onClose(); };
  const input = (field, label, props = {}) => (
    <Field label={label} hint={props.hint}>
      {props.rows ? <textarea rows={props.rows} className="font-mono text-ui-sm" value={value.settings[field] || ""} onChange={(e) => setting(field, e.target.value)} placeholder={props.placeholder} />
        : <input value={value.settings[field] || ""} onChange={(e) => setting(field, e.target.value)} placeholder={props.placeholder} />}
    </Field>
  );
  const [stateLabel, stateTone] = STATES[connection.state];
  return (
    <>
      <Sheet title={connection.name} subtitle={`${brandName(connection)} · ${connection.organization?.name || "no organization"}`} icon="org" tabs={TABS} tab={tab} onTab={setTab} onClose={onClose}
        changes={changes} busy={busy} onSave={save} onDiscard={() => { setDraft({}); setSettings({}); setMapping(Object.entries(connection.role_mapping || {}).map(([group, role]) => ({ group, role }))); setMappingChanged(false); }} saveLabel="Save changes"
        footer={<><Button variant="danger" disabled={busy} onClick={() => setRemoving(true)}>Remove</Button><span className="flex-1" /><Button disabled={busy} onClick={test}>Test connection</Button></>}>
        <div className="flex flex-col gap-3.5">
          <div className="flex flex-wrap items-center gap-2"><Badge tone={stateTone}>{stateLabel}</Badge>{connection.required && <Badge tone="info">Required</Badge>}{tested && <Badge tone={tested.ok ? "ok" : "danger"}>{tested.ok ? "Provider reached" : `Test failed: ${tested.problem}`}</Badge>}</div>
          {connection.state === "needs_domain" && <p className="m-0 rounded-control border border-line px-4 py-3 text-ui-sm text-muted">Nobody can use this connection until {connection.organization.name} verifies an email domain. <Link href={envHref(env, "users", "orgs")}>Open Organizations</Link>, then the organization's Domains tab.</p>}

          {tab === "provider" && (
            <>
              <Section icon="link" title="Give these to the company's administrator" description="They paste these into their identity provider.">
                {Object.entries(connection.addresses).map(([key, address]) => (
                  <Field key={key} label={{ redirect_uri: "Redirect URI", entity_id: "Entity ID (audience)", acs_url: "Reply URL (ACS)", metadata_url: "Metadata URL" }[key]}><CopyText text={address} /></Field>
                ))}
              </Section>
              <Section icon="keys" title="What the company's provider gives you" description="Copy these from the provider's app settings.">
                {saml ? (
                  <>
                    {input("idp_entity_id", "Identity provider entity ID", { placeholder: "https://idp.acme.com/metadata" })}
                    {input("idp_sso_url", "Sign-in URL", { placeholder: "https://idp.acme.com/sso" })}
                    {input("idp_cert", "Signing certificate", { rows: 6, placeholder: "-----BEGIN CERTIFICATE-----", hint: connection.certificate_expires_at ? `The saved certificate expires ${when(connection.certificate_expires_at)}.` : "The provider's public certificate (PEM). Responses must be signed with it." })}
                  </>
                ) : (
                  <>
                    {input("issuer", "Issuer", { placeholder: PRESETS.find((p) => p.brand === connection.settings.provider_brand)?.issuer || "https://login.acme.com", hint: "The provider's endpoints are found from its OpenID configuration." })}
                    {input("client_id", "Client ID")}
                    {input("client_secret", "Client secret", { hint: "Stored hidden. Or enter secret://NAME to read it from Secrets." })}
                  </>
                )}
                <Switch checked={value.trust_email} onChange={(v) => set("trust_email", v)} label="Trust the email address" hint="Treat addresses this provider sends as confirmed, so an existing account with the same address is used." />
              </Section>
            </>
          )}

          {tab === "roles" && (
            <>
              <Section icon="users" title="Membership" description="How people join the organization the first time they sign in.">
              <Field label="Role for new members" hint="People who sign in for the first time join the organization with this role.">
                <Select value={value.default_role} onChange={(e) => set("default_role", e.target.value)} aria-label="Role for new members">
                  {roles.map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}
                </Select>
              </Field>
              <Field label="Groups attribute" optional hint={saml ? "The SAML attribute that lists a person's groups, such as groups or memberOf." : "The ID token or userinfo claim that lists a person's groups, such as groups."}>
                <input value={value.groups_attribute} onChange={(e) => set("groups_attribute", e.target.value)} placeholder="groups" />
              </Field>
              </Section>
              <Section icon="policies" title="Groups that give a role" description="Checked at every sign-in, so the company's directory decides. The first group that matches wins.">
                {mapping.map((row, i) => (
                  <div key={i} className="flex flex-wrap items-center gap-2">
                    <input className="min-w-0 flex-1" aria-label={`Group ${i + 1}`} value={row.group} onChange={(e) => updateMapping(mapping.map((m, j) => (j === i ? { ...m, group: e.target.value } : m)))} placeholder="Engineering Leads" />
                    <Select className="w-[160px]" value={row.role} onChange={(e) => updateMapping(mapping.map((m, j) => (j === i ? { ...m, role: e.target.value } : m)))} aria-label={`Role for group ${i + 1}`}>
                      <option value="">Choose a role</option>
                      {roles.map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}
                    </Select>
                    <Button size="sm" onClick={() => updateMapping(mapping.filter((_, j) => j !== i))}>Remove</Button>
                  </div>
                ))}
                <Button className="self-start" size="sm" disabled={!value.groups_attribute} onClick={() => updateMapping([...mapping, { group: "", role: "" }])}>Add a group</Button>
              </Section>
            </>
          )}

          {tab === "access" && (
            <Section icon="enter" title="Who can use it" description="Turn the connection on, and decide whether it is the only way in.">
              <Switch checked={value.enabled} onChange={(v) => { set("enabled", v); if (!v) set("required", false); }} label="Connection on" hint="People at the organization's verified domains can sign in through it." />
              <Switch checked={value.required} disabled={!value.enabled} onChange={(v) => set("required", v)} label="Require it" hint="People at these domains cannot sign in or sign up any other way: no password, email link, code, passkey or social account." />
              <Field label="Verified domains">
                <div className="text-ui">{connection.domains.length ? connection.domains.join(", ") : <span className="text-muted">None yet</span>}</div>
              </Field>
            </Section>
          )}
        </div>
      </Sheet>
      {removing && (
        <Modal title="Remove this connection?" onClose={() => setRemoving(false)} footer={<><Button onClick={() => setRemoving(false)}>Cancel</Button><Button variant="danger" disabled={busy} onClick={remove}>Remove connection</Button></>}>
          <p className="m-0 leading-relaxed">People at {connection.organization?.name || "the organization"} will no longer be able to sign in with their company account. Their accounts and memberships stay.</p>
        </Modal>
      )}
    </>
  );
}
