import { useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Alert, Button, CodeBlock, CopyText, Empty, EmptyState, ErrorNote, Field, Json, Modal, PageTabs, Select, Skeleton, Switch, Table, TagInput, useAction, useToast } from "@/shared/components/ui";
import { del, patch, post, useApi } from "@/app/core/api";
import { useEventNames } from "@/features/functions/Triggers";
import { asName, Count, Facts, Head, Pairs, State, when } from "@/features/webhooks/parts";

const statusOf = (w) => (w.enabled ? (w.failing_since ? "failing" : "on") : "off");

/** Addresses outside the project that are told about events. */
export function Outgoing({ list, adding, onAdd, onClose, onOpen }) {
  const [secret, setSecret] = useState(null);
  const [run, busy] = useAction();
  return <>
    <Table
      framed
      state={list}
      rows={list.data?.data}
      search="webhooks"
      text={(w) => `${w.name} ${w.url} ${w.events.join(" ")}`}
      onRowClick={(w) => onOpen(w.name)}
      filters={[{ any: "Any event", of: (w) => w.events }, { any: "Any state", of: statusOf, options: [["on", "On"], ["failing", "Failing"], ["off", "Off"]] }]}
      empty={<EmptyState title="No outgoing webhooks" action={<Button onClick={onAdd}><Icon name="plus" size={14} />New webhook</Button>}>Tell another service when something happens here.</EmptyState>}
      columns={[
        { label: "Name", sort: (w) => w.name, render: (w) => <span className="font-medium-plus">{w.name}</span> },
        { label: "Address", sort: (w) => w.url, render: (w) => <code className="block max-w-[320px] truncate">{w.url}</code> },
        { label: "Events", render: (w) => <span className="block max-w-[220px] truncate text-muted">{w.events.join(", ")}</span> },
        { label: "Sent, 24 hours", sort: (w) => w.sent, align: "right", render: (w) => <Count n={w.sent} /> },
        { label: "Failed", sort: (w) => w.failed, align: "right", render: (w) => <Count n={w.failed} bad /> },
        { label: "Last sent", sort: (w) => w.last_at, render: (w) => (w.last_at ? when(w.last_at) : <span className="text-faint">Never</span>) },
        { label: "On", align: "right", render: (w) => <span className="inline-flex" title={w.off_reason || undefined} onClick={(e) => e.stopPropagation()}><Switch size="sm" disabled={busy} checked={w.enabled} onChange={async (enabled) => { if (await run(() => patch(`/webhooks/${w.name}`, { enabled }), enabled ? "Turned on" : "Turned off")) list.reload(); }} /></span> },
      ]}
    />
    {adding && !secret && <New onClose={onClose} onMade={(made) => { list.reload(); setSecret(made); }} />}
    {secret && <Secret secret={secret.secret} onClose={() => { setSecret(null); onClose(); onOpen(secret.name); }} />}
  </>;
}

function Secret({ secret, until, onClose }) {
  return (
    <Modal size="small" title="Signing secret" onClose={onClose} footer={<Button variant="primary" onClick={onClose}>Done</Button>}>
      <Alert>Copy it now: it is not shown again.{until && ` The old one works until ${new Date(until * 1000).toLocaleString()}.`}</Alert>
      <CopyText text={secret} label="secret" />
      <Field label="Check a message with it" hint="Messages follow Standard Webhooks, which has libraries for most languages.">
        <CodeBlock language="ts" code={'import { Webhook } from "standardwebhooks";\n\nconst message = new Webhook(secret).verify(body, headers);'} />
      </Field>
    </Modal>
  );
}

function Fields({ url, setUrl, events, setEvents }) {
  const names = useEventNames();
  return <>
    <Field label="Address"><input type="url" className="font-mono" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://example.com/hooks" /></Field>
    <Field label="Events" hint="Press Enter after each. * is every event."><TagInput value={events} onChange={setEvents} suggestions={["*", ...names]} /></Field>
  </>;
}

const headersOf = (pairs) => Object.fromEntries(pairs.filter(([name, value]) => name.trim() && value).map(([name, value]) => [name.trim(), value]));

