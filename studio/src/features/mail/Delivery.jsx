// Setup: who sends this environment's email, and from which address.
//
// One provider per environment. "Add provider" opens a picker of logos, then asks only for what that provider needs: an API key for Sendly, Resend and
// SendGrid; an SMTP login for Mailgun, Amazon SES, Brevo, Zoho, Gmail and Postmark; a host for any other SMTP server. Without one,
// the environment sends through Pawabase mail.
//
// It is all one saved block (`/mail/provider`). The server seals it: a key or password comes back as a mask, and sending the mask back
// keeps the stored value.

import { useState } from "react";
import { Icon } from "@/shared/components/icons";
import { logoUrl } from "@/shared/components/ProviderLogo";
import { Alert, Badge, Button, Card, Field, Modal, Skeleton, Switch, useAction } from "@/shared/components/ui";
import { envPath, post, put } from "@/app/core/api";

const SES_REGIONS = ["us-east-1", "us-east-2", "us-west-1", "us-west-2", "eu-west-1", "eu-west-2", "eu-west-3", "eu-central-1", "eu-north-1", "ap-south-1", "ap-southeast-1", "ap-southeast-2", "ap-northeast-1", "ca-central-1", "sa-east-1", "af-south-1"];
const key = (id, label, extra = {}) => ({ id, label, secret: true, ...extra });

/** What each provider asks for. `smtp` is what is fixed about it; `fields` is everything the person types. */
export const PROVIDERS = [
  { key: "sendly", name: "Sendly", kind: "sendly", tagline: "Email API", fields: [key("api_key", "API key", { placeholder: "sk_live_…", hint: "Sendly dashboard → API keys. A key starting sk_test_ is accepted but never delivers." })] },
  { key: "resend", name: "Resend", tagline: "Email API", smtp: { host: "smtp.resend.com", port: 465, username: "resend" }, fields: [key("password", "API key", { placeholder: "re_…", hint: "Resend dashboard → API Keys." })] },
  { key: "sendgrid", name: "SendGrid", tagline: "Email API", smtp: { host: "smtp.sendgrid.net", port: 587, username: "apikey" }, fields: [key("password", "API key", { placeholder: "SG.…", hint: "SendGrid → Settings → API Keys, with Mail Send permission." })] },
  { key: "postmark", name: "Postmark", tagline: "Transactional email", smtp: { host: "smtp.postmarkapp.com", port: 587 }, tokenIsLogin: true, fields: [key("password", "Server API token", { hint: "Postmark → your server → API Tokens." })] },
  { key: "mailgun", name: "Mailgun", tagline: "Email API", smtp: { host: "smtp.mailgun.org", port: 587 }, fields: [{ id: "username", label: "SMTP username", placeholder: "postmaster@mg.yourdomain.com" }, key("password", "SMTP password", { hint: "Mailgun → Sending → Domain settings → SMTP credentials." })] },
  { key: "ses", name: "Amazon SES", tagline: "AWS email", smtp: { port: 587 }, host: (v) => `email-smtp.${v.region || "us-east-1"}.amazonaws.com`, fields: [{ id: "region", label: "Region", options: SES_REGIONS, initial: "us-east-1" }, { id: "username", label: "SMTP username", placeholder: "AKIA…" }, key("password", "SMTP password", { hint: "SES → SMTP settings → Create SMTP credentials. These are not your AWS access keys." })] },
  { key: "brevo", name: "Brevo", tagline: "Email", smtp: { host: "smtp-relay.brevo.com", port: 587 }, fields: [{ id: "username", label: "Login", placeholder: "you@yourdomain.com" }, key("password", "SMTP key", { hint: "Brevo → SMTP & API → SMTP." })] },
  { key: "zoho", name: "Zoho Mail", tagline: "Your own mailbox", smtp: { host: "smtp.zoho.com", port: 465 }, fields: [{ id: "username", label: "Email address", placeholder: "team@yourdomain.com" }, key("password", "Password", { hint: "Use an application-specific password if two-factor sign-in is on." })] },
  { key: "gmail", name: "Gmail", tagline: "Your own mailbox", smtp: { host: "smtp.gmail.com", port: 587 }, fields: [{ id: "username", label: "Gmail address", placeholder: "you@gmail.com" }, key("password", "App password", { hint: "Google Account → Security → App passwords. Your normal password does not work." })] },
  { key: "custom", name: "Other SMTP", tagline: "Any mail server", fields: [{ id: "host", label: "Host", placeholder: "smtp.example.com" }, { id: "port", label: "Port", initial: "587", hint: "465 uses SSL, 587 uses STARTTLS." }, { id: "username", label: "Username" }, key("password", "Password")] },
];
const byKey = (k) => PROVIDERS.find((p) => p.key === k) || PROVIDERS[PROVIDERS.length - 1];

