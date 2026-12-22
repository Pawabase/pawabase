// What happened in your app: every event that was emitted, which flows listen for it, and every flow run.

import { useState } from "react";
import { Select, Badge, Button, Card, Field, JsonInput, Loading, Modal, Status, Table, useAction, when } from "@/shared/components/ui";
import { envPath, post, useApi } from "@/app/core/api";
import EventDetail, { listenerSummary } from "@/features/observability/EventDetail";
import FlowRunDetail from "@/features/observability/FlowRunDetail";

export function EventLog({ env }) {
  const base = envPath(env);
  const [name, setName] = useState("");
  const [open, setOpen] = useState(null);
  const events = useApi(`${base}/events`, { params: { name, limit: 100 }, interval: 5000 });
  return (
    <>
      <Card bleed icon="events" flush title={<input placeholder="Filter by event name, e.g. orders.created" value={name} onChange={(e) => setName(e.target.value)} style={{ width: 340 }} aria-label="Event name" />}>
        <Loading state={events} empty="No events yet.">
          {(data) => <Table rows={data.data} onRowClick={setOpen} columns={[
            { label: "Event", render: (e) => <code>{e.name}</code> },
            { label: "Came from", key: "source" },
            { label: "Caused by", key: "actor" },
            { label: "Handled by", render: (e) => { const { text, failed } = listenerSummary(e); return <span className="inline-flex items-center gap-1.5">{text}{failed > 0 && <Badge tone="red">{failed} failed</Badge>}</span>; } },
            { label: "When", render: (e) => when(e.created_at || e.occurred_at) },
          ]} />}
        </Loading>
      </Card>
      {open && <EventDetail env={env} event={open} onClose={() => setOpen(null)} />}
    </>
  );
}

/** A sender or listener on the event map, in words: ``flow:orders_cancel`` → "Flow orders_cancel", ``{type, target}`` likewise. */
export function partyLabel(party) {
  const kinds = { flow: "Flow", service: "Service", webhook: "Webhook", subscription: "Subscription", realtime: "Realtime", resource: "Table" };
  if (typeof party === "string") {
    const cut = party.indexOf(":");
    return cut < 0 ? party : `${kinds[party.slice(0, cut)] || party.slice(0, cut)} ${party.slice(cut + 1)}`;
  }
  if (party && typeof party === "object") return `${kinds[party.type] || party.type || "Listener"} ${party.target || party.name || ""}`.trim();
  return String(party);
}

export function EventMap({ env }) {
  const graph = useApi(`${envPath(env)}/events-graph`);
  return (
    <Card bleed flush title="Who sends and listens">
      <Loading state={graph} empty="Nothing produces or listens for events yet.">
        {(data) => <Table rows={data.data.map((r) => ({ ...r, id: r.event }))} columns={[
          { label: "Event", render: (r) => <code>{r.event}</code> },
          { label: "Sent by", render: (r) => r.producers.length ? <div className="flex min-w-0 flex-wrap items-center gap-1.5">{r.producers.map((p) => <Badge key={p}>{partyLabel(p)}</Badge>)}</div> : <span className="text-faint">—</span> },
          { label: "Handled by", render: (r) => r.consumers.length ? <div className="flex min-w-0 flex-wrap items-center gap-1.5">{r.consumers.map((c, index) => <Badge key={index} tone="green">{partyLabel(c)}</Badge>)}</div> : <span className="text-faint">Nobody listening</span> },
        ]} />}
      </Loading>
    </Card>
  );
}

export function FlowRuns({ env }) {
  const base = envPath(env);
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState(null);
  const runs = useApi(`${base}/flow-runs`, { params: { status, limit: 100 }, interval: 5000 });
  return (
    <>
      <Card bleed icon="flows" flush title={<Select value={status} onChange={(e) => setStatus(e.target.value)} style={{ width: 160 }} aria-label="Status"><option value="">Every status</option><option value="succeeded">Succeeded</option><option value="failed">Failed</option><option value="running">Running</option></Select>}>
        <Loading state={runs} empty="No flow runs yet.">
          {(data) => <Table rows={data.data} onRowClick={setOpen} columns={[
            { label: "Flow", render: (r) => <b>{r.flow}</b> },
            { label: "Status", render: (r) => <Status value={r.status} /> },
            { label: "Started by", key: "trigger" },
            { label: "Took", render: (r) => (r.duration_ms != null ? `${Math.round(r.duration_ms)} ms` : "—") },
            { label: "Error", render: (r) => r.error && <span className="text-danger text-ui-sm font-medium">{r.error}</span> },
            { label: "When", render: (r) => when(r.created_at) },
          ]} />}
        </Loading>
      </Card>
      {open && <FlowRunDetail env={env} run={open} onClose={() => setOpen(null)} />}
    </>
  );
}

export function EmitEvent({ env, onClose }) {
  const base = envPath(env);
  const [name, setName] = useState("custom.test");
  const [payload, setPayload] = useState({ hello: "world" });
  const [run, busy] = useAction();
  return (
    <Modal title="Send a test event" onClose={onClose} footer={<Button variant="primary" disabled={busy || !name} onClick={async () => { if (await run(() => post(`${base}/events`, { name, payload }), "Event sent")) onClose(); }}>Send</Button>}>
      <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="Data"><JsonInput value={payload} onChange={setPayload} rows={8} /></Field>
    </Modal>
  );
}
