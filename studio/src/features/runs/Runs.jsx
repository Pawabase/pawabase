import { useState } from "react";
import { Alert, Button, EmptyState, ErrorNote, Field, Json, Modal, Select, Skeleton, Table, useAction, useToast, when } from "@/shared/components/ui";
import { post, useApi } from "@/app/core/api";
import { Facts, nameOfState, SPANS, State, timeOf, Timeline, Tries, WithChanges } from "@/features/runs/parts";

/** What started a piece of work: an event by its name, or the webhook that came in. */
export const causeOf = (job) => job.started_by.replace(/^webhook:/, "Webhook ").replace(/^(schedule|queue)$/, (word) => word[0].toUpperCase() + word.slice(1));
const receivedState = (m) => (m.refused ? "refused" : m.state || "kept");
const faint = <span className="text-faint">—</span>;
const strong = (text) => <span className="font-medium-plus">{text}</span>;

const FUNCTION = { label: "Function", sort: (j) => j.target, render: (j) => strong(j.target) };
const CAUSE = { label: "Started by", sort: causeOf, render: (j) => <>{causeOf(j)}{j.by_hand && <span className="text-muted">, by hand</span>}</> };
const EVENT = { label: "Event", sort: (j) => j.event_type, render: (j) => <>{strong(j.event_type)}{j.again_of && <span className="text-muted">, replayed</span>}</> };

/** The kinds of run: where they are read, what one is called after, and how a row reads. */
const KINDS = {
  work: { path: "/function-jobs", param: "state", states: ["done", "failed", "waiting", "skipped", "stopped"], stateOf: (j) => j.state, named: (j) => j.target, any: "Any function", why: (j) => j.error, at: (j) => j.created_at, One: Work },
  sent: { path: "/webhook-deliveries", param: "state", states: ["done", "failed", "waiting", "stopped"], stateOf: (j) => j.state, named: (j) => j.target, any: "Any webhook", why: (j) => j.error, at: (j) => j.created_at, One: Sent },
  received: { path: "/received-webhooks", param: "result", states: ["done", "failed", "waiting", "stopped", "kept", "refused"], stateOf: receivedState, named: (m) => m.source, any: "Any webhook", why: (m) => m.refused || m.error, at: (m) => m.at, One: Received },
};

/** What makes a row its own, for each kind. `alone` is when only one webhook or schedule is shown. */
function leading(kind, alone) {
  if (kind === "work") return alone ? [CAUSE] : [FUNCTION, CAUSE];
  if (kind === "sent") return [EVENT, ...(alone ? [] : [{ label: "Webhook", sort: (j) => j.target, render: (j) => j.target }])];
  return [
    { label: "Event", sort: (m) => m.type, render: (m) => (m.type ? strong(m.type) : faint) },
    ...(alone ? [] : [{ label: "Webhook", sort: (m) => m.source, render: (m) => m.source }]),
    { label: "Ran", sort: (m) => m.function || "", render: (m) => m.function || faint },
  ];
}

/**
 * Runs of one kind over time, with filters, each open to its tries, and replays: one, those picked, or all that failed.
 * `only` narrows them (`{ webhook }`, `{ source }`, `{ trigger }`); `actions` go on the right of the filters.
 */