const presetOfHost = (host) => (PROVIDERS.find((p) => p.smtp?.host && p.smtp.host === host) || (/^email-smtp\..+\.amazonaws\.com$/.test(host || "") ? byKey("ses") : byKey("custom"))).key;

/** "Acme <team@acme.com>" as its two parts; either can be missing. */
export function parseSender(from) {
  const text = (from || "").trim();
  const match = /^(.*?)\s*<([^<>]*)>$/.exec(text);
  if (!match) return { name: "", email: text };
  const quoted = /^"(.*)"$/.exec(match[1]);
  return { name: quoted ? quoted[1].replace(/\\(.)/g, "$1") : match[1], email: match[2].trim() };
}

/** Both parts as one address. A name with a comma or another special character is quoted, or mail servers read it as two addresses. */
export function senderText({ name, email }) {
  if (!name) return email;
  const safe = /[()<>[\]:;@\\,."]/.test(name) ? `"${name.replace(/(["\\])/g, "\\$1")}"` : name;
  return `${safe} <${email}>`;
}

/** The saved block as Studio shows it: the provider, if there is one, and who mail is from. */
export function readMail(block) {
  const mail = block || {};
  const preset = mail.kind === "sendly" ? "sendly" : mail.host ? presetOfHost(mail.host) : null;
  const sender = mail.from ? parseSender(mail.from) : null;
  return { provider: preset && { ...mail, preset }, sender, replyTo: mail.reply_to || "", suppress: Boolean(mail.suppress) };
}

/** The block a provider's form saves. A key left empty keeps the saved one. */
export function writeProvider(def, values, saved) {
  if (def.kind === "sendly") return { kind: "sendly", api_key: values.api_key || saved?.api_key, webhook_secret: saved?.webhook_secret || undefined };
  const { host, port, username } = connectionOf(def, values, saved);
  const same = saved?.host === host && saved?.port === port;
  return { host, port, username: username || undefined, password: values.password || saved?.password || undefined, ...(same ? { use_ssl: saved.use_ssl, use_tls: saved.use_tls } : {}) };
}

/** What a connection check found, in one line. */
export function checkSummary(result) {
  if (!result.ok) return result.error;
  if (result.steps) return result.steps.join(" · ");
  const domains = (result.domains || []).map((d) => `${d.domain}${d.verified ? "" : " (not verified yet)"}`).join(", ");
  return `Sendly accepted the key (${result.mode === "live" ? "live" : "test"})${domains ? ` · sends from ${domains}` : ""}${result.note ? ` · ${result.note}` : ""}`;
}

/** The request that checks a provider without sending. What is left empty, the server takes from what is saved. */
export function checkRequest(def, values, saved) {
  if (def.kind === "sendly") return { provider: "sendly", api_key: values.api_key || null };
  const { host, port, username } = connectionOf(def, values, saved);
  return { host, port, username: username || null, password: values.password || null, use_ssl: saved?.use_ssl, use_tls: saved?.use_tls };
}

/** Host, port and login for an SMTP provider, from what its form holds. A login that is the token itself (Postmark) stays masked. */
export function connectionOf(def, values, saved) {
  const host = def.host ? def.host(values) : def.smtp?.host || (values.host || "").trim();
  const port = Number(def.smtp?.port || values.port) || 587;
  const username = def.tokenIsLogin ? values.password || saved?.username || "" : def.smtp?.username ?? (values.username || "").trim();
  return { host, port, username };
}

/** A provider's form values from what is saved: the plain fields come back, secrets stay empty ("leave empty to keep"). */
export function valuesOf(def, saved) {
  const values = {};
  for (const field of def.fields) {
    if (field.secret) values[field.id] = "";
    else if (field.id === "region") values.region = (saved?.host || "").replace(/^email-smtp\./, "").replace(/\.amazonaws\.com$/, "") || field.initial;
    else values[field.id] = saved?.[field.id] != null ? String(saved[field.id]) : field.initial || "";
  }
  return values;
}

export function Delivery({ env, saved, setup, onSaved }) {
  const base = envPath(env);
  const [form, setForm] = useState(null); // { def, saved } while a provider's credentials are being entered
  const [picking, setPicking] = useState(false);
  const [editingSender, setEditingSender] = useState(false);
  const [tested, setTested] = useState(null);
  const [run, busy] = useAction();
  if (saved.error && !saved.data) return <Alert tone="error">{saved.error.message || String(saved.error)}</Alert>;
  if (!saved.data) return <Skeleton />;

  const block = saved.data.provider;
  const { provider, sender, replyTo, suppress } = readMail(block);
  const persist = async (next, message) => {
    const ok = await run(() => put(`${base}/mail/provider`, next), message);
    if (ok) { setTested(null); saved.reload(); onSaved?.(); }
    return ok;
  };
  const check = async () => {
    const def = byKey(provider.preset);
    const result = await run(() => post(`${base}/mail/connection`, checkRequest(def, valuesOf(def, provider), provider)));
    if (result) setTested(result);
  };
  const testKey = provider?.kind === "sendly" && setup?.sendly?.mode === "test";

  return (
    <div className="flex flex-col gap-5">
      <Card icon="send" title="Provider" description={provider ? "Everything this environment sends goes through it." : "Where this environment's email is sent from."}
        actions={<>
          {provider && <Switch size="sm" checked={suppress} onChange={(v) => persist({ ...block, suppress: v }, v ? "Sending paused" : "Sending resumed")} label="Pause sending" />}
          <Button size="sm" variant={provider ? "default" : "primary"} onClick={() => setPicking(true)}><Icon name="plus" />{provider ? "Change provider" : "Add provider"}</Button>
        </>}>
        {provider
          ? <Current provider={provider} sender={sender} replyTo={replyTo} testKey={testKey} tested={tested} busy={busy} onCheck={check} onEdit={() => setForm({ def: byKey(provider.preset), saved: provider })}
              onRemove={() => confirm(`Stop using ${byKey(provider.preset).name}? Its saved key is deleted, and mail goes back to Pawabase mail.`) && persist({ from: block.from, reply_to: block.reply_to }, "Back to Pawabase mail")} />
          : <PawabaseMail setup={setup} sender={sender} replyTo={replyTo} onEditSender={() => setEditingSender(true)} />}
      </Card>

      {picking && <PickerModal current={provider?.preset} onClose={() => setPicking(false)} onPick={(def) => { setPicking(false); setForm({ def, saved: null }); }} />}
      {editingSender && <SenderModal sender={sender} replyTo={replyTo} busy={busy} onClose={() => setEditingSender(false)} onSave={async (name, email) => {
        if (await persist({ from: senderText({ name, email: "" }), reply_to: email || undefined }, "Saved")) setEditingSender(false);
      }} />}
      {form && <ProviderModal base={base} def={form.def} saved={form.saved} sender={sender} replyTo={replyTo} onClose={() => setForm(null)} onSave={async (next) => {
        if (await persist({ ...next, suppress: suppress || undefined }, `${form.def.name} saved`)) setForm(null);
      }} />}
    </div>
  );
}

/** Step one of adding a provider: pick it by its logo. */
function PickerModal({ current, onClose, onPick }) {
  return (
    <Modal title="Add a provider" onClose={onClose} footer={<Button onClick={onClose}>Cancel</Button>}>
      <p className="m-0 mb-3 text-ui-sm text-muted">Choose where your email is sent from. You will only be asked for what that provider needs.</p>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {PROVIDERS.filter((p) => p.key !== current).map((p) => (
          <button key={p.key} type="button" onClick={() => onPick(p)}
            className="flex min-w-0 items-center gap-3 rounded-control border border-line bg-surface px-3 py-2.5 text-left transition-colors hover:border-line-strong hover:bg-hover focus-visible:outline-2 focus-visible:outline-brand">
            <Mark name={p.key} size={34} />
            <span className="flex min-w-0 flex-col"><b className="truncate text-ui font-medium">{p.name}</b><small className="truncate text-xs text-muted">{p.tagline}</small></span>
          </button>
        ))}
      </div>
    </Modal>
  );
}

/** A provider's mark on the white tile every provider logo sits on; a plain mail icon for "any other SMTP". */
export function Mark({ name, size = 36 }) {
  const logo = logoUrl(name);
  return (
    <span aria-hidden="true" className="grid shrink-0 place-items-center overflow-hidden rounded-control border border-line bg-white" style={{ width: size, height: size }}>
      {logo ? <img src={logo} alt="" width={size - 10} height={size - 10} className="object-contain" /> : <span className="text-[#1a1f27]"><Icon name="mail" size={Math.round(size * 0.5)} /></span>}
    </span>
  );
}

export function Current({ provider, sender, replyTo, testKey, tested, busy, onCheck, onEdit, onRemove }) {
  const def = byKey(provider.preset);
  const detail = provider.kind === "sendly" ? "api.sendlyai.com" : `${provider.host}:${provider.port}`;
  const [checking, setChecking] = useState(false);
  return (
    <div className="flex items-center gap-3 max-wide-tablet:flex-wrap">
      <Mark name={provider.preset} size={44} />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="flex flex-wrap items-center gap-2"><b className="text-heading">{def.name}</b>{testKey && <Badge tone="warn" dot>Test key: nothing is delivered</Badge>}</span>
        <small className="truncate text-xs text-muted">{sender ? <>From {sender.name ? `${sender.name} <${sender.email}>` : sender.email}{replyTo ? ` · replies to ${replyTo}` : ""} · </> : <span className="text-warn">No from address · </span>}<span className="font-mono">{detail}</span></small>
        {tested && <small className={`text-xs ${tested.ok ? "text-ok" : "text-danger"}`}>{tested.ok ? "Working" : "Failed"}: {checkSummary(tested)}</small>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={checking || busy} onClick={async () => { setChecking(true); try { await onCheck(); } finally { setChecking(false); } }}>{checking ? "Checking…" : "Check"}</Button>
        <Button size="sm" onClick={onEdit}>Edit</Button>
        <Button size="sm" variant="danger" disabled={busy} onClick={onRemove}>Remove</Button>
      </div>
    </div>
  );
}

export function PawabaseMail({ setup, sender, replyTo, onEditSender }) {
  const sending = setup?.configured && !setup?.suppressed;
  return (
    <div className="flex items-start gap-3">
      <div className="flex min-w-0 flex-col gap-1">
        <b className="text-heading">Pawabase mail</b>
        {sending
          ? <p className="m-0 text-ui text-muted">On by default, so email works without any setup. It is free, goes out from Pawabase's address with your sender's name, and replies go to your reply-to address. Add your own provider to send from your own domain.</p>
          : <p className="m-0 text-ui text-muted">Pawabase's default mail is not switched on for this server, so messages are recorded but not sent. Add a provider to start sending.</p>}
        {sending && onEditSender && (
          <p className="m-0 text-ui-sm text-muted">Sent as <b className="font-medium-plus text-fg">{sender?.name || "Pawabase"}</b>{replyTo || sender?.email ? <> · replies to <b className="font-medium-plus text-fg">{replyTo || sender.email}</b></> : ""} · <button type="button" className="text-brand hover:underline" onClick={onEditSender}>Edit</button></p>
        )}
      </div>
    </div>
  );
}

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function ProviderModal({ base, def, saved, sender, replyTo, onClose, onSave }) {
  const start = () => ({ ...valuesOf(def, saved), from_name: sender?.name || "", from_email: sender?.email || "", reply_to: replyTo || "" });
  const [values, setValues] = useState(start);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (id, value) => setValues((v) => ({ ...v, [id]: value }));
  const typed = (field) => values[field.id] || (field.secret && saved ? "kept" : "");
  const ready = EMAIL.test(values.from_email.trim()) && def.fields.every((f) => (f.options ? true : f.id === "port" ? true : Boolean(typed(f))));
  const test = async () => {
    setBusy(true);
    try { setResult(await post(`${base}/mail/connection`, checkRequest(def, values, saved))); } catch (e) { setResult({ ok: false, error: e.message }); } finally { setBusy(false); }
  };
  const save = async () => {
    setBusy(true);
    try {
      const from = senderText({ name: values.from_name.trim(), email: values.from_email.trim() });
      await onSave({ ...writeProvider(def, values, saved), from, reply_to: values.reply_to.trim() || undefined });
    } finally { setBusy(false); }
  };
  return (
    <Modal title={saved ? `Edit ${def.name}` : `Connect ${def.name}`} onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button disabled={busy || !ready} onClick={test}>Check</Button><Button variant="primary" disabled={busy || !ready} onClick={save}>{busy ? "Saving…" : "Save"}</Button></>}>
      <div className="flex flex-col gap-3">
        <div className="flex items-center gap-3"><Mark name={def.key} size={40} /><div className="flex flex-col"><b>{def.name}</b><small className="text-muted">{def.tagline}</small></div></div>
        {def.fields.map((field) => (
          <Field key={field.id} label={field.label} hint={field.secret && saved ? "Stored encrypted. Leave empty to keep it." : field.hint}>
            {field.options
              ? <select value={values[field.id]} onChange={(e) => set(field.id, e.target.value)}>{field.options.map((o) => <option key={o} value={o}>{o}</option>)}</select>
              : <input type={field.secret ? "password" : "text"} value={values[field.id]} onChange={(e) => set(field.id, field.secret ? e.target.value.trim() : e.target.value)}
                  placeholder={field.secret && saved ? "••••••••" : field.placeholder} autoComplete={field.secret ? "new-password" : "off"} />}
          </Field>
        ))}
        <div className="mt-1 border-t border-line pt-3">
          <p className="m-0 mb-2 text-ui font-medium-plus">Send from</p>
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)] gap-2 max-phone:grid-cols-1">
            <Field label="Name" optional><input value={values.from_name} onChange={(e) => set("from_name", e.target.value)} placeholder="Acme" /></Field>
            <Field label="Address" hint={def.kind === "sendly" ? "On a domain you have verified in Sendly." : "On a domain this provider is allowed to send for."}><input type="email" value={values.from_email} onChange={(e) => set("from_email", e.target.value.trim())} placeholder="team@yourdomain.com" /></Field>
          </div>
          <Field label="Replies go to" optional><input type="email" value={values.reply_to} onChange={(e) => set("reply_to", e.target.value.trim())} placeholder="support@yourdomain.com" /></Field>
        </div>
        {result && <Alert tone={result.ok ? "ok" : "error"}>{result.ok ? <>{def.kind === "sendly" ? "" : "Connected: "}{checkSummary(result)}</> : result.error}</Alert>}
      </div>
    </Modal>
  );
}

/** The name Pawabase mail sends as, and the address replies go to. */
function SenderModal({ sender, replyTo, busy, onClose, onSave }) {
  const [name, setName] = useState(sender?.name || "");
  const [email, setEmail] = useState(replyTo || sender?.email || "");
  return (
    <Modal title="Sender" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={busy || !name.trim()} onClick={() => onSave(name.trim(), email.trim())}>Save</Button></>}>
      <div className="flex flex-col gap-3">
        <Field label="Sender name" hint="Shown as who the email is from."><input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="Acme" /></Field>
        <Field label="Replies go to" optional><input type="email" value={email} onChange={(e) => setEmail(e.target.value.trim())} placeholder="support@yourdomain.com" /></Field>
      </div>
    </Modal>
  );
}
