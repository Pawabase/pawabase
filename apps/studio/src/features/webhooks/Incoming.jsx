import { useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Alert, Button, Empty, EmptyState, ErrorNote, Field, Json, Modal, PageTabs, Select, Skeleton, Switch, Table, useAction } from "@/shared/components/ui";
import { del, patch, post, useApi } from "@/app/core/api";
import { connectionNow } from "@/app/core/host";
import { asName, Count, Facts, Head, State, when } from "@/features/webhooks/parts";

// Who sends: [key, name, what its secret is called there and where it is found]
const SENDERS = [
  ["paystack", "Paystack", "Your secret key, from Settings → API Keys & Webhooks."],
  ["stripe", "Stripe", "The signing secret of the endpoint, which begins with whsec_."],
  ["github", "GitHub", "The secret you type in when you add the webhook. Choose application/json there."],
  ["shopify", "Shopify", "The app's client secret, or the one shown under Notifications → Webhooks."],
  ["slack", "Slack", "The signing secret, from the app's Basic Information."],
  ["standard", "Standard Webhooks", "It begins with whsec_. Clerk, Resend, Svix, OpenAI and another Pawabase project send this way."],
  ["hmac", "Another one, with a signature", "The key the sender signs the message with."],
  ["token", "Another one, with a token", "The word the sender puts in the header."],
  ["none", "Not signed", ""],
];
const nameOf = (kind) => SENDERS.find(([key]) => key === kind)?.[1] || kind;
const addressOf = (name) => `${connectionNow()?.apiUrl || ""}/webhooks/v1/${name}`;
const PLAIN = { header: "", algorithm: "sha256", encoding: "hex", prefix: "", id_header: "" };

/** Addresses other services send to. */
export function Incoming({ list, adding, onAdd, onClose, onOpen }) {
  const [run, busy] = useAction();
  return <>
    <Table
      framed
      state={list}
      rows={list.data?.data}
      search="webhooks"
      text={(w) => `${w.name} ${nameOf(w.kind)} ${w.function || ""}`}
      onRowClick={(w) => onOpen(w.name)}
      filters={[{ any: "Any sender", of: (w) => w.kind, options: SENDERS.map(([key, label]) => [key, label]) }, { any: "On and off", of: (w) => (w.enabled ? "on" : "off"), options: [["on", "On"], ["off", "Off"]] }]}
      empty={<EmptyState title="No incoming webhooks" action={<Button onClick={onAdd}><Icon name="plus" size={14} />New webhook</Button>}>Give a service such as Paystack or GitHub an address here, and run a function with what it sends.</EmptyState>}
      columns={[
        { label: "Name", sort: (w) => w.name, render: (w) => <span className="font-medium-plus">{w.name}</span> },
        { label: "From", sort: (w) => nameOf(w.kind), render: (w) => nameOf(w.kind) },
        { label: "Runs", sort: (w) => w.function || "", render: (w) => w.function || <span className="text-faint">Nothing</span> },
        { label: "Received, 24 hours", sort: (w) => w.received, align: "right", render: (w) => <Count n={w.received} /> },
        { label: "Refused", sort: (w) => w.refused, align: "right", render: (w) => <Count n={w.refused} bad /> },
        { label: "Last received", sort: (w) => w.last_at, render: (w) => (w.last_at ? when(w.last_at) : <span className="text-faint">Never</span>) },
        { label: "On", align: "right", render: (w) => <span className="inline-flex" onClick={(e) => e.stopPropagation()}><Switch size="sm" disabled={busy} checked={w.enabled} onChange={async (enabled) => { if (await run(() => patch(`/incoming-webhooks/${w.name}`, { enabled }), enabled ? "Turned on" : "Turned off")) list.reload(); }} /></span> },
      ]}
    />
    {adding && <New onClose={onClose} onMade={(name) => { list.reload(); onOpen(name); }} />}
  </>;
}

