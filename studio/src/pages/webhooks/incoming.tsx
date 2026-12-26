import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { Inbox, Trash2 } from "lucide-react";
import { useState } from "react";
import { functions } from "@/api/functions";
import { changeSource, createSource, deleteSource, incoming, KINDS, message, received, replayReceived, type Kind, type Received, type Source } from "@/api/webhooks";
import { useConnection } from "@/lib/connection";
import { pretty } from "@/lib/format";
import { useAction, useList } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Part } from "@/runs/Runs";
import { Button, Code, confirm, Copyable, Empty, ErrorNote, Facts, Field, Filter, IconButton, Input, List, Loading, paged, Password, SearchBox, Select, Sheet, State, Time, Toolbar, type Tone } from "@/ui";

const STATES: Record<string, [Tone, string]> = { waiting: ["quiet", "Waiting"], running: ["info", "Running"], done: ["ok", "Handled"], failed: ["danger", "Failed"], refused: ["danger", "Refused"], cancelled: ["quiet", "Cancelled"], accepted: ["ok", "Accepted"] };
export function Incoming({ adding, onAdd }: { adding: boolean; onAdd: (on: boolean) => void }) {
  const url = useUrl();
  const base = useConnection().url;
  const [q, kind] = [url.get("q"), url.get("kind")];
  const all = useQuery(incoming({ per_page: 200 }));
  const query = paged({ ...all, data: all.data?.data } as UseQueryResult<Source[]>, url.page, (one) => one.name.includes(q.toLowerCase()) && (!kind || one.kind === kind));
  const chosen = query.data?.data.find((one) => one.name === url.get("open"));
  return (
    <>
      <Toolbar><SearchBox value={q} onChange={(next) => url.set({ q: next })} placeholder="Search addresses" /><Filter any="From anyone" value={kind} onChange={(next) => url.set({ kind: next })} options={Object.entries(KINDS).map(([value, label]) => ({ value, label }))} /></Toolbar>
      <List query={query} filters={["q", "kind"]} id={(one) => one.name} onOpen={(one) => url.set({ open: one.name, page: url.page })} empty={<Empty icon={Inbox} title="No addresses yet" text="Give another service an address here, and choose the function that handles what it sends."><Button variant="primary" onClick={() => onAdd(true)}>New address</Button></Empty>} columns={[
        { head: "Name", cell: (one) => <span className="font-medium">{one.name}</span> },
        { head: "Checked as", cell: (one) => <span className="text-muted">{KINDS[one.kind] ?? one.kind}</span> },
        { head: "Runs", cell: (one) => one.function ?? <span className="text-faint">Nothing yet</span> },
        { head: "Last received", cell: (one) => <Time at={one.last_at} /> },
        { head: "Address", cell: (one) => <code className="text-xs text-faint">{one.url ?? `${base}/webhooks/v1/${one.name}`}</code> },
      ]} />
      {(adding || chosen) && <SourceSheet key={chosen?.name ?? "+"} one={adding ? undefined : chosen} base={base} onClose={() => { onAdd(false); url.set({ open: null, page: url.page }); }} />}
    </>
  );
}
function SourceSheet({ one, base, onClose }: { one?: Source; base: string; onClose: () => void }) {
  const fns = useQuery(functions({ per_page: 200 }));
  const [form, setForm] = useState({ name: one?.name ?? "", kind: one?.kind ?? ("standard" as Kind), secret: "", function: one?.function ?? "" });
  const body = { kind: form.kind, function: form.function || null, ...(form.secret && { secret: form.secret }) };
  const save = useAction(() => (one ? changeSource(one.name, body) : createSource({ name: form.name, ...body })), { form: true, refresh: [["webhooks"]], done: "Saved", after: onClose });
  const drop = useAction(() => deleteSource(one!.name), { refresh: [["webhooks"]], done: "Deleted", after: onClose });
  const needs = form.kind !== "none" && !form.secret && (!one || one.kind === "none");
  return (
    <Sheet title={one ? one.name : "New address"} onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!form.name || needs} actions={one && <IconButton icon={Trash2} label="Delete address" onClick={async () => { if (await confirm({ title: `Delete ${one.name}?`, text: "What the other service sends is refused from then on.", action: "Delete" })) drop.run(); }} />}>
      {!one && <Field label="Name"><Input autoFocus placeholder="paystack" value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value.toLowerCase().replace(/[^a-z0-9-_]+/g, "-") })} /></Field>}
      {form.name && <Field label="Address to give them"><Copyable text={one?.url ?? `${base}/webhooks/v1/${form.name}`} /></Field>}
      <Field label="Who sends it" hint={form.kind === "none" ? "Anyone who knows the address can send." : "What they send is checked with the secret."}><Select value={form.kind} onChange={(kind) => setForm({ ...form, kind: kind as Kind })} options={Object.entries(KINDS).map(([value, label]) => ({ value, label }))} /></Field>
      {form.kind !== "none" && <Field label="Secret"><Password autoComplete="new-password" placeholder={one && one.kind !== "none" ? "Kept. Type to replace it." : "From their settings"} value={form.secret} onChange={(event) => setForm({ ...form, secret: event.target.value.trim() })} /></Field>}
      <Field label="Function that handles it" optional><Select value={form.function} onChange={(name) => setForm({ ...form, function: name })} options={[{ value: "", label: "None" }, ...(fns.data?.data ?? []).map((fn) => fn.name)]} /></Field>
    </Sheet>
  );
}
export function ReceivedList() {
  const url = useUrl();
  const [source, state] = [url.get("source"), url.get("state")];
  const all = useQuery(incoming({ per_page: 200 }));
  const query = useList(received({ source, state, page: url.page }));
  const [open, setOpen] = useState<Received | null>(null);
  return (
    <>
      <Toolbar>
        <Filter any="Any address" value={source} onChange={(next) => url.set({ source: next })} options={(all.data?.data ?? []).map((one) => one.name)} />
        <Filter any="Any state" value={state} onChange={(next) => url.set({ state: next })} options={["waiting", "done", "failed", "refused"].map((value) => ({ value, label: STATES[value]![1] }))} />
      </Toolbar>
      <List query={query} filters={["source", "state"]} id={(one) => one.id} onOpen={setOpen} empty={<Empty icon={Inbox} title="Nothing received yet" />} columns={[
        { head: "When", cell: (one) => <Time at={one.at} /> },
        { head: "Address", cell: (one) => <span className="font-medium">{one.source}</span> },
        { head: "Event", cell: (one) => <code className="text-xs text-muted">{one.event ?? "–"}</code> },
        { head: "State", cell: mark },
        { head: "Problem", cell: (one) => <span className="text-faint">{one.error}</span> },
      ]} />
      {open && <ReceivedSheet one={open} onClose={() => setOpen(null)} />}
    </>
  );
}
const mark = (one: Received) => <State tone={STATES[one.state]?.[0] ?? "quiet"}>{STATES[one.state]?.[1] ?? one.state}</State>;
function ReceivedSheet({ one, onClose }: { one: Received; onClose: () => void }) {
  const { data, error } = useQuery(message(one.id));
  const again = useAction(() => replayReceived(one.id), { refresh: [["webhooks"], ["runs"]], done: "Handled again", after: onClose });
  return (
    <Sheet wide title={one.source} onClose={onClose} actions={<Button small busy={again.busy} disabled={one.state === "refused"} onClick={() => again.run()}>Handle again</Button>}>
      <Facts items={[["State", mark(one)], ["Event", one.event ?? "–"], ["When", <Time at={one.at} />], ["From", one.ip ?? "–"]]} />
      {one.error && <Part title="Problem"><p className="text-ui text-danger">{one.error}</p></Part>}
      {error ? <ErrorNote error={error} /> : !data ? <Loading rows={4} /> : (
        <>
          <Part title="Headers"><Code plain className="max-h-48">{Object.entries(data.headers ?? {}).map(([name, value]) => `${name}: ${value}`).join("\n")}</Code></Part>
          <Part title="Body"><Code className="max-h-96">{pretty(data.body) ?? ""}</Code></Part>
        </>
      )}
    </Sheet>
  );
}