function New({ onClose, onMade }) {
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [events, setEvents] = useState([]);
  const [headers, setHeaders] = useState([]);
  const [run, busy] = useAction();
  const save = () => run(async () => { onMade(await post("/webhooks", { name, url: url.trim(), events, headers: headersOf(headers) })); return true; });
  return (
    <Modal title="New outgoing webhook" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!name || !url.trim() || !events.length || busy} onClick={save}>Create</Button></>}>
      <Field label="Name"><input autoFocus value={name} onChange={(e) => setName(asName(e.target.value))} placeholder="warehouse" /></Field>
      <Fields {...{ url, setUrl, events, setEvents }} />
      <Field label="Headers" optional hint="Sent with every message, such as a key the other side asks for."><Pairs value={headers} onChange={setHeaders} /></Field>
    </Modal>
  );
}

/** One of them: what it was sent, and its settings. */
export function OneOutgoing({ name, list, onBack }) {
  const [tab, setTab] = useState("messages");
  const [run, busy] = useAction();
  const toast = useToast();
  const webhook = list.data?.data?.find((w) => w.name === name);
  if (list.error) return <ErrorNote error={list.error} />;
  if (!list.data) return <Skeleton />;
  if (!webhook) return <EmptyState title="This webhook is gone" action={<Button onClick={onBack}>All webhooks</Button>} />;
  const path = `/webhooks/${name}`;
  const retry = () => run(async () => { const { count } = await post(`${path}/retry`, { hours: 72 }); toast(count ? `Sending ${count} again` : "Nothing failed in the last three days"); return true; });
  return <>
    <Head name={name} url={webhook.url} onBack={onBack}>
      <Button disabled={busy} onClick={retry}>Retry failed</Button>
      <Button variant="primary" busy={busy} disabled={!webhook.enabled || busy} onClick={() => run(() => post(`${path}/test`), "Test sent")}>Send a test</Button>
    </Head>
    {!webhook.enabled && <Alert tone={webhook.off_reason ? "warn" : "info"} className="mb-3 flex items-center justify-between gap-3">
      <span>{webhook.off_reason ? `Turned off by itself: ${webhook.off_reason}` : "This webhook is off, so it is sent nothing."}</span>
      <Button size="sm" disabled={busy} onClick={async () => { if (await run(() => patch(path, { enabled: true }), "Turned on")) list.reload(); }}>Turn on</Button>
    </Alert>}
    <PageTabs className="mb-4" value={tab} onChange={setTab} tabs={[{ value: "messages", label: "Messages" }, { value: "settings", label: "Settings" }]} />
    {tab === "messages" ? <Messages name={name} /> : <Settings webhook={webhook} reload={list.reload} onDeleted={() => { list.reload(); onBack(); }} />}
  </>;
}

function Messages({ name }) {
  const [state, setState] = useState("");
  const [open, setOpen] = useState(null);
  const sent = useApi("/webhook-deliveries", { params: { webhook: name, state, limit: 500 }, interval: 5_000 });
  return <>
    <Table
      framed
      state={sent}
      rows={sent.data?.data}
      search="messages"
      text={(m) => `${m.event_type} ${m.error || ""} ${m.status || ""}`}
      filters={[{ any: "Any event", of: (m) => m.event_type }]}
      tools={<div className="w-[150px]"><Select aria-label="State" value={state} onChange={(e) => setState(e.target.value)}><option value="">Any state</option><option value="done">Done</option><option value="failed">Failed</option><option value="waiting">Waiting</option></Select></div>}
      onRowClick={(m) => setOpen(m.id)}
      empty={<EmptyState title={state ? "No messages like that" : "Nothing sent yet"}>Each event it is told about shows here, with the answer.</EmptyState>}
      columns={[
        { label: "Event", sort: (m) => m.event_type, render: (m) => <span className="font-medium-plus">{m.event_type}</span> },
        { label: "State", sort: (m) => m.state, render: (m) => <State {...m} /> },
        { label: "Answer", sort: (m) => m.status, render: (m) => m.status || <span className="text-faint">—</span> },
        { label: "Tries", sort: (m) => m.attempts, align: "right", render: (m) => m.attempts },
        { label: "Time", sort: (m) => m.ms || 0, align: "right", render: (m) => (m.ms == null ? <span className="text-faint">—</span> : `${Math.round(m.ms)} ms`) },
        { label: "What went wrong", render: (m) => <span className="block max-w-[260px] truncate text-muted" title={m.error || ""}>{m.error || ""}</span> },
        { label: "When", sort: (m) => m.id, render: (m) => when(m.created_at) },
      ]}
    />
    {open && <Message id={open} onClose={() => setOpen(null)} reload={sent.reload} />}
  </>;
}

