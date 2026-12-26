// Sign-in email: who sends it, what each message says, and what went out. The auth service (idhub) sends it by itself.

import { useState } from "react";
import { Alert, Badge, Button, Card, Field, Loading, Modal, Select, Table, useAction, when } from "@/shared/components/ui";
import { del, envPath, patch, post, put, useApi } from "@/app/core/api";
import { AUTH, SettingsColumn, useAuthConfig } from "@/features/users/auth/shared";
import { Mark, PROVIDERS, connectionOf, valuesOf } from "@/features/mail/Delivery";
import { credentialsOf, presetOf, problemOf, senderOf } from "@/features/users/auth/emailWords";

const MESSAGES = [
  ["verify", "Confirm your email", "After sign-up, when email confirmation is on."],
  ["magic", "Sign-in link", "When someone asks for a link instead of a password."],
  ["email_code", "Sign-in code", "When someone asks for a code instead of a link."],
  ["recovery", "Reset your password", "When someone forgot their password."],
  ["password_changed", "Password changed", "After a password is changed."],
  ["mfa_code", "Verification code", "For two-step sign-in by email."],
  ["new_device", "New sign-in", "When an account is used on a new device."],
  ["email_change", "Confirm a new address", "When someone changes their email."],
  ["invite", "Invitation", "When someone is invited to an organization."],
];
const LABELS = { ...Object.fromEntries(MESSAGES), test: "Test email" };

export default function Email({ env, base }) {
  const sender = useApi(`${base}/mail`, AUTH);
  const log = useApi(`${base}/mail/log`, { ...AUTH, params: { limit: 200 }, interval: 60000 });
  return (
    <SettingsColumn>
      <Loading state={sender}>{(data) => <Sending base={base} data={data} onChanged={() => { sender.reload(); log.reload(); }} />}</Loading>
      <Wording env={env} base={base} />
      <Card icon="send" flush title="Sent" description="Sign-in emails of the last 30 days.">
        <Table
          state={log}
          rows={log.data?.data}
          search="emails"
          text={(m) => `${m.to} ${m.subject}`}
          empty="No sign-in email has been sent yet."
          filters={[
            { any: "Any status", of: (m) => STATUS[m.status]?.[0] || m.status },
            { any: "Any message", of: (m) => LABELS[m.kind] || m.kind },
          ]}
          columns={[
            { label: "To", render: (m) => <b className="font-medium">{m.to}</b> },
            { label: "Message", render: (m) => LABELS[m.kind] || m.kind },
            { label: "Status", render: (m) => <div className="flex flex-col gap-0.5"><Badge tone={STATUS[m.status]?.[1]}>{STATUS[m.status]?.[0] || m.status}</Badge>{m.error && <small className="text-xs whitespace-normal text-muted">{m.error}</small>}</div> },
            { label: "When", render: (m) => when(m.sent_at || m.created_at) },
          ]}
        />
      </Card>
    </SettingsColumn>
  );
}

const STATUS = { queued: ["Waiting"], sending: ["Sending"], sent: ["Sent", "green"], failed: ["Not sent", "red"] };

