import { useState } from "react";
import Layout from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import CustomValues from "@/features/settings/CustomValues";
import { Alert, Badge, Button, CopyText, EmptyState, Field, Modal, PageHead, Segmented, Select, Table, useAction, when } from "@/shared/components/ui";
import { del, envPath, patch, post, put, useApi } from "@/app/core/api";

export default function Secrets({ env }) {
  const base = envPath(env, "/secrets");
  const secrets = useApi(base);
  const [editing, setEditing] = useState(null);
  const [rotating, setRotating] = useState(null);
  const [view, setView] = useState(new URLSearchParams(window.location.search).get("view") === "values" ? "values" : "secrets");
  const [run, busy] = useAction();
  return (
    <Layout title="Secrets">
      <PageHead
        title="Secrets"
        description={view === "values" ? "Values your app reads that are not secret, like a store name or a feature switch. Keep anything private in Secrets." : <>Encrypted at rest. Reference them as <code>secret://NAME</code> in settings, webhook headers and block configs. Values are never shown again.</>}
        actions={<>
          <Segmented value={view} onChange={setView} options={[["secrets", "Secrets"], ["values", "Plain values"]]} />
          {view === "secrets" && <Button variant="primary" onClick={() => setEditing({ name: "", value: "", description: "", isNew: true })}>New secret</Button>}
        </>}
      />
      {view === "values" ? <div className="pt-1 pb-6"><CustomValues env={env} /></div> : (
            <Table
              framed
              state={secrets}
              rows={secrets.data?.data}
              search="secrets"
              text={(s) => `${s.name} ${s.description || ""}`}
              filters={[{ any: "Any rotation", of: (s) => (s.due ? "due" : s.rotate_every_days ? "on" : "none"), options: [["due", "Due now"], ["on", "On a schedule"], ["none", "No schedule"]] }]}
              empty={<EmptyState title="No secrets yet" action={<Button onClick={() => setEditing({ name: "", value: "", description: "", isNew: true })}><Icon name="plus" size={14} />New secret</Button>}>Keys, passwords and tokens your flows use. Never shown again once saved.</EmptyState>}
              columns={[
                { label: "Name", render: (s) => <code>{s.name}</code> },
                { label: "Value", render: (s) => <code className="text-faint">{s.preview}</code> },
                { label: "Description", key: "description" },
                { label: "Version", render: (s) => <span className="text-muted">v{s.version}</span> },
                { label: "Rotation", render: (s) => (
                  <span className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 6 }}>
                    <span className="text-muted small text-ui-sm">{s.age_days == null ? "—" : `${s.age_days} day${s.age_days === 1 ? "" : "s"} old`}</span>
                    {s.due && <Badge tone="yellow">due</Badge>}
                    {s.rotate_every_days && !s.due && <span className="text-faint small text-ui-sm">every {s.rotate_every_days}d</span>}
                  </span>
                ) },
                { label: "Updated", render: (s) => `${when(s.updated_at)}${s.updated_by ? ` by ${s.updated_by}` : ""}` },
                { label: "", render: (s) => <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">
                  <Button size="sm" variant={s.due ? "primary" : ""} onClick={() => setRotating(s)}>Rotate</Button>
                  <Button size="sm" onClick={() => setEditing({ ...s, value: "" })}>Replace</Button>
                  <Button size="sm" variant="danger" onClick={async () => { if (confirm(`Delete ${s.name}?`) && await run(() => del(`${base}/${s.name}`), "Deleted")) secrets.reload(); }}>Delete</Button>
                </div> },
              ]}
            />
      )}
      {rotating && <RotateSheet base={base} secret={rotating} onClose={() => setRotating(null)} onDone={() => secrets.reload()} />}
      {editing && <SecretForm base={base} secret={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); secrets.reload(); }} />}
    </Layout>
  );
}

function SecretForm({ base, secret, onClose, onSaved }) {
  const [data, setData] = useState(secret);
  const [run, busy] = useAction();
  return (
    <Modal title={secret.isNew ? "New secret" : `Replace ${secret.name}`} onClose={onClose} changes={1} saveMessage={secret.isNew ? "New secret" : `Replacing ${secret.name}`} busy={busy} canSave={Boolean(data.name && data.value)} onDiscard={onClose} onSave={async () => {
      if (await run(() => put(`${base}/${data.name}`, { value: data.value, description: data.description || "" }), "Secret saved")) onSaved();
    }}>
      <Field label="Name" hint="UPPER_SNAKE_CASE"><input value={data.name} disabled={!secret.isNew} onChange={(e) => setData({ ...data, name: e.target.value.toUpperCase() })} placeholder="STRIPE_API_KEY" /></Field>
      <Field label="Value"><textarea rows={3} value={data.value} onChange={(e) => setData({ ...data, value: e.target.value })} /></Field>
      <Field label="Description"><input value={data.description || ""} onChange={(e) => setData({ ...data, description: e.target.value })} /></Field>
    </Modal>
  );
}

