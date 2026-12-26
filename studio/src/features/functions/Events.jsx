import { useState } from "react";
import { Button, Empty, EmptyState, ErrorNote, Field, Json, JsonInput, Modal, Select, Skeleton, Table, useAction, when } from "@/shared/components/ui";
import { post, useApi } from "@/app/core/api";
import { Sent, Work } from "@/features/runs/Runs";
import { State } from "@/features/runs/parts";
import { EventField, useEventNames } from "@/features/functions/Triggers";

/** Who an event is because of: a person's email, a function by its name, or one of the project's keys. */
const causedBy = (actor) => (!actor ? "" : actor.startsWith("key:") ? "An API key" : actor.replace(/^function:/, ""));

/** What happened in the project, and the runs it started. */
export default function Events({ sending, onSent }) {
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
    {sending && <Send onClose={onSent} />}
  </>;
}

function OneEvent({ id, onClose }) {
  const event = useApi(`/function-events/${encodeURIComponent(id)}`, { interval: 5_000 });
  const [open, setOpen] = useState(null);
  const One = open?.kind === "webhook" ? Sent : Work;
  const e = event.data;
  if (open) return <One key={open.id} id={open.id} onOpen={(id) => setOpen({ ...open, id })} onClose={() => setOpen(null)} reload={event.reload} />;
  return (
    <Modal title={e?.type || "Event"} subtitle={e && when(e.at)} onClose={onClose} footer={<Button onClick={onClose}>Close</Button>}>
      {event.error ? <ErrorNote error={event.error} /> : !e ? <Skeleton /> : <>
        {e.note && <p className="m-0 text-ui-sm text-warn">{e.note}</p>}
        <Field label="What it started">{e.work.length ? <div className="rounded-lg border border-line">{e.work.map((job) => <Job key={job.id} job={job} onOpen={() => setOpen(job)} />)}</div> : <Empty>Nothing was waiting for it.</Empty>}</Field>
        <Field label="What it says"><Json value={e.data} /></Field>
      </>}
    </Modal>
  );
}

function Job({ job, onOpen }) {
  return (
    <button type="button" onClick={onOpen} className="flex w-full cursor-pointer items-center gap-3 border-0 border-b border-line bg-transparent px-3 py-2 text-left last:border-b-0 hover:bg-hover">
      <span className="min-w-0 flex-1"><span className="block truncate text-ui font-medium-plus">{job.kind === "webhook" ? `Webhook ${job.target}` : job.target}</span>{job.error && <span className="block truncate text-ui-sm text-danger" title={job.error}>{job.error}</span>}</span>
      <State {...job} />
    </button>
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