export default function Runs({ kind, only, actions, empty }) {
  const { path, param, states, stateOf, named, any, why, at, One } = KINDS[kind];
  const [state, setState] = useState("");
  const [hours, setHours] = useState("24");
  const [open, setOpen] = useState(null);
  const [picked, setPicked] = useState([]);
  const [run, busy] = useAction();
  const toast = useToast();
  const got = useApi(path, { params: { ...only, [param]: state, limit: 500 }, interval: 5_000 });
  const rows = got.data?.data;
  const canPick = (row) => !["waiting", "running", "refused"].includes(stateOf(row));
  const toggle = (id) => setPicked((now) => (now.includes(id) ? now.filter((one) => one !== id) : [...now, id]));
  const replay = (body) => run(async () => {
    const { count } = await post(`${path}/replay`, body);
    toast(count ? `Replaying ${count}` : "Nothing to replay");
    setPicked([]);
    got.reload();
    return true;
  });
  const span = SPANS.find(([value]) => value === hours)[1];
  const target = kind === "sent" ? { target: only?.webhook } : kind === "received" ? { source: only?.source } : { trigger: only?.trigger };
  const allFailed = () => { if (confirm(`Replay everything that failed in the last ${span}?`)) replay({ ...target, ...(kind !== "received" && { failed: true }), hours: Number(hours) }); };
  return <>
    <Timeline path={path} params={only} hours={hours} onHours={setHours} />
    <Table
      framed
      state={got}
      rows={rows}
      search="runs"
      text={(row) => `${named(row)} ${row.event_type || row.type || ""} ${row.started_by || ""} ${row.key || ""} ${why(row) || ""} ${row.status || ""}`}
      filters={[only ? null : { any, of: named }, kind === "work" ? { any: "Any cause", of: causeOf } : { any: "Any event", of: (row) => row.event_type || row.type || "No name" }].filter(Boolean)}
      tools={<div className="w-[150px]"><Select aria-label="Result" value={state} onChange={(e) => { setState(e.target.value); setPicked([]); }}><option value="">Any result</option>{states.map((one) => <option key={one} value={one}>{nameOfState(one)}</option>)}</Select></div>}
      actions={<>
        {picked.length > 0 ? <Button variant="primary" busy={busy} disabled={busy} onClick={() => replay({ ids: picked })}>Replay {picked.length}</Button> : <Button busy={busy} disabled={busy || !rows?.length} onClick={allFailed}>Replay failed</Button>}
        {actions}
      </>}
      onRowClick={(row) => setOpen(row.id)}
      empty={<EmptyState title={state ? "No runs like that" : "No runs yet"}>{state ? "Choose another result to see the rest." : empty}</EmptyState>}
      columns={[
        { key: "picked", label: "", width: "w-8 pr-0", render: (row) => <input type="checkbox" className="block size-3.5 accent-brand" aria-label="Pick" disabled={!canPick(row)} checked={picked.includes(row.id)} onClick={(e) => e.stopPropagation()} onChange={() => toggle(row.id)} /> },
        ...leading(kind, Boolean(only)),
        { label: "Result", sort: stateOf, render: (row) => <State state={stateOf(row)} attempts={row.attempts} /> },
        ...(kind === "sent" ? [{ label: "Answer", sort: (row) => row.status, render: (row) => row.status || faint }] : []),
        { label: "Tries", sort: (row) => row.attempts || 0, align: "right", render: (row) => row.attempts || faint },
        { label: "Time", sort: (row) => row.ms || 0, align: "right", render: (row) => timeOf(row.ms) },
        { label: "What went wrong", render: (row) => <span className="block max-w-[260px] truncate text-muted" title={why(row) || ""}>{why(row) || ""}</span> },
        { label: "When", sort: (row) => row.id, render: (row) => when(at(row)) },
      ]}
    />
    {open && <One key={open} id={open} onOpen={setOpen} onClose={() => setOpen(null)} reload={got.reload} />}
  </>;
}

/** One run open beside the list: what can be done with it stands below. `again` replays it, `data` is what a replay may change. */
function Open({ got, title, subtitle, waiting, ended, path, again, data, onClose, reload, children }) {
  const [changing, setChanging] = useState(false);
  const [run, busy] = useAction();
  const doing = async (work, said) => { if (await run(work, said)) { got.reload(); reload(); } };
  const start = async (body) => { await post(again, body); got.reload(); reload(); return true; };
  return <>
    <Modal
      title={title}
      subtitle={subtitle}
      onClose={onClose}
      footer={<>
        {waiting && <Button className="mr-auto" disabled={busy} onClick={() => doing(() => post(`${path}/stop`), "Stopped")}>Stop trying</Button>}
        <Button onClick={onClose}>Close</Button>
        {waiting && <Button variant="primary" busy={busy} disabled={busy} onClick={() => doing(() => post(`${path}/now`), "Trying now")}>Try now</Button>}
        {ended && again && <>
          <Button disabled={busy} onClick={() => setChanging(true)}>Replay with changes</Button>
          <Button variant="primary" busy={busy} disabled={busy} onClick={() => run(() => start(), "Started")}>Replay</Button>
        </>}
      </>}
    >
      {got.error ? <ErrorNote error={got.error} /> : !got.data ? <Skeleton /> : children}
    </Modal>
    {changing && <WithChanges data={data} send={(value) => start({ data: value })} onClose={() => setChanging(false)} />}
  </>;
}

