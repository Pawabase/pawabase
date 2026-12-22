import { useState } from "react";
import Layout from "@/app/shell/Layout";
import { Alert, Badge, Button, Card, Choices, CopyText, EmptyState, Field, Loading, MenuAction, MenuList, Modal, PageHead, Popover, Section, Select, Table, useAction, useToast } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import { envPath, post, useApi } from "@/app/core/api";

const GRACE = [["0", "Right now", "The old key stops working at once."], ["24", "In 24 hours", "Time to deploy the new key everywhere."], ["168", "In 7 days", "For clients that are slow to update."]];

/** Issue a replacement for a key; the old one keeps working for the chosen time so clients can switch over. */
export function RotateKey({ k, onClose, onRotate }) {
  const [hours, setHours] = useState("24");
  const [busy, setBusy] = useState(false);
  return (
    <Modal title="Rotate key" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={busy} onClick={async () => { setBusy(true); try { await onRotate(k, Number(hours)); } finally { setBusy(false); } }}>Issue new key</Button></>}>
      <div className="flex flex-col gap-6 pt-1 pb-3 [&_h3]:mb-1.5 [&_h3]:text-ui [&_h3]:font-semibold [&_p]:text-xs [&_p]:leading-[1.7] [&_p]:text-muted">
        <div data-part="rotate-key-summary" className="flex items-start gap-3 rounded-control border border-line bg-surface p-4 [&>svg]:mt-0.5 [&>svg]:shrink-0 [&>svg]:text-muted"><Icon name="keys" size={20} /><div><h3>{k.name}</h3><p>The replacement keeps this key’s permissions and limits. Copy the new key when it is shown.</p></div></div>
        <div className="[&>p]:mb-3.5 [&_[role=radio]]:min-h-[70px] [&_[role=radio]]:px-4 [&_[role=radio]]:py-3.5"><h3>When should the old key expire?</h3><p>Choose how long your applications have to switch to the new key.</p><Choices label="Keep the old key working" columns={1} value={hours} onChange={setHours} options={GRACE} /></div>
      </div>
    </Modal>
  );
}

function RevokeKey({ k, onClose, onRevoke }) {
  const [busy, setBusy] = useState(false);
  return (
    <Modal title="Revoke key" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="danger" disabled={busy} onClick={async () => { setBusy(true); await onRevoke(k); setBusy(false); }}>Revoke key</Button></>}>
      <Section title={k.name} icon="secrets" description="Anything using this key stops working at once. This cannot be undone: make a new key if you need one.">
        <code className="text-xs text-muted">{k.prefix}…</code>
      </Section>
    </Modal>
  );
}

/** A key's name, with its prefix and type underneath. */
function KeyName({ k }) {
  return (
    <span className={`flex min-w-0 items-center gap-3${k.active ? "" : " opacity-55"}`}>
      <span className="grid size-8 shrink-0 place-items-center rounded-control border border-line bg-sunken text-muted"><Icon name={k.role === "secret" ? "secrets" : "keys"} size={15} /></span>
      <span className="flex min-w-0 flex-col">
        <b className="truncate font-semibold text-fg">{k.name}</b>
        <span className="truncate text-ui-sm text-muted"><code className="text-xs">{k.prefix}…</code> · {k.role === "secret" ? "Secret" : "Publishable"}</span>
      </span>
    </span>
  );
}

/** What it may do and where from, as one short line; the detail is in the tooltip. */
function Access({ k, catalog }) {
  const labels = Object.fromEntries((catalog?.families || []).map((f) => [f.id, f.label]));
  const areas = [...new Set((k.scopes || []).map((s) => s.split(":")[0]))];
  const limits = (k.allowed_ips?.length || 0) + (k.allowed_routes?.length || 0);
  const what = areas.length === 0 || k.scopes.includes("*") ? "Full access" : areas.length === 1 ? (labels[areas[0]] || areas[0]) : `${areas.length} areas`;
  const detail = [
    areas.length && !k.scopes.includes("*") ? k.scopes.join(", ") : "",
    ...(k.allowed_ips || []).map((ip) => `IP ${ip}`),
    ...(k.allowed_routes || []).map((r) => `Route ${r}`),
  ].filter(Boolean).join("\n");
  return (
    <span className="whitespace-nowrap text-muted" title={detail || undefined}>
      {what}{limits > 0 && <> · {limits} limit{limits === 1 ? "" : "s"}</>}
    </span>
  );
}

