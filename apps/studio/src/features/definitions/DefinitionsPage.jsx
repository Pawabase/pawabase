import { useEffect, useState } from "react";
import Layout, { useSection } from "@/app/shell/Layout";
import { useDataSubnav } from "@/app/shell/DataNav";
import { Icon } from "@/shared/components/icons";
import { Alert, Badge, Button, CopyText, EmptyState, formatCell, Modal, PageHead, SectionTabs, Table } from "@/shared/components/ui";
import { DefinitionSheet, singular } from "@/features/definitions/DefinitionSheet";
import ScheduleHistory from "@/features/definitions/components/ScheduleHistory";
import { KINDS, editable, keyOf } from "@/app/core/kinds";
import { EVENT_SECTIONS } from "@/app/core/sidebarSections";
import { EmitEvent, EventLog, EventMap } from "@/features/observability/EventTools";
import { EventInsights } from "@/features/observability/Health";
import { del, envPath, get, post, put, useApi } from "@/app/core/api";

// Only these Definitions kinds belong to the Data area (they're two of DataNav's own Tools); everything else here
// (policies, and Flowrun's routes, subscriptions, schedules and hooks) brings no sidebar of its own.
const DATA_KINDS = ["schemas"];

const RENDER = {
  enabled: (r) => <span className={r.enabled ? "" : "text-faint"}>{r.enabled ? "On" : "Off"}</span>,
  name: (r) => <b>{r.name}</b>,
  slug: (r) => <b className="font-mono text-ui-sm">{r.slug}</b>,
  path: (r) => <b className="font-mono text-ui-sm">{r.path}</b>,
  method: (r) => <span className={`op-method font-mono text-2xs font-bold p-[2px_7px] rounded-sm m-${r.method}`}>{r.method}</span>,
  events: (r) => <div className="min-w-0 flex-wrap flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 4 }}>{(r.events || []).map((e) => <Badge key={e} tone="brand">{e}</Badge>)}</div>,
  target_type: (r) => r.target_type,
  handler_type: (r) => r.handler_type,
  verification: (r) => <Badge tone={r.verification === "none" ? "yellow" : "green"}>{r.verification}</Badge>,
  cron: (r) => (r.cron ? <code>{r.cron}</code> : formatCell(null)),
  interval_seconds: (r) => (r.interval_seconds ? `every ${r.interval_seconds}s` : formatCell(null)),
  last_status: (r) => {
    if (!r.last_status) return <span className="text-muted">Not yet</span>;
    const [text, dot] = { limit: ["Skipped: plan limit", "bg-warn"], failed: ["Could not start", "bg-danger"], skipped: ["Skipped", "bg-faint"] }[r.last_status] || ["Ran", "hidden"];
    return (
      <span className="inline-flex items-center gap-2 whitespace-nowrap" title={r.last_run_at ? new Date(r.last_run_at).toLocaleString() : undefined}>
        <span className={`size-1.5 shrink-0 rounded-full ${dot}`} />{text}
      </span>
    );
  },
};

// The menus over a list, for the columns its rows have.
const FILTERS = [
  ["method", { any: "Any method", of: (r) => r.method }],
  ["event", { any: "Any event", of: (r) => r.event }],
  ["events", { any: "Any event", of: (r) => r.events }],
  ["target_type", { any: "Any target", of: (r) => r.target_type }],
  ["verification", { any: "Any check", of: (r) => r.verification }],
  ["public", { any: "Public or private", of: (r) => (r.public ? "public" : "private"), options: [["public", "Public"], ["private", "Private"]] }],
  ["enabled", { any: "Any state", of: (r) => (r.enabled ? "on" : "off"), options: [["on", "On"], ["off", "Off"]] }],
];

// The Events page's views, each with its own heading.
const EVENT_HEAD = {
  events: ["Event log", "Everything your app announced, newest first. Open an event to see what it carried and what handled it."],
  subscriptions: ["Subscriptions", "Run a flow, or broadcast to a realtime channel, when an event is emitted."],
  map: ["Event map", "Which parts of your app send each event, and what listens for it."],
  insights: ["Event insights", "How many events were emitted over time, the busiest ones and where they came from."],
};