function Message({ id, onClose, reload }) {
  const one = useApi(`/webhook-deliveries/${id}`, { interval: 5_000 });
  const [run, busy] = useAction();
  const m = one.data;
  const again = async () => { if (await run(() => post(`/webhook-deliveries/${id}/again`), "Sending it again")) { one.reload(); reload(); } };
  return (
    <Modal title={m?.event_type || "Message"} subtitle={m && when(m.created_at)} onClose={onClose} footer={<><Button onClick={onClose}>Close</Button><Button variant="primary" busy={busy} disabled={busy || !["done", "failed"].includes(m?.state)} onClick={again}>Send again</Button></>}>
      {one.error ? <ErrorNote error={one.error} /> : !m ? <Skeleton /> : <>
        <Facts rows={[["State", <State key="s" {...m} />], ["Message id", <code key="i">{m.body.id}</code>], ["Next try", m.due && m.attempts > 0 ? new Date(m.due * 1000).toLocaleTimeString() : null]]} />
        <Field label="Tries">{m.tries.length ? <div className="rounded-lg border border-line">{m.tries.toReversed().map((t, i) => (
          <div key={i} className="border-b border-line px-3 py-2 text-ui last:border-b-0">
            <div className="flex items-center gap-3"><span className={t.error ? "text-danger" : ""}>{t.error || `It answered ${t.status}.`}</span><span className="ml-auto flex-none text-ui-sm text-muted">{Math.round(t.ms)} ms, {when(t.at)}</span></div>
            {t.answer && <pre className="m-0 mt-1.5 max-h-32 overflow-auto font-mono text-xs whitespace-pre-wrap wrap-anywhere text-muted">{t.answer}</pre>}
          </div>
        ))}</div> : <Empty>It has not been sent yet.</Empty>}</Field>
        <Field label="What was sent"><Json value={{ id: m.body.id, type: m.body.type, timestamp: m.body.time, data: m.body.data }} /></Field>
      </>}
    </Modal>
  );
}

function Settings({ webhook, reload, onDeleted }) {
  const [url, setUrl] = useState(webhook.url);
  const [events, setEvents] = useState(webhook.events);
  const [headers, setHeaders] = useState(null); // null: those it has stay
  const [secret, setSecret] = useState(null);
  const [run, busy] = useAction();
  const path = `/webhooks/${webhook.name}`;
  const changed = url !== webhook.url || events.join() !== webhook.events.join() || headers !== null;
  const save = async () => { if (await run(() => patch(path, { url: url.trim(), events, ...(headers && { headers: headersOf(headers) }) }), "Saved")) { setHeaders(null); reload(); } };
  const renew = () => run(async () => { setSecret(await post(`${path}/secret`)); return true; });
  return (
    <div className="flex max-w-[560px] flex-col gap-5">
      <Fields {...{ url, setUrl, events, setEvents }} />
      <Field label="Headers" optional hint={headers ? "These replace the ones it has." : "Sent with every message. Their values are not shown."}>
        {headers ? <Pairs value={headers} onChange={setHeaders} /> : <div className="flex items-center gap-3">{webhook.headers.length > 0 && <code>{webhook.headers.join(", ")}</code>}<Button size="sm" onClick={() => setHeaders([["", ""]])}>{webhook.headers.length ? "Replace" : "Add a header"}</Button></div>}
      </Field>
      <div><Button variant="primary" busy={busy} disabled={!changed || !url.trim() || !events.length || busy} onClick={save}>Save</Button></div>
      <Field label="Signing secret" hint="Messages are signed with both the new and the old secret for a day, so nothing is missed while you change over." className="border-t border-line pt-5">
        <div><Button disabled={busy} onClick={renew}>Make a new secret</Button></div>
      </Field>
      <div className="border-t border-line pt-5"><Button variant="danger" disabled={busy} onClick={async () => { if (confirm(`Delete ${webhook.name}? What it was sent goes with it.`) && await run(() => del(path), "Deleted")) onDeleted(); }}>Delete webhook</Button></div>
      {secret && <Secret secret={secret.secret} until={secret.old_until} onClose={() => setSecret(null)} />}
    </div>
  );
}
