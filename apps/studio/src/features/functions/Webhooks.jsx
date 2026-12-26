import { useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Alert, Button, CopyText, EmptyState, Field, Modal, Switch, Table, TagInput, useAction, when } from "@/shared/components/ui";
import { del, patch, post, useApi } from "@/app/core/api";
import { Work } from "@/features/functions/Events";
import { useEventNames } from "@/features/functions/Triggers";

/** Addresses outside the project that are told about events. */
export default function Webhooks({ adding, onAdd, onAdded }) {
  const webhooks = useApi("/function-webhooks");
  const [open, setOpen] = useState(null);
  const [secret, setSecret] = useState(null);
  const [run, busy] = useAction();
  const one = webhooks.data?.data?.find((w) => w.name === open);
  return <>
    <Table
      framed
      state={webhooks}
      rows={webhooks.data?.data}
      search="webhooks"
      text={(w) => `${w.name} ${w.url} ${w.events.join(" ")}`}
      onRowClick={(w) => setOpen(w.name)}
      filters={[{ any: "Any event", of: (w) => w.events }, { any: "On and off", of: (w) => (w.enabled ? "on" : "off"), options: [["on", "On"], ["off", "Off"]] }]}
      empty={<EmptyState title="No webhooks yet" action={<Button onClick={onAdd}><Icon name="plus" size={14} />New webhook</Button>}>Tell another service when something happens here. To receive one, make a function anyone can call.</EmptyState>}
      columns={[
        { label: "Name", sort: (w) => w.name, render: (w) => <span className="font-medium-plus">{w.name}</span> },
        { label: "Address", sort: (w) => w.url, render: (w) => <code className="block max-w-[340px] truncate">{w.url}</code> },
        { label: "Events", render: (w) => <span className="block max-w-[240px] truncate text-muted">{w.events.join(", ")}</span> },
        { label: "Added", sort: (w) => w.created_at, render: (w) => when(w.created_at) },
        { label: "On", align: "right", render: (w) => <span className="inline-flex" onClick={(e) => e.stopPropagation()}><Switch size="sm" disabled={busy} checked={w.enabled} onChange={async (enabled) => { if (await run(() => patch(`/function-webhooks/${w.name}`, { enabled }), enabled ? "Turned on" : "Turned off")) webhooks.reload(); }} /></span> },
      ]}
    />
    {adding && <WebhookForm onClose={onAdded} onSaved={(made) => { onAdded(); webhooks.reload(); setSecret(made.secret); }} />}
    {one && !secret && <OneWebhook webhook={one} onClose={() => setOpen(null)} reload={webhooks.reload} onSecret={setSecret} />}
    {secret && <Modal size="small" title="Signing secret" onClose={() => setSecret(null)} footer={<Button variant="primary" onClick={() => setSecret(null)}>Done</Button>}>
      <Alert>Copy it now: it is not shown again.</Alert>
      <CopyText text={secret} label="secret" />
    </Modal>}
  </>;
}

function Fields({ url, setUrl, events, setEvents }) {
  const names = useEventNames();
  return <>
    <Field label="Address"><input type="url" className="font-mono" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://example.com/hooks" /></Field>
    <Field label="Events" hint="Press Enter after each. * is every event."><TagInput value={events} onChange={setEvents} suggestions={["*", ...names]} /></Field>
  </>;
}

function WebhookForm({ onClose, onSaved }) {
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [events, setEvents] = useState([]);
  const [run, busy] = useAction();
  const save = () => run(async () => { onSaved(await post("/function-webhooks", { name, url: url.trim(), events })); return true; }, "Webhook added");
  return (
    <Modal title="New webhook" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!name || !url.trim() || !events.length || busy} onClick={save}>Add</Button></>}>
      <Field label="Name"><input autoFocus value={name} onChange={(e) => setName(e.target.value.toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-/, ""))} placeholder="warehouse" /></Field>
      <Fields {...{ url, setUrl, events, setEvents }} />
    </Modal>
  );
}

function OneWebhook({ webhook, onClose, reload, onSecret }) {
  const [tab, setTab] = useState("sent");
  const [url, setUrl] = useState(webhook.url);
  const [events, setEvents] = useState(webhook.events);
  const [run, busy] = useAction();
  const path = `/function-webhooks/${webhook.name}`;
  const changed = url !== webhook.url || events.join() !== webhook.events.join();
  return (
    <Modal
      wide
      title={webhook.name}
      onClose={onClose}
      tabs={[{ value: "sent", label: "Sent" }, { value: "settings", label: "Settings" }]}
      tab={tab}
      onTab={setTab}
      footer={tab === "sent"
        ? <><Button onClick={onClose}>Close</Button><Button variant="primary" busy={busy} onClick={() => run(() => post(`${path}/test`), "Test sent")}>Send a test</Button></>
        : <><Button variant="danger" className="mr-auto" disabled={busy} onClick={async () => { if (confirm(`Delete ${webhook.name}? What it was sent goes with it.`) && await run(() => del(path), "Deleted")) { onClose(); reload(); } }}>Delete</Button>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" busy={busy} disabled={!changed || !events.length || busy} onClick={async () => { if (await run(() => patch(path, { url: url.trim(), events }), "Saved")) reload(); }}>Save</Button></>}
    >
      {tab === "sent" ? <Work kind="webhook" target={webhook.name} /> : <>
        <Fields {...{ url, setUrl, events, setEvents }} />
        <Field label="Signing secret" hint="Each message is signed with it, so the other side can tell it came from you.">
          <div><Button disabled={busy} onClick={() => { if (confirm("Make a new secret? The old one stops working at once.")) run(async () => { onSecret((await post(`${path}/secret`)).secret); return true; }); }}>Make a new secret</Button></div>
        </Field>
      </>}
    </Modal>
  );
}
