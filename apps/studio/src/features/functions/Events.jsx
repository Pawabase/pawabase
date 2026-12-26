import { useState } from "react";
import { Badge, Button, Empty, EmptyState, ErrorNote, Field, Json, JsonInput, Modal, Segmented, Select, Skeleton, Table, useAction, when } from "@/shared/components/ui";
import { post, useApi } from "@/app/core/api";
import { EventField, useEventNames } from "@/features/functions/Triggers";

const STATES = { waiting: ["Waiting", "neutral"], running: ["Running", "info"], done: ["Done", "ok"], failed: ["Failed", "danger"] };
const KINDS = { function: "Function", webhook: "Webhook" };

/** Who an event is because of: a person's email, a function by its name, or one of the project's keys. */
const causedBy = (actor) => (!actor ? "" : actor.startsWith("key:") ? "An API key" : actor.replace(/^function:/, ""));

export function State({ job }) {
  const [label, tone] = STATES[job.state] || [job.state, "neutral"];
  return job.state === "waiting" && job.attempts > 0 ? <Badge tone="warn">Trying again</Badge> : <Badge tone={tone}>{label}</Badge>;
}

/** What happened in the project, and the work that runs on its own because of it. */
export default function Events({ sending, onSent }) {
  const [view, setView] = useState("events");
  const tabs = <Segmented value={view} onChange={setView} options={[["events", "Events"], ["work", "Work"]]} />;
  return <>
    {view === "events" ? <Happened tabs={tabs} /> : <Work tabs={tabs} />}
    {sending && <Send onClose={onSent} />}
  </>;
}

function Happened({ tabs }) {
  const [started, setStarted] = useState("");
  const [open, setOpen] = useState(null);
  const events = useApi("/function-events", { params: { started, limit: 500 }, interval: 10_000 });
  return <>
    <Table
      framed
      state={events}
      rows={events.data?.data}
      search="events"
      text={(e) => `${e.type} ${causedBy(e.actor)} ${e.subject || ""}`}
      filters={[{ any: "Any event", of: (e) => e.type }]}
      tools={<div className="w-[170px]"><Select aria-label="What it started" value={started} onChange={(e) => setStarted(e.target.value)}><option value="">Any result</option><option value="yes">Started something</option><option value="no">Started nothing</option></Select></div>}
      actions={tabs}
      onRowClick={(e) => setOpen(e.id)}
      empty={<EmptyState title="No events yet">Every row that is added, changed or deleted shows here, with everyone who signs up.</EmptyState>}
      columns={[
        { label: "Event", sort: (e) => e.type, render: (e) => <span className="font-medium-plus">{e.type}</span> },
        { label: "Caused by", sort: (e) => causedBy(e.actor), render: (e) => <span className="block max-w-[260px] truncate text-muted">{causedBy(e.actor) || "—"}</span> },
        { label: "Started", sort: (e) => e.started, align: "right", render: (e) => <span className={e.started ? "" : "text-faint"}>{e.started}</span> },
        { label: "When", sort: (e) => e.at, render: (e) => when(e.at) },
      ]}
    />
    {open && <OneEvent id={open} onClose={() => setOpen(null)} />}
  </>;
}

function OneEvent({ id, onClose }) {
  const event = useApi(`/function-events/${encodeURIComponent(id)}`, { interval: 5_000 });
  const e = event.data;
  return (
    <Modal title={e?.type || "Event"} subtitle={e && when(e.at)} onClose={onClose} footer={<Button onClick={onClose}>Close</Button>}>
      {event.error ? <ErrorNote error={event.error} /> : !e ? <Skeleton /> : <>
        {e.note && <p className="m-0 text-ui-sm text-warn">{e.note}</p>}
        <Field label="What it started">{e.work.length ? <div className="rounded-lg border border-line">{e.work.map((job) => <Job key={job.id} job={job} reload={event.reload} />)}</div> : <Empty>Nothing was waiting for it.</Empty>}</Field>
        <Field label="What it says"><Json value={e.data} /></Field>
      </>}
    </Modal>
  );
}

function Job({ job, reload }) {
  return (
    <div className="flex items-center gap-3 border-b border-line px-3 py-2 last:border-b-0">
      <div className="min-w-0 flex-1"><div className="truncate text-ui font-medium-plus">{job.target}</div>{job.error && <div className="truncate text-ui-sm text-danger" title={job.error}>{job.error}</div>}</div>
      <State job={job} />
      <Again job={job} reload={reload} />
    </div>
  );
}

function Again({ job, reload }) {
  const [run, busy] = useAction();
  if (!["done", "failed"].includes(job.state)) return null;
  return <Button size="sm" busy={busy} onClick={async (e) => { e.stopPropagation(); if (await run(() => post(`/function-jobs/${job.id}/again`), "Started again")) reload(); }}>Run again</Button>;
}

/** Everything that ran, or waits to run, without being called. *target* narrows it to one webhook. */
export function Work({ tabs, kind, target }) {
  const [state, setState] = useState("");
  const jobs = useApi("/function-jobs", { params: { state, kind, target, limit: 500 }, interval: 5_000 });
  return (
    <Table
      framed
      state={jobs}
      rows={jobs.data?.data}
      search={target ? "deliveries" : "work"}
      text={(j) => `${j.target} ${j.started_by} ${j.error || ""}`}
      filters={target ? [{ any: "Any event", of: (j) => j.started_by }] : [{ any: "Any kind", of: (j) => j.kind, options: Object.entries(KINDS) }, { any: "Any cause", of: (j) => j.started_by }]}
      tools={<div className="w-[150px]"><Select aria-label="State" value={state} onChange={(e) => setState(e.target.value)}><option value="">Any state</option>{Object.entries(STATES).map(([key, [label]]) => <option key={key} value={key}>{label}</option>)}</Select></div>}
      actions={tabs}
      empty={<EmptyState title={target ? "Nothing sent yet" : "No work yet"}>{target ? "Each event it is told about shows here, with the answer." : "What events, schedules and your code's queue start shows here."}</EmptyState>}
      columns={[
        ...(target ? [] : [{ label: "Runs", sort: (j) => j.target, render: (j) => <span className="font-medium-plus">{j.target}</span> }, { label: "Kind", sort: (j) => j.kind, render: (j) => KINDS[j.kind] }]),
        { label: target ? "Event" : "Started by", sort: (j) => j.started_by, render: (j) => j.started_by },
        { label: "State", sort: (j) => j.state, render: (j) => <State job={j} /> },
        { label: "Tries", sort: (j) => j.attempts, align: "right", render: (j) => j.attempts },
        { label: "What went wrong", render: (j) => <span className="block max-w-[260px] truncate text-muted" title={j.error || ""}>{j.error || ""}</span> },
        { label: "When", sort: (j) => j.id, render: (j) => when(j.created_at) },
        { label: "", align: "right", render: (j) => <Again job={j} reload={jobs.reload} /> },
      ]}
    />
  );
}

function Send({ onClose }) {
  const events = useEventNames();
  const [type, setType] = useState("");
  const [data, setData] = useState({});
  const [run, busy] = useAction();
  const send = async () => { if (await run(() => post("/function-events", { type: type.trim(), data }), "Sent")) onClose(); };
  return (
    <Modal title="Send an event" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!type.trim() || busy} onClick={send}>Send</Button></>}>
      <EventField label="Name" value={type} onChange={setType} events={events.filter((name) => !name.endsWith("*"))} />
      <Field label="What it says"><JsonInput rows={8} value={data} onChange={setData} /></Field>
    </Modal>
  );
}
