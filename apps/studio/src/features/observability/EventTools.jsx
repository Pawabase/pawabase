// What happened in your app: every event that was emitted, which flows listen for it, and every flow run.

import { useState } from "react";
import { Select, Badge, Button, Field, JsonInput, Modal, Status, Table, useAction, when } from "@/shared/components/ui";
import { envPath, post, useApi } from "@/app/core/api";
import EventDetail, { listenerSummary } from "@/features/observability/EventDetail";
import FlowRunDetail from "@/features/observability/FlowRunDetail";

export function EventLog({ env }) {
  const base = envPath(env);
  const [name, setName] = useState("");
  const [open, setOpen] = useState(null);
  const events = useApi(`${base}/events`, { params: { name, limit: 100 }, interval: 10000 });
  const graph = useApi(`${base}/events-graph`);
  const names = [...new Set([...(graph.data?.data || []).map((r) => r.event), ...(events.data?.data || []).map((e) => e.name), name])].filter((n) => n && !n.includes("*")).sort();
  return (
    <>
      <Table framed state={events} rows={events.data?.data} search="events" text={(e) => `${e.name} ${e.source || ""} ${e.actor || ""}`} empty={name ? "No events with this name." : "No events yet."}
        filters={[{ any: "Any source", of: (e) => e.source }]}
        tools={<div className="w-[170px]"><Select value={name} onChange={(e) => setName(e.target.value)} aria-label="Event"><option value="">Any event</option>{names.map((n) => <option key={n} value={n}>{n}</option>)}</Select></div>}
        onRowClick={setOpen} columns={[
            { label: "Event", render: (e) => <code>{e.name}</code> },
            { label: "Came from", key: "source" },
            { label: "Caused by", key: "actor" },
            { label: "Handled by", render: (e) => { const { text, failed } = listenerSummary(e); return <span className="inline-flex items-center gap-1.5">{text}{failed > 0 && <Badge tone="red">{failed} failed</Badge>}</span>; } },
            { label: "When", render: (e) => when(e.created_at || e.occurred_at) },
          ]} />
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
        <Table framed state={graph} rows={graph.data?.data.map((r) => ({ ...r, id: r.event }))} search="events" empty="Nothing sends or listens for events yet."
          filters={[{ any: "Any listener", of: (r) => (r.consumers.length ? "heard" : "none"), options: [["heard", "Has a listener"], ["none", "Nobody listening"]] }]} columns={[
          { label: "Event", render: (r) => <code>{r.event}</code> },
          { label: "Sent by", render: (r) => r.producers.length ? <div className="flex min-w-0 flex-wrap items-center gap-1.5">{r.producers.map((p) => <Badge key={p}>{partyLabel(p)}</Badge>)}</div> : <span className="text-faint">—</span> },
          { label: "Handled by", render: (r) => r.consumers.length ? <div className="flex min-w-0 flex-wrap items-center gap-1.5">{r.consumers.map((c, index) => <Badge key={index} tone="green">{partyLabel(c)}</Badge>)}</div> : <span className="text-faint">Nobody listening</span> },
        ]} />
  );
}

export function FlowRuns({ env }) {
  const base = envPath(env);
  const [status, setStatus] = useState("");
  const [open, setOpen] = useState(null);
  const runs = useApi(`${base}/flow-runs`, { params: { status, limit: 100 }, interval: 10000 });
  return (
    <>
      <Table framed state={runs} rows={runs.data?.data} search="runs" text={(r) => `${r.flow} ${r.trigger || ""} ${r.error || ""}`} empty={status ? "No runs match." : "No runs yet."}
        filters={[{ any: "Any flow", of: (r) => r.flow }]}
        tools={<div className="w-[150px]"><Select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status"><option value="">Any status</option><option value="succeeded">Succeeded</option><option value="failed">Failed</option><option value="running">Running</option></Select></div>}
        onRowClick={setOpen} columns={[
            { label: "Flow", render: (r) => <b>{r.flow}</b> },
            { label: "Status", render: (r) => <Status value={r.status} /> },
            { label: "Started by", key: "trigger" },
            { label: "Took", render: (r) => (r.duration_ms != null ? `${Math.round(r.duration_ms)} ms` : "—") },
            { label: "Error", render: (r) => r.error && <span className="text-danger text-ui-sm font-medium">{r.error}</span> },
            { label: "When", render: (r) => when(r.created_at) },
          ]} />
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