/** Rotate a secret to a value you give or one Pawabase generates; the old value is kept for rollback. */
function RotateSheet({ base, secret, onClose, onDone }) {
  const [mode, setMode] = useState("generate");
  const [value, setValue] = useState("");
  const [every, setEvery] = useState(secret.rotate_every_days || "");
  const [made, setMade] = useState(null);
  const [run, busy] = useAction();
  const rotate = async () => {
    const answer = await run(() => post(`${base}/${secret.name}/rotate`, mode === "generate" ? {} : { value }), "Rotated");
    if (answer && answer !== true) { setMade(answer); onDone(); }
  };
  const remind = async () => { if (await run(() => patch(`${base}/${secret.name}`, { rotate_every_days: Number(every) || 0 }), every ? "Reminder saved" : "Reminder cleared")) onDone(); };
  const rollback = async () => { if (confirm(`Put back the value ${secret.name} had before its last change?`) && await run(() => post(`${base}/${secret.name}/rollback`), "Rolled back")) { onDone(); onClose(); } };
  return (
    <Modal title={`Rotate ${secret.name}`} onClose={onClose} footer={made ? <Button variant="primary" onClick={onClose}>Done</Button> : <Button variant="primary" disabled={busy || (mode === "value" && !value)} onClick={rotate}>Rotate</Button>}>
      <div className="flex flex-col gap-6 pt-1 pb-3 [&>p]:leading-[1.7]">
      {made ? (
        <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5">
          <Alert tone="ok"><b>{secret.name} is now version {made.version}.</b> Everything that reads it picks up the new value within seconds.</Alert>
          {made.value && <Field label="The new value" hint="Shown once. Copy it into the service that needs to know it, then close this."><CopyText text={made.value} /></Field>}
        </div>
      ) : (
        <>
          <p className="text-muted" style={{ margin: 0 }}>Rotating replaces the value and keeps the old one, so a mistake can be undone. Update the other side (a provider, a client) as you rotate.</p>
          <Field label="New value">
            <Select value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="generate">Generate a random value</option>
              <option value="value">I will enter it</option>
            </Select>
          </Field>
          {mode === "value" && <Field label="Value"><textarea rows={3} value={value} onChange={(e) => setValue(e.target.value)} /></Field>}
          <section className="flex flex-col overflow-hidden rounded-card border border-line-strong bg-surface bg-transparent rounded-none p-[20px_0] flex flex-col gap-3.5 border-0 border-b border-b-line [&:last-child]:border-b-0">
            <div className="flex min-h-[46px] items-center justify-between gap-3 border-b border-line bg-raised px-inset py-2 [&_h3]:text-body [&_h3]:font-semibold flex items-start justify-between gap-3 [&_h3]:text-base [&_p]:m-[3px_0_0] [&_p]:text-ui-sm [&_p]:text-muted [&_.row]:shrink-0 [&_>_button]:shrink-0 [&_h3]:font-semibold"><div><h3>Reminder</h3><p>Show this secret as due for rotation after this many days. Leave empty for none.</p></div></div>
            <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5"><input type="number" min={1} value={every} onChange={(e) => setEvery(e.target.value)} placeholder="Days" style={{ maxWidth: 140 }} /><Button disabled={busy} onClick={remind}>Save reminder</Button></div>
          </section>
          {secret.has_previous && (
            <section className="flex flex-col overflow-hidden rounded-card border border-line-strong bg-surface bg-transparent rounded-none p-[20px_0] flex flex-col gap-3.5 border-0 border-b border-b-line [&:last-child]:border-b-0">
              <div className="flex min-h-[46px] items-center justify-between gap-3 border-b border-line bg-raised px-inset py-2 [&_h3]:text-body [&_h3]:font-semibold flex items-start justify-between gap-3 [&_h3]:text-base [&_p]:m-[3px_0_0] [&_p]:text-ui-sm [&_p]:text-muted [&_.row]:shrink-0 [&_>_button]:shrink-0 [&_h3]:font-semibold"><div><h3>Go back</h3><p>Restore the value this secret had before its latest change.</p></div><Button size="sm" disabled={busy} onClick={rollback}>Roll back</Button></div>
            </section>
          )}
        </>
      )}
      </div>
    </Modal>
  );
}
