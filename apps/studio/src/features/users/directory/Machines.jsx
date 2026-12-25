import { useState } from "react";
import { Icon } from "@/shared/components/icons";
import { RolePicker } from "@/features/users/components/AccessPickers";
import { Alert, Badge, Button, Card, CopyText, Field, Loading, Modal, Segmented, Sheet, Switch, Table, TagInput, useAction, when, Section } from "@/shared/components/ui";
import { del, patch, post, useApi } from "@/app/core/api";
import { AUTH, useAuthConfig, useSection } from "@/features/users/auth/shared";

const KINDS = [["service", "Service"], ["agent", "AI agent"]];
const KIND_ICON = { service: "terminal", agent: "sparkle" };

const kindLabel = (kind) => (kind === "agent" ? "AI agent" : "Service");
const faint = (text) => <span className="text-faint">{text}</span>;

/** Services and AI agents that call the API as themselves: their own roles, permissions and keys. */
export default function Machines({ env, base }) {
  const machines = useApi(`${base}/machines`, { ...AUTH, interval: 60000 });
  const roles = useApi(`${base}/roles`, AUTH);
  const config = useAuthConfig(env);
  const [policy] = useSection(config, "machines");
  const [creating, setCreating] = useState(false);
  const [configuring, setConfiguring] = useState(false);
  const [open, setOpen] = useState(null);
  const rows = machines.data?.data || [];
  const roleList = roles.data?.data || [];
  const enabled = !config.state.data || policy.enabled;
  return (
    <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5">
      {!enabled && (
        <Alert tone="info" className="flex items-center justify-between gap-3">
          <span>Machines are turned off for this environment. Turn them on to create a service or an AI agent.</span>
          <Button size="sm" onClick={() => setConfiguring(true)}>Turn on</Button>
        </Alert>
      )}
            <Table
              framed
              state={machines}
              rows={rows}
              search="machines"
              filters={[{ any: "Any kind", of: (m) => m.kind }, { any: "Any status", of: (m) => m.status }]}
              actions={<><Button onClick={() => setConfiguring(true)}><Icon name="settings" size={14} />Settings</Button><Button variant="primary" disabled={!enabled} onClick={() => setCreating(true)}><Icon name="plus" size={14} />New machine</Button></>}
              empty="No machines yet. Create one for a job, a backend or an AI agent."
              onRowClick={(m) => setOpen(m.id)}
              columns={[
                { label: "Name", render: (m) => <span className="min-w-0 flex items-center gap-2"><Icon name={KIND_ICON[m.kind] || "terminal"} size={16} /><b>{m.name}</b></span> },
                { label: "Kind", render: (m) => <Badge tone={m.kind === "agent" ? "blue" : "gray"}>{kindLabel(m.kind)}</Badge> },
                { label: "Can do", render: (m) => summary(m) },
                { label: "Keys", render: (m) => m.keys },
                { label: "Status", render: (m) => <Badge tone={m.status === "active" ? "green" : "yellow"}>{m.status === "active" ? "Active" : "Disabled"}</Badge> },
                { label: "Created", render: (m) => (m.created_at ? when(m.created_at) : "") },
              ]}
            />
      {creating && <NewMachine base={base} roles={roleList} onClose={() => setCreating(false)} onCreated={(m) => { setCreating(false); machines.reload(); setOpen(m.id); }} />}
      {open && <MachineSheet base={base} id={open} roles={roleList} onClose={() => setOpen(null)} onChanged={machines.reload} />}
      {configuring && <MachineConfiguration env={env} onClose={() => { setConfiguring(false); config.state.reload(); }} />}
    </div>
  );
}

function summary(m) {
  const parts = [...(m.roles || []), ...(m.permissions || [])];
  if (!parts.length) return faint("nothing yet");
  return parts.slice(0, 3).join(", ") + (parts.length > 3 ? ` +${parts.length - 3}` : "");
}

function NewMachine({ base, roles, onClose, onCreated }) {
  const [form, setForm] = useState({ name: "", kind: "agent", description: "", roles: [], permissions: [] });
  const [run, busy] = useAction();
  const set = (values) => setForm((f) => ({ ...f, ...values }));
  const create = async () => {
    const made = await run(() => post(`${base}/machines`, { ...form, name: form.name.trim() }, AUTH), "Machine created");
    if (made && made !== true) onCreated(made);
  };
  return (
    <Modal title="New machine" onClose={busy ? () => {} : onClose} footer={<Button variant="primary" disabled={busy || !form.name.trim()} onClick={create}>Create machine</Button>}>
      <div className="flex flex-col gap-4">
        <Field label="What is it?">
          <Segmented options={KINDS} value={form.kind} onChange={(kind) => set({ kind })} />
        </Field>
        <Field label="Name" hint="Something you will recognise in logs, such as support-agent or nightly-report.">
          <input value={form.name} maxLength={120} autoFocus onChange={(e) => set({ name: e.target.value })} placeholder={form.kind === "agent" ? "support-agent" : "nightly-report"} />
        </Field>
        <Field label="Description" optional>
          <input value={form.description} maxLength={500} onChange={(e) => set({ description: e.target.value })} placeholder="What it does" />
        </Field>
        <Field label="Roles" hint="It gets everything these roles allow. Start with the least it needs.">
          <RolePicker value={form.roles} onChange={(r) => set({ roles: r })} roles={roles} />
        </Field>
        <Field label="Extra permissions" optional hint="For example orders:read. Press Enter after each.">
          <TagInput value={form.permissions} onChange={(p) => set({ permissions: p })} placeholder="orders:read" />
        </Field>
      </div>
    </Modal>
  );
}