function KeyStatus({ k }) {
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap">
      <span className={`size-1.5 rounded-full ${k.active ? "hidden" : "bg-faint"}`} />
      <span className={k.active ? "text-fg" : "text-muted"}>{k.active ? "Active" : "Revoked"}</span>
    </span>
  );
}

/** A publishable key's value comes back from the server (it is public by design), so it can be copied again; a secret key's never does. */
function KeyMenu({ value, onRotate, onRevoke }) {
  const toast = useToast();
  const copy = () => navigator.clipboard?.writeText(value).then(() => toast("Key copied"), () => toast("Could not copy the key", "error"));
  return (
    <Popover label="Key actions" width={180} align="end" trigger={(props) => <Button variant="ghost" size="icon" title="Key actions" aria-label="Key actions" {...props}><Icon name="more" /></Button>}>
      {({ close }) => (
        <MenuList className="pt-1.5">
          {value && <MenuAction icon="copy" onClick={() => { close(false); copy(); }}>Copy key</MenuAction>}
          <MenuAction icon="refresh" onClick={() => { close(false); onRotate(); }}>Rotate</MenuAction>
          <MenuAction icon="trash" className="text-danger hover:text-danger" onClick={() => { close(false); onRevoke(); }}>Revoke</MenuAction>
        </MenuList>
      )}
    </Popover>
  );
}