export default function Definitions({ env, kind }) {
  const meta = KINDS[kind];
  const base = envPath(env, `/${kind}`);
  const list = useApi(base);
  const { subnav } = useDataSubnav(env, kind);
  const [editing, setEditing] = useState(null);
  const [reveal, setReveal] = useState(null);
  const [extra, setExtra] = useState(null);
  const [history, setHistory] = useState(null);
  const create = () => setEditing({ isNew: true, body: meta.blank || meta.template });
  // The Events page opens on the event log, with its subscriptions and the event map beside it; every other kind is its list alone.
  const [eventView, setEventView] = useSection(EVENT_SECTIONS.map(([key]) => key), "events");
  const [emitting, setEmitting] = useState(false);
  // what the search looks through: the listed columns and the description
  const text = (row) => [...meta.columns.map((c) => row[c]), row.description, row.name].map((v) => (v == null ? "" : typeof v === "object" ? JSON.stringify(v) : String(v))).join(" ");
  const noun = meta.title.toLowerCase();
  const view = { value: kind === "subscriptions" ? eventView : "subscriptions", set: setEventView };
  // ?new=1 (the top bar's New menu) opens the create sheet straight away, once.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (!params.has("new")) return;
    create();
    params.delete("new");
    window.history.replaceState({}, "", `${window.location.pathname}${params.toString() ? `?${params}` : ""}`);
  }, [kind]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Layout title={kind === "subscriptions" ? "Events" : meta.title} subnav={DATA_KINDS.includes(kind) ? subnav : undefined}>
      {kind === "subscriptions" && <SectionTabs groups={[{ title: "Events", items: EVENT_SECTIONS }]} value={view.value} onChange={view.set} onPage />}
      <PageHead
        title={kind === "subscriptions" ? EVENT_HEAD[view.value][0] : meta.title}
        description={kind === "subscriptions" ? EVENT_HEAD[view.value][1] : meta.description}
        tab={kind === "subscriptions" ? EVENT_SECTIONS.find(([key]) => key === view.value)?.[1] : undefined}
        actions={view.value === "subscriptions"
          ? <Button variant="primary" onClick={create}><Icon name="plus" />New {kind === "subscriptions" ? "subscription" : singular(kind).toLowerCase()}</Button>
          : view.value === "events" ? <><Button onClick={() => setEmitting(true)}>Send test event</Button><Button variant="primary" onClick={create}><Icon name="plus" />New subscription</Button></> : null}
      />
      {view.value === "events" && <div className="pb-6"><EventLog env={env} /></div>}
      {view.value === "insights" && <div className="pb-6"><EventInsights env={env} /></div>}
      {emitting && <EmitEvent env={env} onClose={() => setEmitting(false)} />}
      {view.value === "map" && <div className="pb-6"><EventMap env={env} /></div>}
      {view.value === "subscriptions" && (
        <Table
          key={kind}
          framed
          state={list}
          rows={list.data?.data}
          search={noun}
          text={text}
          filters={FILTERS.filter(([column]) => meta.columns.includes(column)).map(([, filter]) => filter)}
          empty={<EmptyState title={`No ${noun} yet`} action={<Button onClick={create}><Icon name="plus" />New {kind === "subscriptions" ? "subscription" : singular(kind).toLowerCase()}</Button>} />}
          onRowClick={(row) => setEditing({ isNew: false, key: keyOf(kind, row), body: editable(row) })}
          columns={meta.columns.map((c) => ({ label: c.replace(/_/g, " "), key: c, render: RENDER[c] }))}
        />
      )}
      {editing && (
        <DefinitionSheet
          kind={kind}
          env={env}
          editing={editing}
          onSave={(body) => (editing.isNew ? post(base, body) : put(`${base}/${editing.key}`, body))}
          onDelete={() => del(`${base}/${editing.key}`)}
          onClose={(result) => {
            setEditing(null);
            if (result === undefined) return;
            if (kind === "subscriptions") view.set("subscriptions"); // made from the event log: show it in its list
            list.reload();
            if (result && (result.secret || result.key)) setReveal(result);
          }}
          actions={editing.isNew ? null : (body, run) => {
            const act = async (label, fn) => { const r = await run(fn, label); if (r) setExtra({ title: label || "Result", value: r }); };
            return (
              <>
                {kind === "webhooks" && <Button onClick={() => act("Test delivery queued", () => post(`${base}/${editing.key}/test`))}><Icon name="play" />Send test</Button>}
                {kind === "webhooks" && (
                  <Button onClick={async () => {
                    if (!confirm("Make a new signing secret? The old one stops working at once, so update your receiver straight after.")) return;
                    const made = await run(() => post(`${base}/${editing.key}/rotate-secret`), "New secret made");
                    if (made?.secret) setReveal(made);
                  }}><Icon name="keys" />Rotate secret</Button>
                )}
                {kind === "schedules" && <Button onClick={() => setHistory(editing.key)}><Icon name="clock" />History</Button>}
                {kind === "schedules" && <Button onClick={() => act("Schedule fired", () => post(`${base}/${editing.key}/run`))}><Icon name="play" />Run now</Button>}
                {kind === "inbound-hooks" && <Button onClick={() => act("Hook URL", () => get(`${base}/${editing.key}/url`))}><Icon name="link" />Show URL</Button>}
              </>
            );
          }}
        />
      )}
      {history && <ScheduleHistory env={env} name={history} onClose={() => setHistory(null)} />}
      {extra && (
        <Modal title={extra.title} onClose={() => setExtra(null)} footer={<Button variant="primary" onClick={() => setExtra(null)}>Done</Button>}>
          {extra.value?.url ? <CopyText text={extra.value.url} /> : <pre className="max-h-[360px] overflow-auto rounded-control border border-line bg-sunken px-3.5 py-3 text-ui-sm bg-raised rounded-sm p-[12px_14px] overflow-auto max-h-[420px] border border-line [pre&]:border [pre&]:border-line [pre&]:rounded-sm [pre&]:bg-raised">{JSON.stringify(extra.value, null, 2)}</pre>}
        </Modal>
      )}
      {reveal && (
        <Modal title="Signing secret" onClose={() => setReveal(null)} footer={<Button variant="primary" onClick={() => setReveal(null)}>I have stored it</Button>}>
          <Alert tone="warn">Shown once. Store it where the other side can verify signatures.</Alert>
          <CopyText text={reveal.secret || reveal.key} />
        </Modal>
      )}
    </Layout>
  );
}
