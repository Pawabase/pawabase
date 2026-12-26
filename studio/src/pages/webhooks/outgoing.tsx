import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { Send, Trash2 } from "lucide-react";
import { useState } from "react";
import { tables } from "@/api/tables";
import { changeEndpoint, createEndpoint, deleteEndpoint, deliveries, delivery, outgoing, replayDelivery, rotateEndpoint, testEndpoint, type Delivery, type Endpoint } from "@/api/webhooks";
import { pretty, took } from "@/lib/format";
import { useAction, useList } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Part } from "@/runs/Runs";
import { Button, Code, confirm, Copyable, Dialog, Empty, ErrorNote, Facts, Field, Filter, IconButton, Input, List, Loading, paged, SearchBox, Sheet, State, Switch, Tags, Time, Toolbar, type Tone } from "@/ui";

export const STATES: Record<string, [Tone, string]> = { waiting: ["quiet", "Waiting"], running: ["info", "Sending"], done: ["ok", "Delivered"], failed: ["danger", "Failed"], cancelled: ["quiet", "Cancelled"] };
const Mark = ({ state }: { state: string }) => <State tone={STATES[state]?.[0] ?? "quiet"}>{STATES[state]?.[1] ?? state}</State>;

export function Outgoing({ adding, onAdd }: { adding: boolean; onAdd: (on: boolean) => void }) {
  const url = useUrl();
  const [q, on, open] = [url.get("q"), url.get("on"), url.get("open")];
  const all = useQuery(outgoing({ per_page: 200 }));
  const query = paged({ ...all, data: all.data?.data } as UseQueryResult<Endpoint[]>, url.page, (one) => (!q || `${one.url} ${one.description}`.toLowerCase().includes(q.toLowerCase())) && (!on || String(one.enabled) === on));
  const [secret, setSecret] = useState<string | null>(null);
  const chosen = query.data?.data.find((one) => one.id === open);
  const flip = useAction((one: Endpoint) => changeEndpoint(one.id, { enabled: !one.enabled }), { refresh: [["webhooks", "outgoing"]] });
  return (
    <>
      <Toolbar><SearchBox value={q} onChange={(next) => url.set({ q: next })} placeholder="Search addresses" /><Filter any="On or off" value={on} onChange={(next) => url.set({ on: next })} options={[{ value: "true", label: "On" }, { value: "false", label: "Off" }]} /></Toolbar>
      <List query={query} filters={["q", "on"]} id={(one) => one.id} onOpen={(one) => url.set({ open: one.id, page: url.page })} empty={<Empty icon={Send} title="No webhooks yet" text="Tell another service when something happens here."><Button variant="primary" onClick={() => onAdd(true)}>New webhook</Button></Empty>} columns={[
        { head: "Address", cell: (one) => <span className="flex flex-col leading-tight"><span className="truncate font-medium">{one.url}</span>{one.description && <span className="truncate text-xs text-faint">{one.description}</span>}</span> },
        { head: "Events", cell: (one) => <code className="text-xs text-muted">{one.events.join(", ")}</code> },
        { head: "State", cell: (one) => (!one.enabled ? <State tone="quiet">Off</State> : one.failing_since ? <State tone="danger">Failing</State> : <State tone="ok">On</State>) },
        { head: "Made", cell: (one) => <Time at={one.created_at} /> },
        { head: "On", cell: (one) => <Switch label={<span className="sr-only">On</span>} checked={one.enabled} onChange={() => flip.run(one)} /> },
      ]} />
      {(adding || chosen) && <EndpointSheet key={chosen?.id ?? "+"} one={adding ? undefined : chosen} onSecret={setSecret} onClose={() => { onAdd(false); url.set({ open: null, page: url.page }); }} />}
      {secret && <Dialog title="Signing secret" onClose={() => setSecret(null)} footer={<Button variant="primary" onClick={() => setSecret(null)}>Done</Button>}><p className="text-ui text-muted">The other service checks what we send with this. It is shown once.</p><Copyable text={secret} /></Dialog>}
    </>
  );
}
function EndpointSheet({ one, onClose, onSecret }: { one?: Endpoint; onClose: () => void; onSecret: (secret: string) => void }) {
  const known = useQuery(tables);
  const [form, setForm] = useState({ url: one?.url ?? "https://", events: one?.events ?? [], description: one?.description ?? "", enabled: one?.enabled ?? true });
  const refresh = [["webhooks"]];
  const save = useAction(async () => (one ? void (await changeEndpoint(one.id, form)) : (await createEndpoint(form)).secret), { form: true, refresh, done: "Saved", after: (secret) => { onClose(); if (secret) onSecret(secret); } });
  const test = useAction(() => testEndpoint(one!.id), { refresh, done: "A test is on its way" });
  const rotate = useAction(() => rotateEndpoint(one!.id), { after: (made) => { onClose(); onSecret(made.secret); } });
  const drop = useAction(() => deleteEndpoint(one!.id), { refresh, done: "Deleted", after: onClose });
  const suggest = ["*", ...(known.data ?? []).filter((table) => table.settings.events).flatMap((table) => [`${table.name}.*`, `${table.name}.created`, `${table.name}.updated`, `${table.name}.deleted`]), "auth.*"];
  const valid = /^https?:\/\/[^/\s]+/.test(form.url);
  return (
    <Sheet title={one ? "Webhook" : "New webhook"} submit={one ? "Save" : "Create webhook"} onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!valid || !form.events.length} actions={one && <><IconButton icon={Trash2} label="Delete webhook" onClick={async () => { if (await confirm({ title: "Delete this webhook?", text: one.url, action: "Delete" })) drop.run(); }} /><Button busy={test.busy} onClick={() => test.run()}>Send a test</Button></>}>
      <Field label="Address"><Input autoFocus={!one} type="url" value={form.url} onChange={(event) => setForm({ ...form, url: event.target.value.trim() })} /></Field>
      <Field label="Events" hint="A star stands for anything: orders.*"><Tags value={form.events} onChange={(events) => setForm({ ...form, events })} suggest={suggest} placeholder="orders.created" /></Field>
      <Field label="Description" optional><Input value={form.description} onChange={(event) => setForm({ ...form, description: event.target.value })} /></Field>
      <Switch label="On" checked={form.enabled} onChange={(enabled) => setForm({ ...form, enabled })} />
      {one && <Field label="Signing secret" hint="The old one stops working at once."><Button className="self-start" busy={rotate.busy} onClick={async () => { if (await confirm({ title: "Make a new secret?", text: "The other service refuses what we send until it has the new one.", action: "Make new secret" })) rotate.run(); }}>Make a new one</Button></Field>}
    </Sheet>
  );
}
export function Deliveries() {
  const url = useUrl();
  const [endpoint, state] = [url.get("endpoint"), url.get("state")];
  const all = useQuery(outgoing({ per_page: 200 }));
  const query = useList(deliveries({ endpoint, state, page: url.page }));
  const address = (one: Delivery) => one.url ?? all.data?.data.find((other) => other.id === one.endpoint)?.url ?? one.endpoint;
  return (
    <>
      <Toolbar>
        <Filter className="w-60" any="Any address" value={endpoint} onChange={(next) => url.set({ endpoint: next })} options={(all.data?.data ?? []).map((one) => ({ value: one.id, label: one.url }))} />
        <Filter any="Any state" value={state} onChange={(next) => url.set({ state: next })} options={Object.entries(STATES).map(([value, [, label]]) => ({ value, label }))} />
      </Toolbar>
      <List query={query} filters={["endpoint", "state"]} id={(one) => one.id} onOpen={(one) => url.set({ open: one.id, page: url.page })} empty={<Empty icon={Send} title="Nothing sent yet" />} columns={[
        { head: "When", cell: (one) => <Time at={one.created_at} /> },
        { head: "Event", cell: (one) => <code className="text-xs font-medium">{one.event}</code> },
        { head: "To", cell: (one) => <span className="text-muted">{address(one)}</span> },
        { head: "State", cell: (one) => <Mark state={one.state} /> },
        { head: "Answer", right: true, cell: (one) => one.status ?? "–" },
        { head: "Tries", right: true, cell: (one) => one.attempts },
        { head: "Took", right: true, cell: (one) => took(one.ms) },
      ]} />
      {url.get("open") && <DeliverySheet key={url.get("open")} id={url.get("open")} address={address} onClose={() => url.set({ open: null, page: url.page })} />}
    </>
  );
}
function DeliverySheet({ id, address, onClose }: { id: string; address: (one: Delivery) => string; onClose: () => void }) {
  const { data, error } = useQuery(delivery(id));
  const again = useAction(() => replayDelivery(id), { refresh: [["webhooks"]], done: "Sending again", after: onClose });
  return (
    <Sheet wide title={data?.event ?? "Delivery"} onClose={onClose} actions={data && <Button small busy={again.busy} onClick={() => again.run()}>Send again</Button>}>
      {error ? <ErrorNote error={error} /> : !data ? <Loading /> : <>
        <Facts items={[["State", <Mark state={data.state} />], ["To", address(data)], ["Answer", data.status ?? "–"], ["Tries", data.attempts], ["When", <Time at={data.created_at} />], ["Took", took(data.ms)]]} />
        {data.error && <Part title="Problem"><p className="text-ui text-danger">{data.error}</p></Part>}
        <Part title="Sent"><Code className="max-h-80">{pretty(data.payload) ?? ""}</Code></Part>
        {data.response && <Part title="They answered"><Code plain className="max-h-60">{data.response}</Code></Part>}
      </>}
    </Sheet>
  );
}