/** Who sends, how it is checked, and what runs. `kept` is whether it has a secret already. */
function Fields({ value, set, kept }) {
  const functions = useApi("/functions", { keep: 60_000 });
  const names = (functions.data?.data || []).map((f) => f.name);
  const { kind, secret, options, fn } = value;
  const option = (change) => set({ options: { ...options, ...change } });
  const own = kind === "hmac" || kind === "token";
  return <>
    <Field label="From"><Select value={kind} onChange={(e) => set({ kind: e.target.value })}>{SENDERS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</Select></Field>
    {kind === "none" ? <Alert tone="warn">Anyone who knows the address can send to it. Check what arrives in your function.</Alert>
      : <Field label="Secret" hint={SENDERS.find(([key]) => key === kind)[2]}><input type="password" autoComplete="off" className="font-mono" value={secret} onChange={(e) => set({ secret: e.target.value })} placeholder={kept ? "Leave empty to keep the one it has" : ""} /></Field>}
    {own && <Field label={kind === "hmac" ? "Header with the signature" : "Header with the token"}><input className="font-mono" value={options.header} onChange={(e) => option({ header: e.target.value.trim() })} placeholder={kind === "hmac" ? "X-Signature" : "X-Token"} /></Field>}
    {kind === "hmac" && <div className="grid grid-cols-3 gap-3 max-phone:grid-cols-1">
      <Field label="Algorithm"><Select value={options.algorithm} onChange={(e) => option({ algorithm: e.target.value })}><option value="sha256">SHA-256</option><option value="sha512">SHA-512</option><option value="sha1">SHA-1</option></Select></Field>
      <Field label="Written as"><Select value={options.encoding} onChange={(e) => option({ encoding: e.target.value })}><option value="hex">Hex</option><option value="base64">Base64</option></Select></Field>
      <Field label="Begins with" optional><input className="font-mono" value={options.prefix} onChange={(e) => option({ prefix: e.target.value })} placeholder="sha256=" /></Field>
    </div>}
    {(own || kind === "none") && <Field label="Header with the message's id" optional hint="With it, a message that is sent twice runs once."><input className="font-mono" value={options.id_header} onChange={(e) => option({ id_header: e.target.value.trim() })} placeholder="X-Request-Id" /></Field>}
    <Field label="Function to run" hint={fn ? "It is tried again when it fails. It gets the request as it was sent, and event with what it says." : "Messages are kept, and you can choose a function later."}>
      <Select value={fn} onChange={(e) => set({ fn: e.target.value })}><option value="">None yet</option>{[...new Set([...names, ...(fn ? [fn] : [])])].map((one) => <option key={one} value={one}>{one}</option>)}</Select>
    </Field>
  </>;
}

const sent = ({ kind, secret, options, fn }) => ({ kind, options, function: fn || null, ...(secret.trim() && { secret: secret.trim() }) });
const whole = ({ kind, secret, options }, kept) => (kind === "none" || kept || secret.trim()) && (!["hmac", "token"].includes(kind) || options.header);

function New({ onClose, onMade }) {
  const [name, setName] = useState("");
  const [value, setValue] = useState({ kind: "paystack", secret: "", options: PLAIN, fn: "" });
  const [run, busy] = useAction();
  const save = () => run(async () => { await post("/incoming-webhooks", { name, ...sent(value) }); onMade(name); return true; }, "Webhook created");
  return (
    <Modal title="New incoming webhook" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!name || !whole(value) || busy} onClick={save}>Create</Button></>}>
      <Field label="Name" hint={addressOf(name || "name")}><input autoFocus value={name} onChange={(e) => setName(asName(e.target.value))} placeholder="payments" /></Field>
      <Fields value={value} set={(change) => setValue((now) => ({ ...now, ...change }))} />
    </Modal>
  );
}

/** One of them: what came in, and its settings. */
export function OneIncoming({ name, list, onBack }) {
  const [tab, setTab] = useState("messages");
  const [run, busy] = useAction();
  const webhook = list.data?.data?.find((w) => w.name === name);
  if (list.error) return <ErrorNote error={list.error} />;
  if (!list.data) return <Skeleton />;
  if (!webhook) return <EmptyState title="This webhook is gone" action={<Button onClick={onBack}>All webhooks</Button>} />;
  return <>
    <Head name={name} url={addressOf(name)} onBack={onBack} />
    {!webhook.enabled && <Alert className="mb-3 flex items-center justify-between gap-3">
      <span>This webhook is off. Senders are asked to try again later.</span>
      <Button size="sm" disabled={busy} onClick={async () => { if (await run(() => patch(`/incoming-webhooks/${name}`, { enabled: true }), "Turned on")) list.reload(); }}>Turn on</Button>
    </Alert>}
    <PageTabs className="mb-4" value={tab} onChange={setTab} tabs={[{ value: "messages", label: "Messages" }, { value: "settings", label: "Settings" }]} />
    {tab === "messages" ? <Messages webhook={webhook} /> : <Settings webhook={webhook} reload={list.reload} onDeleted={() => { list.reload(); onBack(); }} />}
  </>;
}

const stateOf = (m) => (m.refused ? "refused" : m.state || "kept");