const isWaiting = (run) => run?.state === "waiting";
const isOver = (run) => Boolean(run) && !["waiting", "running"].includes(run.state);
const later = (run) => (isWaiting(run) && run.attempts > 0 ? new Date(run.due * 1000).toLocaleString() : null);

/** What a run was repeated from, and as. */
function Repeats({ run, onOpen }) {
  const to = (id, text) => <Button key={id} size="sm" onClick={() => onOpen(id)}>{text}</Button>;
  if (!run.again_of && !run.replays.length) return null;
  return <Field label="Replays"><div className="flex flex-wrap gap-2">{run.again_of && to(run.again_of, "The one before")}{run.replays.map((one) => to(one.id, `${nameOfState(one.state)}, ${when(one.created_at)}`))}</div></Field>;
}

export function Work({ id, onOpen, onClose, reload }) {
  const path = `/function-jobs/${id}`;
  const got = useApi(path, { interval: 5_000 });
  const run = got.data;
  const event = run?.event_id && !run.received_id;
  return (
    <Open {...{ got, path, onClose, reload }} title={run?.target || "Run"} subtitle={run && `${causeOf(run)}, ${when(run.created_at)}`} waiting={isWaiting(run)} ended={isOver(run)} again={`${path}/again`} data={event ? run?.body?.data : run?.body}>
      {run && <>
        {run.state === "skipped" && <Alert tone="warn">{run.error}</Alert>}
        <Facts rows={[["Result", <State key="s" {...run} />], ["Started by", `${causeOf(run)}${run.by_hand ? ", by hand" : ""}`], ["Next try", later(run)]]} />
        <Repeats run={run} onOpen={onOpen} />
        {run.state !== "skipped" && <Field label="Tries"><Tries tries={run.tries} /></Field>}
        {run.body != null && <Field label={event ? "The event" : "What it was given"}><Json value={run.body} /></Field>}
      </>}
    </Open>
  );
}

export function Sent({ id, onOpen, onClose, reload }) {
  const path = `/webhook-deliveries/${id}`;
  const got = useApi(path, { interval: 5_000 });
  const run = got.data;
  return (
    <Open {...{ got, path, onClose, reload }} title={run?.event_type || "Message"} subtitle={run && `To ${run.target}, ${when(run.created_at)}`} waiting={isWaiting(run)} ended={isOver(run)} again={`${path}/again`} data={run?.body?.data}>
      {run && <>
        <Facts rows={[["Result", <State key="s" {...run} />], ["Message id", <code key="i">{run.body.id}</code>], ["Next try", later(run)]]} />
        <Repeats run={run} onOpen={onOpen} />
        <Field label="Tries"><Tries tries={run.tries} /></Field>
        <Field label="What was sent"><Json value={{ id: run.body.id, type: run.body.type, timestamp: run.body.time, data: run.body.data }} /></Field>
      </>}
    </Open>
  );
}

function Received({ id, onClose, reload }) {
  const path = `/received-webhooks/${id}`;
  const got = useApi(path, { interval: 5_000 });
  const m = got.data;
  const last = m?.runs[0];
  return (
    <Open {...{ got, onClose, reload }} path={last && `/function-jobs/${last.id}`} title={m?.type || "Message"} subtitle={m && `To ${m.source}, ${when(m.at)}`} waiting={isWaiting(last)} ended={m && !m.refused && (!last || isOver(last))} again={`${path}/again`} data={m?.data}>
      {m && <>
        <Facts rows={[["Result", <State key="s" state={receivedState(m)} attempts={m.attempts} />], ["Why", m.refused], ["Message id", m.key && <code key="k">{m.key}</code>], ["Next try", later(last)], ["Sent again", m.repeats ? `${m.repeats} more ${m.repeats === 1 ? "time" : "times"}. It ran once.` : null]]} />
        {m.runs.map((one) => (
          <Field key={one.id} label={`${one.target}, ${one.again_of ? "replayed " : ""}${when(one.created_at)}`}>
            <div className="flex flex-col gap-2"><Tries tries={one.tries} />{one.body != null && <Json value={one.body} />}</div>
          </Field>
        ))}
        {!m.refused && <>
          <Field label="What it says"><Json value={m.data} /></Field>
          <Field label="Headers"><Json value={m.headers} /></Field>
        </>}
      </>}
    </Open>
  );
}
