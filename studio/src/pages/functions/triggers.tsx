import { useQuery } from "@tanstack/react-query";
import { CalendarClock, Play, Plus, Trash2, Zap } from "lucide-react";
import { useState } from "react";
import { addTrigger, changeTrigger, functions, removeTrigger, runTrigger, triggers, type Trigger } from "@/api/functions";
import { tables } from "@/api/tables";
import { DAYS, saySchedule, zone, zones } from "@/lib/schedule";
import { useAction } from "@/lib/query";
import { Button, Card, confirm, Empty, ErrorNote, Field, IconButton, Input, Loading, Segmented, Select, Sheet, Switch, Table, Time } from "@/ui";

const REFRESH = (name: string) => [["function", name, "triggers"], ["schedules"]];
export function Triggers({ name }: { name: string }) {
  const { data, error } = useQuery(triggers(name));
  const [open, setOpen] = useState<Trigger | "new" | null>(null);
  const refresh = REFRESH(name);
  const flip = useAction((one: Trigger) => changeTrigger(name, one.id, { enabled: !one.enabled }), { refresh });
  const run = useAction((id: string) => runTrigger(name, id), { refresh: [["runs"]], done: "Started" });
  const drop = useAction((id: string) => removeTrigger(name, id), { refresh, done: "Deleted" });
  return (
    <Card flush title="Triggers" actions={<Button small icon={Plus} onClick={() => setOpen("new")}>Add trigger</Button>}>
      {error ? <div className="p-4"><ErrorNote error={error} /></div> : !data ? <Loading rows={3} /> : data.length === 0 ? <Empty icon={Zap} title="No triggers yet" text="Run it when something happens, or at set times." /> : (
        <Table rows={data} id={(one) => one.id} onOpen={(one) => { if (one.kind === "schedule") setOpen(one); }} columns={[
          { head: "When", cell: (one) => <span className="flex items-center gap-2.5 font-medium">{one.kind === "event" ? <Zap size={15} className="text-faint" /> : <CalendarClock size={15} className="text-faint" />}{one.kind === "event" ? <code className="text-xs">{one.event}</code> : saySchedule(one)}</span> },
          { head: "Next", cell: (one) => (one.kind === "schedule" && one.enabled ? <Time at={one.next_at} /> : <span className="text-faint">–</span>) },
          { head: "On", cell: (one) => <Switch label={<span className="sr-only">On</span>} checked={one.enabled} onChange={() => flip.run(one)} /> },
          { head: "", right: true, className: "w-24", cell: (one) => <span className="inline-flex"><IconButton small icon={Play} label="Run now" busy={run.busy && run.given === one.id} onClick={() => run.run(one.id)} /><IconButton small icon={Trash2} label="Delete trigger" onClick={async () => { if (await confirm({ title: "Delete this trigger?", action: "Delete" })) drop.run(one.id); }} /></span> },
        ]} />
      )}
      {open && <TriggerSheet name={name} trigger={open === "new" ? undefined : open} onClose={() => setOpen(null)} />}
    </Card>
  );
}
type Rhythm = "minutes" | "hour" | "day" | "week" | "month" | "cron";
/** Adds a trigger, or changes a schedule. Without `name` the function is chosen first. */
export function TriggerSheet({ name: given, trigger, onClose, only }: { name?: string; trigger?: Trigger; onClose: () => void; only?: "schedule" }) {
  const [name, setName] = useState(given ?? "");
  const [kind, setKind] = useState<Trigger["kind"]>(trigger?.kind ?? only ?? "event");
  const [table, setTable] = useState("");
  const [change, setChange] = useState("*");
  const [own, setOwn] = useState("");
  const [rhythm, setRhythm] = useState<Rhythm>(trigger ? (trigger.every ? "minutes" : "cron") : "day");
  const [minutes, setMinutes] = useState(trigger?.every?.replace(/m$/, "") ?? "15");
  const [time, setTime] = useState("08:00");
  const [day, setDay] = useState("1");
  const [cron, setCron] = useState(trigger?.cron ?? "0 8 * * *");
  const [timezone, setTimezone] = useState(trigger?.timezone ?? zone);
  const all = useQuery(tables);
  const fns = useQuery({ ...functions({ per_page: 200 }), enabled: !given });
  const [hour, minute] = time.split(":").map(Number);
  const text = rhythm === "hour" ? "0 * * * *" : rhythm === "day" ? `${minute} ${hour} * * *` : rhythm === "week" ? `${minute} ${hour} * * ${day}` : rhythm === "month" ? `${minute} ${hour} ${day} * *` : cron.trim();
  const event = table === "+" ? own.trim() : table && `${table}.${change}`;
  const schedule = rhythm === "minutes" ? { every: /^\d+$/.test(minutes) ? `${minutes}m` : minutes, cron: null } : { cron: text, every: null };
  const ready = !!name && (kind === "event" ? !!event : rhythm === "minutes" ? /^\d+[smhd]?$/.test(minutes) && Number.parseInt(minutes) > 0 : rhythm !== "cron" || cron.trim().split(/\s+/).length === 5);
  const save = useAction(() => {
    const body: Partial<Trigger> = kind === "event" ? { kind, event } : { kind, timezone, ...schedule };
    return trigger ? changeTrigger(name, trigger.id, body) : addTrigger(name, Object.fromEntries(Object.entries(body).filter(([, value]) => value !== null)));
  }, { form: true, refresh: REFRESH(name), done: "Saved", after: onClose });
  const chosen = all.data?.find((one) => one.name === table);
  return (
    <Sheet title={trigger ? "Change schedule" : only ? "New schedule" : "New trigger"} onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!ready}>
      {!given && !trigger && <Field label="Function"><Select value={name} onChange={setName} options={(fns.data?.data ?? []).map((fn) => fn.name)} /></Field>}
      {!trigger && !only && <Segmented label="Kind" value={kind} onChange={setKind} options={[{ value: "event", label: "When something happens" }, { value: "schedule", label: "At set times" }]} />}
      {kind === "event" ? (
        <>
          <Field label="Where" hint={chosen && !chosen.settings.events ? "This table's events are off. Turn them on under its Access tab." : undefined}><Select value={table} onChange={setTable} options={[...(all.data ?? []).map((one) => one.name), { value: "auth", label: "Users" }, { value: "+", label: "Another event…" }]} /></Field>
          {table === "+" ? <Field label="Event"><Input className="font-mono text-xs" placeholder="invoice.paid" value={own} onChange={(e) => setOwn(e.target.value)} /></Field>
            : table === "auth" ? <Field label="What"><Select value={change} onChange={setChange} options={[{ value: "*", label: "Anything" }, { value: "signup", label: "Someone signs up" }, { value: "signin", label: "Someone signs in" }, { value: "deleted", label: "A user is deleted" }]} /></Field>
            : table && <Field label="What"><Select value={change} onChange={setChange} options={[{ value: "*", label: "Any change" }, { value: "created", label: "A row is added" }, { value: "updated", label: "A row changes" }, { value: "deleted", label: "A row is deleted" }]} /></Field>}
        </>
      ) : (
        <>
          <Field label="How often"><Select value={rhythm} onChange={(next) => setRhythm(next as Rhythm)} options={[{ value: "minutes", label: "Every few minutes" }, { value: "hour", label: "Every hour" }, { value: "day", label: "Every day" }, { value: "week", label: "Every week" }, { value: "month", label: "Every month" }, { value: "cron", label: "Cron" }]} /></Field>
          {rhythm === "minutes" && <Field label="Minutes apart"><Input inputMode="numeric" value={minutes} onChange={(e) => setMinutes(e.target.value.trim())} /></Field>}
          {rhythm === "cron" && <Field label="Cron" hint="Minute, hour, day, month, weekday"><Input className="font-mono text-xs" value={cron} onChange={(e) => setCron(e.target.value)} /></Field>}
          {rhythm === "week" && <Field label="Day"><Select value={day} onChange={setDay} options={DAYS.map((label, i) => ({ value: String(i), label }))} /></Field>}
          {rhythm === "month" && <Field label="Day of the month"><Select value={day} onChange={setDay} options={Array.from({ length: 28 }, (_, i) => String(i + 1))} /></Field>}
          {["day", "week", "month"].includes(rhythm) && <Field label="At"><Input type="time" value={time} onChange={(e) => e.target.value && setTime(e.target.value)} /></Field>}
          {rhythm !== "minutes" && <Field label="Time zone"><Select value={timezone} onChange={setTimezone} options={zones.includes(timezone) ? zones : [timezone, ...zones]} /></Field>}
        </>
      )}
    </Sheet>
  );
}
