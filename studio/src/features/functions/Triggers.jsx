import { useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Button, EmptyState, Field, JsonInput, Modal, Segmented, Select, Switch, Table, until, useAction, when } from "@/shared/components/ui";
import { del, patch, post, useApi } from "@/app/core/api";

export const CLOCK = [
  ["*/15 * * * *", "Every 15 minutes"], ["0 * * * *", "Every hour"], ["0 9 * * *", "Every day at 09:00"], ["0 9 * * 1-5", "Weekdays at 09:00"],
  ["0 9 * * 1", "Mondays at 09:00"], ["0 0 1 * *", "The first of each month"],
];
const SPANS = [[86_400, "day"], [3_600, "hour"], [60, "minute"]];
const HERE = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
const ZONES = Intl.supportedValuesOf?.("timeZone") || [];
const at = (seconds) => new Date(seconds * 1000).toISOString();

/** When a trigger starts its function, in words. */
export function wordsOf(trigger) {
  if (trigger.kind === "event") return trigger.event;
  if (trigger.every) {
    const [size, name] = SPANS.find(([one]) => trigger.every % one === 0) || [1, "second"];
    const count = trigger.every / size;
    return count === 1 ? `Every ${name}` : `Every ${count} ${name}s`;
  }
  return CLOCK.find(([cron]) => cron === trigger.cron)?.[1] || trigger.cron;
}

/** The events a project sends: its tables' and its users'. Any other name can be typed. */
export function useEventNames() {
  const tables = useApi("/resources", { keep: 60_000 });
  return ["user.created", "user.updated", "user.deleted", "session.created", ...(tables.data?.data || []).flatMap(({ name }) => [`${name}.created`, `${name}.updated`, `${name}.deleted`, `${name}.*`])];
}

/** What starts functions: every schedule of the project, or everything that starts *name*. `onOpen(id)` opens a schedule on a page of its own. */
export default function Triggers({ name, adding, onAdd, onAdded, onOpen }) {
  const triggers = useApi("/triggers", { params: name ? { function: name } : undefined, interval: 30_000 });
  const [editing, setEditing] = useState(null);
  const [run, busy] = useAction();
  const rows = triggers.data?.data?.filter((t) => name || t.kind === "schedule");
  const what = name ? "triggers" : "schedules";
  const close = () => { setEditing(null); onAdded(); };
  const doing = async (work, said) => { if (await run(work, said)) triggers.reload(); };
  return <>
    <Table
      framed
      state={triggers}
      rows={rows}
      search={what}
      text={(t) => `${t.function} ${wordsOf(t)}`}
      onRowClick={(t) => (onOpen && t.kind === "schedule" ? onOpen(t.id) : setEditing(t))}
      filters={[
        name ? { any: "Any kind", of: (t) => t.kind, options: [["event", "Events"], ["schedule", "Schedules"]] } : { any: "Any function", of: (t) => t.function },
        { any: "On and off", of: (t) => (t.enabled ? "on" : "off"), options: [["on", "On"], ["off", "Off"]] },
      ]}
      empty={<EmptyState title={name ? "Nothing starts it yet" : "No schedules yet"} action={<Button onClick={onAdd}><Icon name="plus" size={14} />{name ? "New trigger" : "New schedule"}</Button>}>
        {name ? "Run it when a row changes, when someone signs up, or by the clock." : "Run a function every hour, every morning, or whenever you need it."}
      </EmptyState>}
      columns={[
        { label: "Runs", sort: wordsOf, render: (t) => <span className="font-medium-plus">{wordsOf(t)}</span> },
        ...(name ? [{ label: "Kind", sort: (t) => t.kind, render: (t) => (t.kind === "event" ? "Event" : "Schedule") }] : [{ label: "Function", sort: (t) => t.function, render: (t) => t.function }]),
        { label: "Last run", sort: (t) => t.last_at || 0, render: (t) => (t.last_at ? when(at(t.last_at)) : <span className="text-faint">—</span>) },
        { label: "Next run", sort: (t) => t.next_at || 0, render: (t) => (t.enabled && t.next_at ? until(at(t.next_at)) : <span className="text-faint">—</span>) },
        { label: "On", align: "right", render: (t) => <span className="inline-flex" onClick={(e) => e.stopPropagation()}><Switch size="sm" disabled={busy} checked={t.enabled} onChange={(enabled) => doing(() => patch(`/triggers/${t.id}`, { enabled }), enabled ? "Turned on" : "Turned off")} /></span> },
      ]}
    />
    {(adding || editing) && <TriggerForm name={name} trigger={editing} onClose={close} onSaved={() => { close(); triggers.reload(); }} />}
  </>;
}

