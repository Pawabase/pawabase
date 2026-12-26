import { useQuery } from "@tanstack/react-query";
import { Plus, Radio, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { changesOf, deleteRule, listen, publish, realtimeStats, rules, saveRule, type ChannelRule, type Frame } from "@/api/realtime";
import { tables } from "@/api/tables";
import { count, pretty } from "@/lib/format";
import { describe } from "@/lib/policy";
import { useAction } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { unfinished } from "@/policy/ConditionEditor";
import { WhoPicker } from "@/policy/WhoPicker";
import { Button, Code, confirm, Empty, ErrorNote, Field, Filter, IconButton, Input, List, Page, paged, SearchBox, Select, Sheet, State, Switch, Tabs, Textarea, Toolbar } from "@/ui";

export default function Realtime() {
  const url = useUrl();
  const tab = url.get("tab") || "channels";
  const [open, setOpen] = useState<ChannelRule | "new" | null>(null);
  const now = useQuery(realtimeStats);
  return (
    <Page
      title="Realtime" tabs={<Tabs value={tab} tabs={[{ value: "channels", label: "Channels" }, { value: "live", label: "Live" }]} onChange={(next) => url.set({ tab: next === "channels" ? null : next, q: null })} />}
      actions={<>{now.data && <span className="text-ui text-faint tabular-nums">{count(now.data.connections)} connected, {count(now.data.channels)} channels in use</span>}{tab === "channels" && <Button variant="primary" icon={Plus} onClick={() => setOpen("new")}>New channel</Button>}</>}
    >
      {tab === "live" ? <Live /> : <Channels onOpen={setOpen} />}
      {open && <RuleSheet rule={open === "new" ? undefined : open} onClose={() => setOpen(null)} />}
    </Page>
  );
}
function Channels({ onOpen }: { onOpen: (rule: ChannelRule | "new") => void }) {
  const url = useUrl();
  const query = useQuery(rules);
  const [q, history] = [url.get("q").toLowerCase(), url.get("history")];
  return (
    <>
      <Toolbar><SearchBox value={url.get("q")} onChange={(next) => url.set({ q: next })} placeholder="Search channels" /><Filter any="Messages kept or not" className="w-44" value={history} onChange={(next) => url.set({ history: next })} options={[{ value: "yes", label: "Messages kept" }, { value: "no", label: "Not kept" }]} /></Toolbar>
      <List query={paged(query, url.page, (rule) => rule.pattern.toLowerCase().includes(q) && (!history || (history === "yes") === rule.keep > 0))} filters={["q", "history"]} id={(rule) => rule.pattern} onOpen={onOpen} empty={<Empty icon={Radio} title="No channels yet" text="A channel carries messages between the people in your app."><Button variant="primary" onClick={() => onOpen("new")}>New channel</Button></Empty>} columns={[
        { head: "Channel", cell: (rule) => <code className="text-xs font-medium">{rule.pattern}</code> },
        { head: "Listen", cell: (rule) => <span className="text-muted">{describe(rule.subscribe)}</span> },
        { head: "Send", cell: (rule) => <span className="text-muted">{describe(rule.publish)}</span> },
        { head: "Who is here", cell: (rule) => (rule.presence !== false ? "Shown" : <span className="text-faint">Not shown</span>) },
        { head: "Messages kept", right: true, cell: (rule) => (rule.keep ? count(rule.keep) : <span className="text-faint">None</span>) },
      ]} />
    </>
  );
}
function RuleSheet({ rule, onClose }: { rule?: ChannelRule; onClose: () => void }) {
  const [form, setForm] = useState<ChannelRule>(rule ?? { pattern: "", subscribe: "authenticated", publish: "authenticated", presence: false, history: null, keep: 0, keep_seconds: 86_400, description: "" });
  const set = (change: Partial<ChannelRule>) => setForm({ ...form, ...change });
  const save = useAction(() => saveRule(form), { form: true, refresh: [["channels"], ["policies"]], done: "Saved", after: onClose });
  const drop = useAction(() => deleteRule(rule!.pattern), { refresh: [["channels"]], done: "Deleted", after: onClose });
  const missing = [form.subscribe, form.publish].map((one) => (one === false ? null : unfinished(one))).find(Boolean);
  return (
    <Sheet title={rule ? rule.pattern : "New channel"} onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!form.pattern || !!missing} actions={rule && <IconButton icon={Trash2} label="Delete channel" onClick={async () => { if (await confirm({ title: `Delete ${rule.pattern}?`, text: "Everyone listening is disconnected from it.", action: "Delete" })) drop.run(); }} />}>
      {!rule && <Field label="Name" hint="A star stands for anything: chat:*"><Input autoFocus className="font-mono text-xs" placeholder="chat:*" value={form.pattern} onChange={(event) => set({ pattern: event.target.value.trim() })} /></Field>}
      <Field label="Who can listen"><WhoPicker owner={false} label="Who can listen" value={form.subscribe} onChange={(subscribe) => set({ subscribe })} /></Field>
      <Field label="Who can send"><WhoPicker owner={false} label="Who can send" value={form.publish} onChange={(send) => set({ publish: send })} /></Field>
      {missing && <p className="text-xs text-faint">{missing}</p>}
      <Switch label="Show who is here" checked={form.presence !== false} onChange={(on) => set({ presence: on ? (rule?.presence || null) : false })} />
      <Field label="Messages kept" hint="For people who come later. 0 keeps none."><Input inputMode="numeric" value={String(form.keep)} onChange={(event) => set({ keep: Math.min(1_000, Number(event.target.value.replace(/\D/g, ""))) })} /></Field>
    </Sheet>
  );
}
type Seen = Frame & { n: number; at: Date };
/** Listens to one channel and shows what goes by. The newest 200 are kept. */
function Live() {
  const url = useUrl();
  const given = url.get("channel");
  const [table, setTable] = useState(given.startsWith("resource:") ? given.slice(9) : "");
  const [name, setName] = useState(table ? "" : given);
  const channel = table ? changesOf(table) : name;
  const told = (useQuery(tables).data ?? []).filter((one) => one.exposed && one.settings.events);
  const [state, setState] = useState<"off" | "joining" | "on">("off");
  const [seen, setSeen] = useState<Seen[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [q, setQ] = useState("");
  const stop = useRef<AbortController>(null);
  const n = useRef(0);
  useEffect(() => () => stop.current?.abort(), []);
  const leave = () => { stop.current?.abort(); stop.current = null; setState("off"); };
  const join = () => {
    leave();
    const mine = new AbortController();
    stop.current = mine;
    setError(null); setSeen([]); setState("joining"); url.set({ channel });
    listen(channel, mine.signal, (frame) => {
      if (mine.signal.aborted) return;
      setState("on");
      if (frame.type === "welcome" || frame.type === "pong" || frame.type === "ack") return;
      setSeen((old) => [{ ...frame, n: ++n.current, at: new Date() }, ...old].slice(0, 200));
    }).then(() => { if (stop.current === mine) { setState("off"); setError(new Error("The server closed the connection.")); } }, (reason: unknown) => { if (stop.current === mine) { setState("off"); setError(reason); } });
  };
  const [event, setEvent] = useState("message");
  const [payload, setPayload] = useState('{\n  "text": "Hello"\n}');
  const send = useAction(() => { let body: unknown = payload; try { body = JSON.parse(payload) as unknown; } catch { /* sent as text */ } return publish({ channel, event, payload: body }); }, { form: true });
  const shown = seen.filter((frame) => !q || JSON.stringify(frame).toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
      <div className="flex min-w-0 flex-col gap-3">
        <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); if (state === "off") join(); else leave(); }}>
          <div className="w-52"><Select label="Listen to" disabled={state !== "off"} value={table} onChange={setTable} options={[{ value: "", label: "A channel" }, ...told.map((one) => ({ value: one.name, label: `Changes to ${one.name}` }))]} /></div>
          {!table && <Input aria-label="Channel" className="w-52! font-mono text-xs" placeholder="chat:lobby" value={name} disabled={state !== "off"} onChange={(e) => setName(e.target.value.trim())} />}
          <Button type="submit" variant={state === "off" ? "primary" : "secondary"} disabled={!channel}>{state === "off" ? "Listen" : "Stop"}</Button>
          {state !== "off" && <State tone={state === "on" ? "ok" : "quiet"}>{state === "on" ? "Listening" : "Joining"}</State>}
          {seen.length > 0 && <SearchBox className="ml-auto" value={q} onChange={setQ} placeholder="Search messages" />}
        </form>
        {error != null && <ErrorNote error={error} />}
        <div className="overflow-hidden rounded-card border border-line">
          {shown.length === 0 ? <Empty icon={Radio} title={state === "off" ? "Choose a channel to listen to" : seen.length ? "Nothing matches" : "Nothing yet"} /> : shown.map((frame) => (
            <details key={frame.n} className="border-b border-line last:border-0">
              <summary className="flex h-10 cursor-pointer items-center gap-3 px-4 text-ui hover:bg-hover"><time className="text-faint tabular-nums">{frame.at.toLocaleTimeString()}</time><span className="font-medium">{frame.event ?? frame.type.replaceAll("_", " ")}</span><code className="min-w-0 flex-1 truncate text-xs text-faint">{JSON.stringify(frame.payload ?? "")}</code></summary>
              <div className="px-4 pb-3"><Code className="max-h-80">{pretty(frame.payload ?? { ...frame, at: undefined, n: undefined }) ?? ""}</Code></div>
            </details>
          ))}
        </div>
      </div>
      <form className="flex flex-col gap-4 rounded-card border border-line p-4" onSubmit={(e) => { e.preventDefault(); send.run(); }}>
        <h2 className="text-body">Send a message</h2>
        <Field label="Event"><Input value={event} onChange={(e) => setEvent(e.target.value)} /></Field>
        <Field label="Message"><Textarea mono rows={5} value={payload} onChange={(e) => setPayload(e.target.value)} /></Field>
        {send.error && <ErrorNote error={send.error} />}
        <Button type="submit" busy={send.busy} disabled={!name || !!table || !event}>{name && !table ? `Send to ${name}` : "Choose a channel first"}</Button>
      </form>
    </div>
  );
}