/** "Today", "3 days ago", then a short date. */
function lastUsed(iso) {
  if (!iso) return "Never";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86400000);
  if (days < 1) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 30) return `${days} days ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

/** The API keys interface, shared by the standalone page and the Settings section: create, rotate and revoke the project's keys. */
export function KeysPanel({ env, envs, inTabs = false }) {
  const base = envPath(env, "/keys");
  const keys = useApi(`${base}?scope=project`);
  const catalog = useApi("/key-scopes").data;
  const [creating, setCreating] = useState(false);
  const [revealed, setRevealed] = useState(null);
  const [rotating, setRotating] = useState(null);
  const [revoking, setRevoking] = useState(null);
  const [run] = useAction();
  const rotate = async (k, hours) => {
    const fresh = await run(() => post(`${base}/${k.id}/rotate`, { grace_hours: hours || 0 }));
    if (fresh && fresh !== true) { setRotating(null); setRevealed(fresh); keys.reload(); }
  };
  const revoke = async (k) => {
    if (await run(() => post(`${base}/${k.id}/revoke`), "Key revoked")) { setRevoking(null); keys.reload(); }
  };
  return (
    <>
      {inTabs ? (
        <div className="mb-4 flex items-center justify-between gap-6 [&_p]:max-w-[680px] [&_p]:text-body [&_p]:leading-[1.55] [&_p]:text-muted">
          <p>Keys belong to the project. <b>Publishable</b> keys are for browsers and apps and obey your policies; <b>secret</b> keys are for servers and bypass them.</p>
          <Button variant="primary" onClick={() => setCreating(true)}><Icon name="plus" size={15} />New key</Button>
        </div>
      ) : (
        <PageHead
          title="API keys"
          description={<>Keys belong to the project. <b>Publishable</b> keys are for browsers and apps and obey your policies; <b>secret</b> keys are for servers and bypass them.</>}
          actions={<Button variant="primary" onClick={() => setCreating(true)}><Icon name="plus" size={15} />New key</Button>}
        />
      )}
      <Loading
        state={keys}
        empty={(
          <EmptyState art="keys" title="No API keys yet" action={<Button variant="primary" onClick={() => setCreating(true)}><Icon name="plus" size={15} />New key</Button>}>
            Make a publishable key for browsers and apps, or a secret key for your servers.
          </EmptyState>
        )}
      >
        {(data) => {
          const rows = [...data.data].sort((a, b) => Number(b.active) - Number(a.active));
          const live = rows.filter((k) => k.active).length;
          return (
            <Card bleed flush title="Keys" description={`${live} active${rows.length > live ? `, ${rows.length - live} revoked` : ""}`}>
              <Table
                rows={rows}
                columns={[
                  { label: "Key", render: (k) => <KeyName k={k} /> },
                  { label: "Access", render: (k) => <Access k={k} catalog={catalog} /> },
                  { label: "Last used", render: (k) => <span className="whitespace-nowrap text-muted" title={k.last_used_at ? new Date(k.last_used_at).toLocaleString() : undefined}>{lastUsed(k.last_used_at)}</span> },
                  { label: "Status", render: (k) => <KeyStatus k={k} /> },
                  { label: "", align: "right", render: (k) => k.active && <KeyMenu value={k.key} onRotate={() => setRotating(k)} onRevoke={() => setRevoking(k)} /> },
                ]}
              />
            </Card>
          );
        }}
      </Loading>
      {creating && <NewKey base={base} catalog={catalog} onClose={() => setCreating(false)} onCreated={(k) => { setCreating(false); setRevealed(k); keys.reload(); }} />}
      {rotating && <RotateKey k={rotating} onClose={() => setRotating(null)} onRotate={rotate} />}
      {revoking && <RevokeKey k={revoking} onClose={() => setRevoking(null)} onRevoke={revoke} />}
      {revealed && (
        <Modal title="Your new key" onClose={() => setRevealed(null)} footer={<Button variant="primary" onClick={() => setRevealed(null)}>Done</Button>}>
          <Alert tone="warn">Shown once. Copy it now.</Alert>
          <CopyText text={revealed.key} />
        </Modal>
      )}
    </>
  );
}

/** The standalone API keys page, still reachable at /envs/<env>/keys by old links and the console's ``open keys``. */
export default function Keys({ env, envs }) {
  return <Layout title="API keys"><KeysPanel env={env} envs={envs} /></Layout>;
}

const EXPIRY = [["", "Never"], ["30", "30 days"], ["90", "90 days"], ["365", "1 year"]];
const COLUMNS = "grid-cols-[minmax(0,1fr)_88px_88px]";

/** What a key may do, as a table: one row per area, a Read and a Write column. Management areas need a secret key. */
function Permissions({ catalog, role, value, onChange }) {
  const covered = (family, kind) => value.includes("*") || value.includes(`${family}:*`) || value.includes(`${family}:${kind}`);
  const toggle = (family, kind) => {
    const held = { read: covered(family, "read"), write: covered(family, "write") };
    held[kind] = !held[kind];
    const rest = value.includes("*") ? catalog.families.filter((f) => f.id !== family).map((f) => `${f.id}:*`) : value.filter((v) => !v.startsWith(`${family}:`));
    const own = held.read && held.write ? [`${family}:*`] : [held.read && `${family}:read`, held.write && `${family}:write`].filter(Boolean);
    onChange([...rest, ...own]);
  };
  const groups = [...new Set(catalog.families.map((f) => f.group))];
  const check = "h-4 w-4 cursor-pointer accent-[var(--color-brand)] disabled:cursor-not-allowed";
  return (
    <div className="overflow-hidden rounded-sm border border-line">
      <div className={`grid ${COLUMNS} items-center gap-3 bg-sunken p-[8px_14px] text-2xs font-bold uppercase tracking-[.08em] text-muted`}>
        <span>Area</span><span className="text-center">Read</span><span className="text-center">Write</span>
      </div>
      {groups.map((group) => (
        <div key={group}>
          <div className="p-[10px_14px_4px] text-ui-sm font-semibold text-fg border-t border-t-line">{group}</div>
          {catalog.families.filter((f) => f.group === group).map((f) => {
            const locked = f.management && role !== "secret";
            return (
              <div key={f.id} className={`grid ${COLUMNS} items-center gap-3 p-[8px_14px] hover:bg-hover ${locked ? "opacity-45" : ""}`}>
                <div className="min-w-0">
                  <div className="text-ui font-medium">{f.label}</div>
                  <div className="text-ui-sm leading-[1.4] text-muted">{f.description}</div>
                </div>
                {["read", "write"].map((kind) => (
                  <span key={kind} className="grid place-items-center">
                    <input type="checkbox" className={check} disabled={locked} checked={!locked && covered(f.id, kind)} onChange={() => toggle(f.id, kind)} title={f[kind].label} aria-label={`${f.label}: ${f[kind].label}`} />
                  </span>
                ))}
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

function summary(value) {
  if (!value.length) return "Full access: no permission limits.";
  const n = value.reduce((total, v) => total + (v.endsWith(":*") && v !== "*" ? 2 : 1), 0);
  return `${n} permission${n === 1 ? "" : "s"} selected.`;
}

function NewKey({ base, catalog, onClose, onCreated }) {
  const [data, setData] = useState({ name: "", role: "publishable", scopes: [], allowed_ips: "", allowed_routes: "", days: "", preset: "full", reach: "all", only: [] });
  const named = (e) => e.slug || e.name;
  const toggleOnly = (name) => setData({ ...data, only: data.only.includes(name) ? data.only.filter((n) => n !== name) : [...data.only, name] });
  const [run, busy] = useAction();
  const split = (value) => value.split(",").map((s) => s.trim()).filter(Boolean);
  const management = new Set((catalog?.families || []).filter((f) => f.management).map((f) => f.id));
  const presets = (catalog?.presets || []).filter((p) => data.role === "secret" || !p.scopes.some((s) => management.has(s.split(":")[0])));
  const chosen = presets.find((p) => p.id === data.preset);
  const setRole = (role) => setData({ ...data, role, preset: "full", scopes: role === "secret" ? data.scopes : data.scopes.filter((s) => !management.has(s.split(":")[0])) });
  return (
    <Modal size="large" icon="keys" title="New API key" subtitle="A key your app or a server sends with each request. Choose what it may do." onClose={onClose} footer={<>
      <span className="mr-auto text-ui-sm text-muted">{summary(data.scopes)}</span>
      <Button onClick={onClose}>Cancel</Button>
      <Button variant="primary" disabled={busy || !data.name} onClick={async () => {
        const expires_at = data.days ? new Date(Date.now() + Number(data.days) * 86400000).toISOString() : undefined;
        const r = await run(() => post(base, { name: data.name, role: data.role, scopes: data.scopes, expires_at, allowed_ips: split(data.allowed_ips), allowed_routes: split(data.allowed_routes) }));
        if (r) onCreated(r);
      }}>Create key</Button>
    </>}>
      <Section title="Key" icon="keys">
        <Field label="Name"><input autoFocus value={data.name} onChange={(e) => setData({ ...data, name: e.target.value })} placeholder="web app" /></Field>
        <Choices label="Key type" columns={2} value={data.role} onChange={setRole} options={[
          ["publishable", "Publishable", "For browsers and apps. Your policies apply."],
          ["secret", "Secret", "For servers. Bypasses policies and can manage the project."],
        ]} />
      </Section>
      <Section title="Permissions" icon="policies" description="Anything outside these is refused at the gateway, whichever route it uses.">
        <Field label="Start from" hint={chosen?.description}>
          <Select value={data.preset} onChange={(e) => { const p = presets.find((x) => x.id === e.target.value); setData({ ...data, preset: e.target.value, scopes: p ? p.scopes : data.scopes }); }}>
            {data.preset === "custom" && <option value="custom">Custom</option>}
            {presets.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
          </Select>
        </Field>
        {catalog ? <Permissions catalog={catalog} role={data.role} value={data.scopes} onChange={(scopes) => setData({ ...data, scopes, preset: "custom" })} /> : <p className="m-0 text-muted">Loading permissions…</p>}
        {data.role !== "secret" && <p className="m-0 text-ui-sm text-muted">Areas that manage the project need a secret key.</p>}
      </Section>
      <Section title="Limits" icon="policies" description="Optional.">
        <Field label="Expires"><Select value={data.days} onChange={(e) => setData({ ...data, days: e.target.value })}>{EXPIRY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></Field>
        <Field label="Allowed IP ranges" hint="Comma-separated IPs or CIDRs. Every other address is refused."><input value={data.allowed_ips} onChange={(e) => setData({ ...data, allowed_ips: e.target.value })} placeholder="203.0.113.0/24" /></Field>
        <Field label="Allowed routes" hint="Comma-separated: GET /rest/v1/* or POST /flows/v1/*."><input value={data.allowed_routes} onChange={(e) => setData({ ...data, allowed_routes: e.target.value })} placeholder="GET /rest/v1/*" /></Field>
      </Section>
    </Modal>
  );
}