function Messages({ webhook }) {
  const [result, setResult] = useState("");
  const [open, setOpen] = useState(null);
  const got = useApi("/received-webhooks", { params: { source: webhook.name, result, limit: 500 }, interval: 5_000 });
  return <>
    <Table
      framed
      state={got}
      rows={got.data?.data}
      search="messages"
      text={(m) => `${m.type} ${m.key || ""} ${m.refused || m.error || ""}`}
      filters={[{ any: "Any event", of: (m) => m.type || "No name" }]}
      tools={<div className="w-[150px]"><Select aria-label="Result" value={result} onChange={(e) => setResult(e.target.value)}><option value="">Any result</option><option value="done">Done</option><option value="failed">Failed</option><option value="waiting">Waiting</option><option value="kept">Kept</option><option value="refused">Refused</option></Select></div>}
      onRowClick={(m) => setOpen(m.id)}
      empty={<EmptyState title={result ? "No messages like that" : "Nothing received yet"}>{result ? "Choose another result to see the rest." : `Copy the address above into ${webhook.kind === "none" || webhook.kind === "hmac" || webhook.kind === "token" ? "the other service" : nameOf(webhook.kind)}. What it sends shows here.`}</EmptyState>}
      columns={[
        { label: "Event", sort: (m) => m.type, render: (m) => (m.type ? <span className="font-medium-plus">{m.type}</span> : <span className="text-faint">—</span>) },
        { label: "Result", sort: stateOf, render: (m) => <State state={stateOf(m)} attempts={m.attempts} /> },
        { label: "Ran", sort: (m) => m.function || "", render: (m) => m.function || <span className="text-faint">—</span> },
        { label: "What went wrong", render: (m) => <span className="block max-w-[300px] truncate text-muted" title={m.refused || m.error || ""}>{m.refused || m.error || ""}</span> },
        { label: "When", sort: (m) => m.id, render: (m) => when(m.at) },
      ]}
    />
    {open && <Message id={open} runs={webhook.function} onClose={() => setOpen(null)} reload={got.reload} />}
  </>;
}

function Message({ id, runs, onClose, reload }) {
  const one = useApi(`/received-webhooks/${id}`, { interval: 5_000 });
  const [run, busy] = useAction();
  const m = one.data;
  const again = async () => { if (await run(() => post(`/received-webhooks/${id}/again`), "Started")) { one.reload(); reload(); } };
  return (
    <Modal title={m?.type || "Message"} subtitle={m && when(m.at)} onClose={onClose} footer={<><Button onClick={onClose}>Close</Button>{runs && !m?.refused && <Button variant="primary" busy={busy} disabled={busy || !m || ["waiting", "running"].includes(m.state)} onClick={again}>{m?.state ? "Run again" : `Run ${runs}`}</Button>}</>}>
      {one.error ? <ErrorNote error={one.error} /> : !m ? <Skeleton /> : <>
        <Facts rows={[["Result", <State key="s" state={stateOf(m)} attempts={m.attempts} />], ["Why", m.refused || m.error], ["Function", m.function], ["Tries", m.attempts], ["Message id", m.key && <code key="k">{m.key}</code>], ["Sent again", m.repeats ? `${m.repeats} more ${m.repeats === 1 ? "time" : "times"}. It ran once.` : null]]} />
        {!m.refused && <>
          <Field label="What it says">{m.data == null ? <Empty>It was empty.</Empty> : <Json value={m.data} />}</Field>
          <Field label="Headers"><Json value={m.headers} /></Field>
        </>}
      </>}
    </Modal>
  );
}

function Settings({ webhook, reload, onDeleted }) {
  const first = () => ({ kind: webhook.kind, secret: "", options: { ...PLAIN, ...webhook.options }, fn: webhook.function || "" });
  const [value, setValue] = useState(first);
  const [run, busy] = useAction();
  const path = `/incoming-webhooks/${webhook.name}`;
  const changed = JSON.stringify(value) !== JSON.stringify(first());
  const kept = webhook.has_secret && value.kind === webhook.kind;
  const save = async () => { if (await run(() => patch(path, sent(value)), "Saved")) { setValue((now) => ({ ...now, secret: "" })); reload(); } };
  return (
    <div className="flex max-w-[560px] flex-col gap-5">
      <Fields value={value} set={(change) => setValue((now) => ({ ...now, ...change }))} kept={kept} />
      <div><Button variant="primary" busy={busy} disabled={!changed || !whole(value, kept) || busy} onClick={save}>Save</Button></div>
      <div className="border-t border-line pt-5"><Button variant="danger" disabled={busy} onClick={async () => { if (confirm(`Delete ${webhook.name}? What it received goes with it, and senders get an error.`) && await run(() => del(path), "Deleted")) onDeleted(); }}>Delete webhook</Button></div>
    </div>
  );
}