function MachineSheet({ base, id, roles, onClose, onChanged }) {
  const machine = useApi(`${base}/machines/${id}`, AUTH);
  const [run, busy] = useAction();
  const [making, setMaking] = useState(false);
  const [revealed, setRevealed] = useState(null);
  const [revoking, setRevoking] = useState(null);
  const [removing, setRemoving] = useState(false);
  const [draft, setDraft] = useState(null);
  const m = machine.data;
  const edit = draft || (m ? { description: m.description, roles: m.roles, permissions: m.permissions } : null);
  const reload = () => { machine.reload(); onChanged(); };
  const save = async () => { if (await run(() => patch(`${base}/machines/${id}`, draft, AUTH), "Saved")) { setDraft(null); reload(); } };
  const toggle = async () => { if (await run(() => patch(`${base}/machines/${id}`, { disabled: m.status === "active" }, AUTH), m.status === "active" ? "Machine disabled" : "Machine enabled")) reload(); };
  const revoke = async () => { if (await run(() => del(`${base}/machines/${id}/keys/${revoking.id}`, AUTH), "Key revoked")) { setRevoking(null); reload(); } };
  const remove = async () => { if (await run(() => del(`${base}/machines/${id}`, AUTH), "Machine deleted")) { onChanged(); onClose(); } };
  return (
    <Sheet
      title={m?.name || "Machine"}
      subtitle={m ? `${kindLabel(m.kind)}${m.org ? ` in ${m.org}` : ""}` : ""}
      icon={m ? KIND_ICON[m.kind] : "terminal"}
      onClose={onClose}
      footer={<>
        <Button disabled={busy || !m} onClick={toggle}>{m?.status === "active" ? "Disable" : "Enable"}</Button>
        <Button variant="danger" disabled={busy || !m} onClick={() => setRemoving(true)}>Delete</Button>
      </>}
      changes={draft ? Object.keys(draft).length || 1 : 0} busy={busy} onSave={save} onDiscard={() => setDraft(null)}
    >
      <Loading state={machine}>
        {() => m && (
          <>
            {m.status !== "active" && <Alert tone="warn">This machine is disabled. None of its keys work.</Alert>}
            <Section icon="terminal" title="Machine" description="What it signs in as, and what it is for.">
            <Field label="Client ID" hint="What the machine signs in as. It is not secret.">
              <CopyText text={m.id} />
            </Field>
            <Field label="Description">
              <input value={edit.description} maxLength={500} onChange={(e) => setDraft({ ...edit, description: e.target.value })} />
            </Field>
            </Section>
            <Section icon="policies" title="Access" description="What it may do, through roles and extra permissions.">
            <Field label="Roles">
              <RolePicker value={edit.roles} onChange={(r) => setDraft({ ...edit, roles: r })} roles={roles} />
            </Field>
            <Field label="Extra permissions" optional>
              <TagInput value={edit.permissions} onChange={(p) => setDraft({ ...edit, permissions: p })} placeholder="orders:read" />
            </Field>
            </Section>
            <Card
              icon="keys"
              flush
              title="Keys"
              actions={<Button size="sm" variant="primary" disabled={busy || m.status !== "active"} onClick={() => setMaking(true)}>New key</Button>}
            >
              <Table
                rows={m.key_list || []}
                empty="No keys yet. The machine cannot sign in until you make one."
                columns={[
                  { label: "Name", render: (k) => <b>{k.name || "Unnamed"}</b> },
                  { label: "Key", render: (k) => <code>{k.prefix}…</code> },
                  { label: "Limited to", render: (k) => (k.scopes.length ? k.scopes.join(", ") : faint("everything it can do")) },
                  { label: "Status", render: (k) => <Badge tone={k.status === "active" ? "green" : "yellow"}>{k.status}</Badge> },
                  { label: "Last used", render: (k) => (k.last_used_at ? when(k.last_used_at) : faint("never")) },
                  { label: "Expires", render: (k) => (k.expires_at ? when(k.expires_at) : faint("never")) },
                  { label: "", render: (k) => (k.status === "active" ? <Button size="sm" disabled={busy} onClick={() => setRevoking(k)}>Revoke</Button> : null) },
                ]}
              />
            </Card>
          </>
        )}
      </Loading>
      {making && <NewKey base={base} id={id} onClose={() => setMaking(false)} onCreated={(k) => { setMaking(false); setRevealed(k); reload(); }} />}
      {revealed && (
        <Modal title="Your new key" onClose={() => setRevealed(null)} footer={<Button variant="primary" onClick={() => setRevealed(null)}>Done</Button>}>
          <div className="flex flex-col gap-4">
            <Alert tone="warn">The key is shown once. Copy it now and keep it in a secret store, never in a prompt or a repository.</Alert>
            <Field label="Client ID"><CopyText text={revealed.client_id} /></Field>
            <Field label="Key"><CopyText text={revealed.key} /></Field>
          </div>
        </Modal>
      )}
      {revoking && (
        <Modal title="Revoke this key?" onClose={() => setRevoking(null)} footer={<><Button onClick={() => setRevoking(null)}>Keep it</Button><Button variant="danger" disabled={busy} onClick={revoke}>Revoke key</Button></>}>
          <p className="m-0 text-ui text-muted">Anything using <code>{revoking.prefix}…</code> stops working within a minute. This cannot be undone: make a new key if you need one.</p>
        </Modal>
      )}
      {removing && (
        <Modal title={`Delete ${m?.name}?`} onClose={() => setRemoving(false)} footer={<><Button onClick={() => setRemoving(false)}>Keep it</Button><Button variant="danger" disabled={busy} onClick={remove}>Delete machine</Button></>}>
          <p className="m-0 text-ui text-muted">Its keys are deleted with it and stop working. To pause it instead, use Disable.</p>
        </Modal>
      )}
    </Sheet>
  );
}