export function TriggerForm({ name, trigger, onClose, onSaved }) {
  const functions = useApi(name || trigger ? null : "/functions");
  const events = useEventNames();
  const [run, busy] = useAction();
  const [target, setTarget] = useState(name || trigger?.function || "");
  const [kind, setKind] = useState(trigger?.kind || (name ? "event" : "schedule"));
  const [event, setEvent] = useState(trigger?.event || "");
  const [cron, setCron] = useState(trigger?.cron || "0 9 * * *");
  const [every, setEvery] = useState(trigger?.every ? String(trigger.every / 60) : "5");
  const [clock, setClock] = useState(trigger?.every ? "every" : trigger && !CLOCK.some(([c]) => c === trigger.cron) ? "own" : trigger?.cron || "0 9 * * *");
  const [timezone, setTimezone] = useState(trigger?.timezone || HERE);
  const [data, setData] = useState(trigger?.data ?? {});
  const scheduled = kind === "schedule";
  const body = scheduled
    ? { kind, ...(clock === "every" ? { every: Math.round(Number(every) * 60) } : { cron: cron.trim() }), timezone, data }
    : { kind, event: event.trim() };
  const ready = target && (scheduled ? (clock === "every" ? Number(every) >= 1 : cron.trim().split(/\s+/).length === 5) : event.trim());
  const save = async () => { if (await run(() => (trigger ? patch(`/triggers/${trigger.id}`, body) : post(`/functions/${target}/triggers`, body)), "Saved")) onSaved(); };
  const pick = (value) => { setClock(value); if (value !== "every" && value !== "own") setCron(value); };
  return (
    <Modal
      title={trigger ? wordsOf(trigger) : name ? "New trigger" : "New schedule"}
      onClose={onClose}
      footer={<>
        {trigger && <Button variant="danger" className="mr-auto" disabled={busy} onClick={async () => { if (confirm("Remove this? The function stays.") && await run(() => del(`/triggers/${trigger.id}`), "Removed")) onSaved(); }}>Remove</Button>}
        {trigger && scheduled && name && <Button disabled={busy} onClick={() => run(() => post(`/triggers/${trigger.id}/run`), "Started")}>Run now</Button>}
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" busy={busy} disabled={!ready || busy} onClick={save}>Save</Button>
      </>}
    >
      {!name && !trigger && <Field label="Function"><Select value={target} onChange={(e) => setTarget(e.target.value)}><option value="">Choose a function</option>{(functions.data?.data || []).map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}</Select></Field>}
      {name && !trigger && <Field label="Start it"><Segmented value={kind} onChange={setKind} options={[["event", "When something happens"], ["schedule", "By the clock"]]} /></Field>}
      {scheduled ? <>
        <Field label="Runs"><Select value={clock} onChange={(e) => pick(e.target.value)}>
          {CLOCK.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          <option value="every">Every few minutes</option>
          <option value="own">My own cron expression</option>
        </Select></Field>
        {clock === "every" && <Field label="Minutes between runs"><input type="number" min={1} value={every} onChange={(e) => setEvery(e.target.value)} /></Field>}
        {clock === "own" && <Field label="Cron expression" hint="Minute, hour, day of month, month, day of week"><input className="font-mono" value={cron} onChange={(e) => setCron(e.target.value)} placeholder="0 9 * * 1" /></Field>}
        {clock !== "every" && <Field label="Time zone"><input list="fn-zones" value={timezone} onChange={(e) => setTimezone(e.target.value)} /><datalist id="fn-zones">{ZONES.map((zone) => <option key={zone} value={zone} />)}</datalist></Field>}
        <Field label="What it is given" hint="The function reads it as the request's body." optional><JsonInput rows={4} value={data} onChange={setData} /></Field>
      </> : <EventField value={event} onChange={setEvent} events={events} />}
    </Modal>
  );
}

export function EventField({ value, onChange, events, label = "Event" }) {
  return <Field label={label} hint="orders.* is every change to orders."><input className="font-mono" list="fn-events" value={value} onChange={(e) => onChange(e.target.value)} placeholder="orders.created" /><datalist id="fn-events">{events.map((event) => <option key={event} value={event} />)}</datalist></Field>;
}