function Sending({ base, data, onChanged }) {
  const [form, setForm] = useState(null); // the provider whose credentials are being entered
  const [picking, setPicking] = useState(false);
  const [testing, setTesting] = useState(false);
  const [run, busy] = useAction();
  const own = data.own ? { ...data.own, preset: presetOf(PROVIDERS, data.own) } : null;
  const provider = own && PROVIDERS.find((p) => p.key === own.preset);
  const save = async (body) => {
    if (await run(() => put(`${base}/mail`, body, AUTH), "Saved")) { setForm(null); onChanged(); }
  };
  const remove = async () => {
    if (!confirm(`Stop sending with ${provider.name}? Its saved key is deleted.`)) return;
    if (await run(() => del(`${base}/mail`, AUTH), "Removed")) onChanged();
  };
  return (
    <Card icon="mail" title="Sender" description="Confirmations, sign-in links, codes and password resets."
      actions={<>
        {data.via !== "none" && <Button size="sm" onClick={() => setTesting(true)}>Send a test</Button>}
        <Button size="sm" variant={data.via === "none" ? "primary" : "default"} onClick={() => setPicking(true)}>{own ? "Change" : "Use your own"}</Button>
      </>}>
      {own ? (
        <div className="flex items-center gap-3 max-phone:flex-wrap">
          <Mark name={own.preset} size={40} />
          <div className="flex min-w-0 flex-1 flex-col"><b>{provider.name}</b><small className="truncate text-xs text-muted">{own.from}</small></div>
          <Button size="sm" onClick={() => setForm({ def: provider, saved: own })}>Edit</Button>
          <Button size="sm" variant="danger" disabled={busy} onClick={remove}>Remove</Button>
        </div>
      ) : data.via === "none" ? (
        <Alert tone="warn">Nothing is set up to send email, so confirmations, sign-in links and password resets do not arrive. Add your own provider.</Alert>
      ) : (
        <div className="flex flex-col gap-1">
          <b>{data.via === "pawabase" ? "Pawabase" : "This server's own setting"}</b>
          <small className="text-xs text-muted">{data.from}</small>
          <Used limits={data.limits} used={data.used} />
          {data.via === "pawabase" && <Alert tone="warn" className="mt-3">For testing only. Add your own provider before you go live: this sender is shared, and stops at its limit.</Alert>}
        </div>
      )}
      {picking && (
        <Modal title="Choose a provider" onClose={() => setPicking(false)} footer={<Button onClick={() => setPicking(false)}>Cancel</Button>}>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {PROVIDERS.map((p) => (
              <Button key={p.key} className="h-auto justify-start gap-3 px-3 py-2.5" onClick={() => { setPicking(false); setForm({ def: p, saved: p.key === own?.preset ? own : null }); }}>
                <Mark name={p.key} size={32} />{p.name}
              </Button>
            ))}
          </div>
        </Modal>
      )}
      {form && <Credentials def={form.def} saved={form.saved} from={own?.from} replyTo={own?.reply_to} busy={busy} onClose={() => setForm(null)} onSave={save} />}
      {testing && <Test base={base} onClose={() => { setTesting(false); onChanged(); }} />}
    </Card>
  );
}

function Used({ limits, used }) {
  const parts = [["per_month", "this month"], ["per_hour", "this hour"]].filter(([key]) => limits?.[key] != null);
  if (!parts.length) return null;
  const full = parts.some(([key]) => used[key] >= limits[key]);
  return <small className={`text-xs ${full ? "text-danger" : "text-muted"}`}>{parts.map(([key, words]) => `${used[key].toLocaleString()} of ${limits[key].toLocaleString()} ${words}`).join(" · ")}{full ? ". No more go out until then; your own provider has no limit from us." : ""}</small>;
}

function Credentials({ def, saved, from, replyTo, busy, onClose, onSave }) {
  const [values, setValues] = useState(() => ({ ...valuesOf(def, saved), ...senderOf(from), reply_to: replyTo || "" }));
  const set = (id, value) => setValues((v) => ({ ...v, [id]: value }));
  const ready = /^\S+@\S+\.\S+$/.test(values.email) && def.fields.every((f) => f.options || f.id === "port" || values[f.id] || (f.secret && saved) || (def.key === "custom" && f.id !== "host"));
  return (
    <Modal title={def.name} onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={busy || !ready} onClick={() => onSave(credentialsOf(def, connectionOf(def, values, saved), values, saved))}>{busy ? "Saving…" : "Save"}</Button></>}>
      <div className="flex flex-col gap-3">
        {def.fields.map((f) => (
          <Field key={f.id} label={f.label} hint={f.secret && saved ? "Leave empty to keep the saved one." : f.hint}>
            {f.options
              ? <Select value={values[f.id]} onChange={(e) => set(f.id, e.target.value)}>{f.options.map((o) => <option key={o} value={o}>{o}</option>)}</Select>
              : <input type={f.secret ? "password" : "text"} value={values[f.id]} onChange={(e) => set(f.id, e.target.value.trim())} placeholder={f.placeholder} autoComplete={f.secret ? "new-password" : "off"} />}
          </Field>
        ))}
        <Field label="From address" hint="On a domain this provider may send for."><input type="email" value={values.email} onChange={(e) => set("email", e.target.value.trim())} placeholder="hello@yourdomain.com" /></Field>
        <Field label="From name" optional><input value={values.name} onChange={(e) => set("name", e.target.value)} placeholder="Your project's name" /></Field>
        <Field label="Replies go to" optional><input type="email" value={values.reply_to} onChange={(e) => set("reply_to", e.target.value.trim())} placeholder="support@yourdomain.com" /></Field>
      </div>
    </Modal>
  );
}