function NewKey({ base, id, onClose, onCreated }) {
  const [form, setForm] = useState({ name: "", scopes: [], days: 90 });
  const [run, busy] = useAction();
  const create = async () => {
    const body = { name: form.name.trim(), scopes: form.scopes, ...(form.days ? { expires_in_days: form.days } : {}) };
    const made = await run(() => post(`${base}/machines/${id}/keys`, body, AUTH));
    if (made && made !== true) onCreated(made);
  };
  return (
    <Modal title="New key" onClose={busy ? () => {} : onClose} footer={<Button variant="primary" disabled={busy} onClick={create}>Create key</Button>}>
      <div className="flex flex-col gap-4">
        <Field label="Name" optional hint="Where it will be used, such as production.">
          <input value={form.name} maxLength={120} autoFocus onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="production" />
        </Field>
        <Field label="Limit it to" optional hint="Leave empty for everything the machine can do. You can only narrow, never widen. orders:* covers orders:read.">
          <TagInput value={form.scopes} onChange={(scopes) => setForm({ ...form, scopes })} placeholder="orders:read" />
        </Field>
        <Field label="Lasts" hint="Days. Shorter is safer; make a new key before it ends.">
          <div className="min-w-0 flex items-center gap-2">
            <input type="number" min={0} max={3650} value={form.days} onChange={(e) => setForm({ ...form, days: Math.min(3650, Math.max(0, Number(e.target.value) || 0)) })} style={{ maxWidth: 120 }} />
            <span className="text-muted">days</span>
          </div>
        </Field>
      </div>
    </Modal>
  );
}

function MachineConfiguration({ env, onClose }) {
  const config = useAuthConfig(env);
  const [policy, setPolicy] = useSection(config, "machines");
  const number = (key, low, high, fallback) => (e) => setPolicy({ [key]: Math.min(high, Math.max(low, Number(e.target.value) || fallback)) });
  return (
    <Modal size="large" title="Machine configuration" onClose={config.busy ? () => {} : onClose} changes={config.count} busy={config.busy} onSave={config.save} onDiscard={config.discard}>
      <Loading state={config.state}>
        {() => (
          <Section icon="keys" title="Machines" description="Machines are services and AI agents that call your API as themselves, with roles and keys of their own. They do not borrow a person's access.">
            <Switch checked={policy.enabled} onChange={(v) => setPolicy({ enabled: v })} label="Let this environment have machines" hint="Off, existing keys stop working too." />
            <div className="grid gap-3.5 grid-cols-2">
              <Field label="Machines"><input type="number" min={1} max={1000} value={policy.max_machines} onChange={number("max_machines", 1, 1000, 25)} style={{ maxWidth: 140 }} /></Field>
              <Field label="Keys per machine"><input type="number" min={1} max={50} value={policy.max_keys_per_machine} onChange={number("max_keys_per_machine", 1, 50, 5)} style={{ maxWidth: 140 }} /></Field>
              <Field label="Longest a key may live" hint="Days. 0 lets a key never expire."><input type="number" min={0} max={3650} value={policy.max_days} onChange={number("max_days", 0, 3650, 0)} style={{ maxWidth: 140 }} /></Field>
              <Field label="Sign-in lasts" hint="Minutes a machine's token works before it signs in again."><input type="number" min={1} max={60} value={policy.token_minutes} onChange={number("token_minutes", 1, 60, 15)} style={{ maxWidth: 140 }} /></Field>
            </div>
          </Section>
        )}
      </Loading>
    </Modal>
  );
}
