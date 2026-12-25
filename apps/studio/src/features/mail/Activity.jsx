// Sent mail: every message with its status, searchable and filterable, and one
// message in full — what it looked like, its delivery timeline, the provider's
// answer — with retry, cancel and send-a-copy.

import { useEffect, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Alert, Badge, Button, cn, Field, SearchInput, Select, Sheet, Spinner, Table, useAction, when } from "@/shared/components/ui";
import { envPath, get, post, useApi } from "@/app/core/api";
import { MailStatus } from "@/features/mail/common";
import { reported, SOURCE_CHOICES, sourceName, STATUS_CHOICES } from "@/features/mail/words";

/** The colour of a step on the timeline. */
const DOT = { ok: "hidden", warn: "bg-warn", bad: "bg-danger", muted: "bg-faint" };

const PERIODS = [["", "Any time"], ["60", "Last hour"], ["1440", "Last 24 hours"], ["10080", "Last 7 days"], ["43200", "Last 30 days"]];
const PAGE = 100;
const FILTERS = ["status", "source", "template", "minutes"];

/** What the address asks for: Analytics links here with a filter set, or with one message to open. */
const asked = () => { const params = new URLSearchParams(window.location.search); return Object.fromEntries([...FILTERS, "message"].map((key) => [key, params.get(key) || ""])); };