function Test({ base, onClose }) {
  const [to, setTo] = useState("");
  const [result, setResult] = useState(null);
  const [run, busy] = useAction();
  const send = async () => { const found = await run(() => post(`${base}/mail/test`, { to }, AUTH)); if (found) setResult(found); };
  return (
    <Modal title="Send a test" onClose={onClose} footer={<><Button onClick={onClose}>Close</Button><Button variant="primary" disabled={busy || !/^\S+@\S+\.\S+$/.test(to)} onClick={send}>{busy ? "Sending…" : "Send"}</Button></>}>
      <div className="flex flex-col gap-3">
        <Field label="Send it to"><input autoFocus type="email" value={to} onChange={(e) => { setTo(e.target.value.trim()); setResult(null); }} placeholder="you@example.com" /></Field>
        {result && <Alert tone={result.ok ? "ok" : "error"}>{result.ok ? `Sent to ${to}.` : result.error}</Alert>}
      </div>
    </Modal>
  );
}

function Wording({ env, base }) {
  const config = useAuthConfig(env);
  const defaults = useApi(`${base}/mail/messages`, AUTH);
  const [editing, setEditing] = useState(null);
  const emails = config.value.emails || {};
  return (
    <Card icon="mail-templates" flush title="Messages">
      <Loading state={defaults.data ? config.state : defaults}>
        {() => (
          <Table
            rows={MESSAGES.map(([kind, label, sentWhen]) => ({ kind, label, sentWhen, own: Boolean(emails[kind]?.subject || emails[kind]?.text) }))}
            search="messages"
            text={(m) => `${m.label} ${m.sentWhen}`}
            filters={[{ any: "Any wording", of: (m) => (m.own ? "Yours" : "Pawabase's") }]}
            onRowClick={setEditing}
            columns={[
              { label: "Message", render: (m) => <div className="flex flex-col"><b className="font-medium">{m.label}</b><small className="text-xs text-muted">{m.sentWhen}</small></div> },
              { label: "Wording", render: (m) => (m.own ? "Yours" : <span className="text-muted">Pawabase's</span>) },
            ]}
          />
        )}
      </Loading>
      {editing && <Words kind={editing.kind} label={editing.label} standard={defaults.data.data.find((m) => m.kind === editing.kind)} saved={emails[editing.kind]} env={env} emails={emails} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); config.state.reload(); }} />}
    </Card>
  );
}

function Words({ env, kind, label, standard, saved, emails, onClose, onSaved }) {
  const [subject, setSubject] = useState(saved?.subject || standard.subject);
  const [text, setText] = useState(saved?.text || standard.text);
  const [run, busy] = useAction();
  const problem = problemOf({ subject, text }, standard);
  const changed = subject !== standard.subject || text !== standard.text;
  const save = async () => {
    const { [kind]: _old, ...rest } = emails;
    const own = { ...(subject !== standard.subject ? { subject } : {}), ...(text !== standard.text ? { text } : {}) };
    if (await run(() => patch(envPath(env, "/settings"), { auth: { emails: changed ? { ...rest, [kind]: own } : rest } }), "Saved")) onSaved();
  };
  return (
    <Modal title={label} onClose={onClose}
      footer={<>{changed && <Button onClick={() => { setSubject(standard.subject); setText(standard.text); }}>Use Pawabase's wording</Button>}<Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={busy || !!problem} onClick={save}>{busy ? "Saving…" : "Save"}</Button></>}>
      <div className="flex flex-col gap-3">
        <Field label="Subject"><input value={subject} maxLength={200} onChange={(e) => setSubject(e.target.value)} /></Field>
        <Field label="Text" hint={standard.needs === "link" ? "Put {link} on a line of its own and it becomes a button." : undefined}><textarea rows={12} value={text} maxLength={5000} onChange={(e) => setText(e.target.value)} /></Field>
        {problem && <Alert tone="error">{problem}</Alert>}
      </div>
    </Modal>
  );
}