export function Activity({ env, openId, onOpened, filter }) {
  const base = envPath(env);
  const [first] = useState(asked);
  const [picked, setPicked] = useState({ ...Object.fromEntries(FILTERS.map((key) => [key, first[key]])), ...filter });
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const [open, setOpen] = useState(openId || first.message || null);
  useEffect(() => { if (openId) { setOpen(openId); onOpened?.(); } }, [openId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { const t = setTimeout(() => setSearch(q.trim()), 300); return () => clearTimeout(t); }, [q]);
  const chosen = Object.fromEntries(Object.entries({ ...picked, q: search }).filter(([, value]) => value));
  const log = useApi(`${base}/mail/log`, { params: { limit, ...chosen }, interval: 10000 });
  const templates = useApi(`${base}/mail-templates`);
  const pick = (key) => (e) => { setPicked((now) => ({ ...now, [key]: e.target.value })); setLimit(PAGE); };
  const clear = () => { setPicked(Object.fromEntries(FILTERS.map((key) => [key, ""]))); setQ(""); setSearch(""); setLimit(PAGE); };
  const names = [["", "Any template"], ...(templates.data?.data || []).map((t) => [t.name, t.name])];
  if (picked.template && !names.some(([name]) => name === picked.template)) names.push([picked.template, picked.template]);
  const menus = [["status", "Status", STATUS_CHOICES], ["source", "Sent by", SOURCE_CHOICES], ["template", "Template", names], ["minutes", "Period", PERIODS]];
  const recipient = (r) => `${(r.to || [])[0] || ""}${(r.to || []).length > 1 ? ` +${r.to.length - 1}` : ""}`;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2 [&>[data-popover]]:w-auto [&>[data-popover]]:min-w-[124px]">
        <SearchInput value={q} onChange={(e) => { setQ(e.target.value); setLimit(PAGE); }} placeholder="Search recipients and subjects" aria-label="Search sent mail" className="max-w-80 flex-[1_1_180px]" />
        {menus.map(([key, label, options]) => (
          <Select key={key} value={picked[key]} onChange={pick(key)} aria-label={label}>
            {options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
          </Select>
        ))}
        {Object.keys(chosen).length > 0 && <Button size="sm" variant="ghost" onClick={clear}>Clear</Button>}
      </div>
      <Table
        framed
        state={log}
        rows={log.data?.data}
        pageSize={PAGE}
        empty={Object.keys(chosen).length ? "No messages match." : "Nothing sent yet."}
        onRowClick={(r) => setOpen(r.id)}
        columns={[
          { label: "Subject", render: (r) => <span className="block max-w-[260px] truncate font-medium-plus" title={r.error || r.subject}>{r.subject || <span className="font-normal text-faint">(no subject)</span>}</span> },
          { label: "To", render: (r) => <span className="block max-w-[190px] truncate" title={(r.to || []).join(", ")}>{recipient(r)}</span> },
          { label: "Sent by", render: (r) => <span className="block max-w-[180px] truncate text-muted" title={r.template || undefined}>{r.template ? `${sourceName(r.source)} · ${r.template}` : sourceName(r.source)}</span> },
          { label: "Status", render: (r) => <MailStatus value={r.status} /> },
          { label: "When", render: (r) => <span className="whitespace-nowrap text-muted">{when(r.scheduled_at && r.status === "scheduled" ? r.scheduled_at : r.created_at)}</span> },
        ]}
      />
      {log.data?.more && limit < 500 && <Button className="self-center" onClick={() => setLimit(limit + PAGE)}>Show more</Button>}
      {open && <MessageSheet base={base} id={open} onClose={() => setOpen(null)} onChanged={() => log.reload()} onOpen={setOpen} />}
    </div>
  );
}

function Timeline({ m }) {
  const steps = [{ at: m.created_at, label: m.status === "scheduled" || m.scheduled_at ? "Scheduled" : "Handed to Pawabase", detail: sourceName(m.source) }];
  if (m.scheduled_at) steps.push({ at: m.scheduled_at, label: m.status === "scheduled" ? "Will send" : "Send time", detail: "" });
  if (m.status === "canceled") steps.push({ at: m.updated_at, label: "Canceled", detail: "Never sent", tone: "muted" });
  if (m.sent_at && m.status !== "suppressed") steps.push({ at: m.sent_at, label: "Accepted by the mail server", detail: m.attempts > 1 ? `After ${m.attempts} attempts` : "", tone: "ok" });
  if (m.status === "suppressed") steps.push({ at: m.updated_at, label: "Recorded, not sent", detail: "No provider is set up, or sending is paused", tone: "warn" });
  if (m.status === "failed") steps.push({ at: m.updated_at, label: "Delivery failed", detail: m.error, tone: "bad" });
  steps.push(...reported(m));
  for (const r of m.retries || []) steps.push({ at: r.created_at, label: `Retried: ${r.status}`, detail: r.error || "", tone: r.status === "failed" ? "bad" : "ok", retry: r.id });
  return (
    <ol className="relative flex flex-col gap-3.5 pl-1 before:absolute before:top-2 before:bottom-2 before:left-2 before:w-px before:bg-line-strong [&_li]:relative [&_li]:grid [&_li]:grid-cols-[18px_minmax(0,1fr)_auto] [&_li]:items-start [&_li]:gap-2.5 [&_li]:text-ui [&_li_small]:block [&_li_small]:text-xs [&_li_small]:text-muted [&_li>.text-faint]:text-xs [&_li>.text-faint]:whitespace-nowrap">
      {steps.map((s, i) => (
        <li key={i}>
          <span className={cn("mt-[5px] size-[9px] rounded-full shadow-[0_0_0_3px_var(--color-canvas)]", DOT[s.tone] || "bg-muted")} />
          <span><b>{s.label}</b>{s.detail && <small>{s.detail}</small>}</span>
          <span className="text-faint">{s.at ? new Date(s.at).toLocaleString() : ""}</span>
        </li>
      ))}
    </ol>
  );
}

function MessageSheet({ base, id, onClose, onChanged, onOpen }) {
  const [m, setM] = useState(null);
  const [tab, setTab] = useState("preview");
  const [copyTo, setCopyTo] = useState("");
  const [run, busy] = useAction();
  const load = async () => setM(await get(`${base}/mail/log/${id}`));
  useEffect(() => { setM(null); load(); }, [id]); // eslint-disable-line react-hooks/exhaustive-deps
  const retry = async () => { const out = await run(() => post(`${base}/mail/log/${id}/retry`), "Sent again"); if (out) { onChanged(); load(); } };
  const cancel = async () => { if (await run(() => post(`${base}/mail/log/${id}/cancel`), "Canceled")) { onChanged(); load(); } };
  const sendCopy = async () => {
    if (await run(() => post(`${base}/mail/test`, { to: copyTo.split(/[\s,;]+/).filter(Boolean), subject: m.subject, html: m.html, text: m.text || "" }), "Copy sent")) { setCopyTo(""); onChanged(); }
  };
  const canResend = m && (m.html != null || m.text != null) && m.status !== "scheduled";
  return (
    <Sheet
      title={m ? m.subject || "(no subject)" : "Message"}
      subtitle={m ? `To ${(m.to || []).join(", ")}` : ""}
      icon="mail"
      onClose={onClose}
      tabs={[{ value: "preview", label: "Preview" }, { value: "text", label: "Plain text" }, { value: "details", label: "Details" }, { value: "provider", label: "Provider response" }]}
      tab={tab}
      onTab={setTab}
      tabsPlacement="top"
      footer={m && <>
        {m.status === "scheduled" && <Button variant="danger" disabled={busy} onClick={cancel}>Cancel sending</Button>}
        {canResend && <Button disabled={busy} onClick={retry}><Icon name="refresh" />{["failed", "bounced"].includes(m.status) ? "Retry" : "Send again"}</Button>}
        <Button onClick={onClose}>Close</Button>
      </>}
    >
      {!m ? <Spinner /> : (
        <>
          <div className="flex items-center gap-2 min-w-0 flex-wrap"><MailStatus value={m.status} />{m.template && <Badge>{m.template}</Badge>}{m.retry_of && <button type="button" className="border-0 bg-transparent p-0 text-ui-sm whitespace-nowrap text-brand-fg hover:underline" onClick={() => onOpen(m.retry_of)}>Retry of an earlier message</button>}</div>
          {m.error && <Alert tone="error">{m.error}</Alert>}
          {tab === "preview" && (m.html ? <iframe className="h-[520px] w-full rounded-control border border-line-strong bg-[#FCF8F5]" title="Message" sandbox="allow-popups" srcDoc={m.html} /> : <div className="px-4 py-9 text-center text-ui text-muted">{m.text ? "This message has no HTML part; see Plain text." : "This message was logged before Studio kept message content."}</div>)}
          {tab === "text" && <pre className="w-[min(100%,680px)] rounded-control border border-line-strong bg-surface px-[22px] py-5 text-ui leading-relaxed whitespace-pre-wrap">{m.text || "No plain-text part."}</pre>}
          {tab === "details" && (
            <>
              <Timeline m={m} />
              <dl className="m-0 flex flex-col rounded-control border border-line [&>div]:grid [&>div]:grid-cols-[120px_minmax(0,1fr)] [&>div]:gap-3 [&>div]:border-t [&>div]:border-line [&>div]:px-3 [&>div]:py-2 [&>div]:text-ui [&>div:first-child]:border-t-0 [&_dt]:text-muted [&_dd]:m-0 [&_dd]:break-words">
                <div><dt>From</dt><dd>{m.from_email || "The environment's default sender"}</dd></div>
                <div><dt>To</dt><dd>{(m.to || []).join(", ")}</dd></div>
                {m.cc?.length > 0 && <div><dt>Cc</dt><dd>{m.cc.join(", ")}</dd></div>}
                {m.bcc?.length > 0 && <div><dt>Bcc</dt><dd>{m.bcc.join(", ")}</dd></div>}
                {m.reply_to && <div><dt>Reply to</dt><dd>{m.reply_to}</dd></div>}
                <div><dt>Source</dt><dd>{sourceName(m.source)}</dd></div>
                {m.message_id && <div><dt>Message id</dt><dd><code>{m.message_id}</code></dd></div>}
                <div><dt>Attempts</dt><dd>{m.attempts}</dd></div>
                {m.attachments?.length > 0 && <div><dt>Attachments</dt><dd>{m.attachments.map((a) => `${a.filename} (${Math.ceil((a.size || 0) / 1024)} KB)`).join(", ")}</dd></div>}
              </dl>
              {m.data && <Field label="Template values"><pre className="max-h-[360px] overflow-auto rounded-control border border-line bg-sunken px-3.5 py-3 text-ui-sm">{JSON.stringify(m.data, null, 2)}</pre></Field>}
              {canResend && (
                <Field label="Send a copy" hint="The same message, to any address. Logged as a Studio test.">
                  <div className="flex items-center gap-2 min-w-0"><input value={copyTo} onChange={(e) => setCopyTo(e.target.value)} placeholder="you@example.com" /><Button disabled={busy || !copyTo.trim()} onClick={sendCopy}>Send</Button></div>
                </Field>
              )}
            </>
          )}
          {tab === "provider" && (
            <>
              <p className="text-ui-sm leading-normal text-muted">What the mail server answered. With Sendly, deliveries, bounces and opens are added as they are reported.</p>
              <pre className="max-h-[360px] overflow-auto rounded-control border border-line bg-sunken px-3.5 py-3 text-ui-sm">{JSON.stringify({ status: m.status, message_id: m.message_id, error: m.error, response: m.provider_response }, null, 2)}</pre>
            </>
          )}
        </>
      )}
    </Sheet>
  );
}
