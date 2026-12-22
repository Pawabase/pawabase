// Setup: who sends this environment's email, and from which address.
//
// One provider per environment. "Add provider" opens a picker of logos, then asks only for what that provider needs: an API key for Sendly, Resend and
// SendGrid; an SMTP login for Mailgun, Amazon SES, Brevo, Zoho, Gmail and Postmark; a host for any other SMTP server. Without one,
// the environment sends through Pawabase mail.
//
// Everything is stored on the environment (`infra.mail`). The active provider sits at the top of that block, where the server reads
// it; keys and passwords are encrypted secrets referenced as `secret://NAME`, never stored in the block itself.

import { useEffect, useState } from "react";
import { Icon } from "../../../components/icons";
import { logoUrl } from "../../../components/ProviderLogo";
import { Alert, Badge, Button, Card, Field, Modal, Skeleton, Switch, useAction, when } from "../../../components/ui";
import { envPath, patch, post, put } from "../../../lib/api";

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

const secretName = (ref) => (String(ref || "").startsWith("secret://") ? String(ref).slice(9) : null);
const upper = (id) => String(id).toUpperCase().replace(/[^A-Z0-9]/g, "_");
const presetOfHost = (host) => (PROVIDERS.find((p) => p.smtp?.host && p.smtp.host === host) || (/^email-smtp\..+\.amazonaws\.com$/.test(host || "") ? byKey("ses") : byKey("custom"))).key;

/** The mail block as Studio edits it. An older block with one provider at the top becomes that provider. */
export function readMail(block) {
  const mail = block || {};
  let providers = Array.isArray(mail.providers) ? mail.providers : [];
  if (!providers.length && mail.kind === "sendly" && mail.api_key) {
    providers = [{ id: "sendly", kind: "sendly", preset: "sendly", name: "Sendly", api_key: mail.api_key, webhook_secret: mail.webhook_secret || "" }];
  } else if (!providers.length && mail.host) {
    const preset = presetOfHost(mail.host);
    providers = [{ id: "primary", name: byKey(preset).name, preset, host: mail.host, port: mail.port || 587, username: mail.username || "", password: mail.password || "", use_ssl: mail.use_ssl, use_tls: mail.use_tls }];
  }
  providers = providers.map((p) => (p.preset ? p : { ...p, preset: p.kind === "sendly" ? "sendly" : presetOfHost(p.host) }));
  const senders = Array.isArray(mail.senders) && mail.senders.length ? mail.senders : mail.from ? [{ name: "", email: mail.from, default: true }] : [];
  return { providers, defaultId: mail.default_provider || providers[0]?.id || null, senders, replyTo: mail.reply_to || "", suppress: Boolean(mail.suppress) };
}

/** Back to the stored block: the active provider and default sender at the top, where the server reads them. */
export function writeMail({ providers, defaultId, senders, replyTo, suppress }) {
  const active = providers.find((p) => p.id === defaultId) || providers[0];
  const sender = senders.find((s) => s.default) || senders[0];
  const base = { from: sender ? (sender.name ? `${sender.name} <${sender.email}>` : sender.email) : undefined, reply_to: replyTo || undefined, suppress: suppress || undefined };
  const list = providers.map(({ last_test, ...p }) => ({ ...p, ...(last_test ? { last_test } : {}) }));
  if (active?.kind === "sendly") {
    return { kind: "sendly", api_key: active.api_key, ...(active.webhook_secret ? { webhook_secret: active.webhook_secret } : {}), ...base, providers: list, default_provider: active.id, senders };
  }
  if (!active) return senders.length ? { providers: [], senders, reply_to: replyTo || undefined, suppress: suppress || undefined } : null;
  return {
    host: active.host, port: Number(active.port) || 587, username: active.username || undefined, password: active.password || undefined,
    ...(active.use_ssl !== undefined ? { use_ssl: active.use_ssl } : {}), ...(active.use_tls !== undefined ? { use_tls: active.use_tls } : {}),
    ...base, providers: list, default_provider: active.id, senders,
  };
}

/** What a connection check found, in one line. */
export function checkSummary(result) {
  if (!result.ok) return result.error;
  if (result.steps) return result.steps.join(" · ");
  const domains = (result.domains || []).map((d) => `${d.domain}${d.verified ? "" : " (not verified yet)"}`).join(", ");
  return `Sendly accepted the key (${result.mode === "live" ? "live" : "test"})${domains ? ` · sends from ${domains}` : ""}${result.note ? ` · ${result.note}` : ""}`;
}

/** The request that checks a provider without sending: its saved secrets, or what is typed now. */
export function checkRequest(def, values, saved) {
  if (def.kind === "sendly") return { provider: "sendly", api_key: values.api_key || null, api_key_secret: values.api_key ? null : secretName(saved?.api_key) };
  const smtp = connectionOf(def, values, saved);
  return {
    host: smtp.host, port: smtp.port, username: smtp.username || null,
    password: values.password || null, password_secret: values.password ? null : secretName(saved?.password),
  };
}

/** Host, port and login for an SMTP provider, from what its form holds. A login that is a saved secret stays a reference. */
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

export function Delivery({ env, environment, setup, onSaved }) {
  const base = envPath(env);
  const [state, setState] = useState(null);
  const [form, setForm] = useState(null); // { def, saved } while a provider's credentials are being entered
  const [picking, setPicking] = useState(false);
  const [run, busy] = useAction();
  useEffect(() => { if (environment.data && !state) setState(readMail(environment.data.infra?.mail)); }, [environment.data]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!state) return <Skeleton />;

  const active = state.providers.find((p) => p.id === state.defaultId) || state.providers[0] || null;
  const persist = async (next, message) => {
    const ok = await run(() => patch(base, { infra: { mail: writeMail(next) } }), message);
    if (ok) { setState(next); environment.reload(); onSaved?.(); }
    return ok;
  };
  const check = async (provider) => {
    const def = byKey(provider.preset);
    const result = await post(`${base}/mail/connection`, checkRequest(def, valuesOf(def, provider), provider));
    const last_test = { ok: result.ok, at: new Date().toISOString(), detail: checkSummary(result) };
    await persist({ ...state, providers: state.providers.map((p) => (p.id === provider.id ? { ...p, last_test } : p)) }, result.ok ? `${def.name} is working` : null);
  };
  const testKey = active?.kind === "sendly" && setup?.sendly?.mode === "test";
  const sender = state.senders.find((x) => x.default) || state.senders[0] || null;
  const [editingSender, setEditingSender] = [form === "sender", (on) => setForm(on ? "sender" : null)];

  return (
    <div className="flex flex-col gap-5">
      <Card icon="send" title="Provider" description={active ? "Everything this environment sends goes through it." : "Where this environment's email is sent from."}
        actions={<>
          {active && <Switch size="sm" checked={state.suppress} onChange={(v) => persist({ ...state, suppress: v }, v ? "Sending paused" : "Sending resumed")} label="Pause sending" />}
          <Button size="sm" variant={active ? "default" : "primary"} onClick={() => setPicking(true)}><Icon name="plus" />{active ? "Change provider" : "Add provider"}</Button>
        </>}>
        {active
          ? <Current provider={active} sender={sender} replyTo={state.replyTo} testKey={testKey} busy={busy} onCheck={() => check(active)} onEdit={() => setForm({ def: byKey(active.preset), saved: active })}
              onRemove={() => confirm(`Stop using ${active.name}? Mail goes back to Pawabase mail.`) && persist({ ...state, providers: [], defaultId: null }, "Back to Pawabase mail")} />
          : <PawabaseMail setup={setup} sender={sender} replyTo={state.replyTo} onEditSender={() => setEditingSender(true)} />}
      </Card>

      {picking && <PickerModal current={active?.preset} onClose={() => setPicking(false)} onPick={(def) => { setPicking(false); setForm({ def, saved: null }); }} />}
      {editingSender && <SenderModal sender={sender} replyTo={state.replyTo} busy={busy} onClose={() => setEditingSender(false)} onSave={async (name, email) => {
        const senders = [{ name, email, default: true }, ...state.senders.filter((x) => x !== sender)];
        if (await persist({ ...state, senders, replyTo: "" }, "Saved")) setEditingSender(false);
      }} />}
      {form && form !== "sender" && <ProviderModal base={base} def={form.def} saved={form.saved} sender={sender} replyTo={state.replyTo} onClose={() => setForm(null)} onSave={async (provider, from, replyTo) => {
        const others = state.senders.filter((x) => !x.default && x.email !== from.email);
        const senders = [{ ...from, default: true }, ...others];
        if (await persist({ ...state, providers: [provider], defaultId: provider.id, senders, replyTo }, `${provider.name} saved`)) setForm(null);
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

export function Current({ provider, sender, replyTo, testKey, busy, onCheck, onEdit, onRemove }) {
  const def = byKey(provider.preset);
  const detail = provider.kind === "sendly" ? "api.sendlyai.com" : `${provider.host}:${provider.port}`;
  const [checking, setChecking] = useState(false);
  return (
    <div className="flex items-center gap-3 max-wide-tablet:flex-wrap">
      <Mark name={provider.preset} size={44} />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="flex flex-wrap items-center gap-2"><b className="text-heading">{def.name}</b>{testKey && <Badge tone="warn" dot>Test key: nothing is delivered</Badge>}</span>
        <small className="truncate text-xs text-muted">{sender ? <>From {sender.name ? `${sender.name} <${sender.email}>` : sender.email}{replyTo ? ` · replies to ${replyTo}` : ""} · </> : <span className="text-warn">No from address · </span>}<span className="font-mono">{detail}</span></small>
        {provider.last_test && <small className={`text-xs ${provider.last_test.ok ? "text-ok" : "text-danger"}`}>{provider.last_test.ok ? "Working" : "Failed"} {when(provider.last_test.at)}: {provider.last_test.detail}</small>}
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
  const keep = async (value, previous, name, description) => {
    if (!value) return previous || "";
    const existing = secretName(previous) || name;
    await put(`${base}/secrets/${existing}`, { value, description });
    return `secret://${existing}`;
  };
  const save = async () => {
    setBusy(true);
    try {
      const id = saved?.id || Date.now().toString(36);
      const from = { name: values.from_name.trim(), email: values.from_email.trim() };
      const last_test = result ? { ok: result.ok, at: new Date().toISOString(), detail: checkSummary(result) } : saved?.last_test;
      const out = { id, preset: def.key, name: def.name, ...(last_test ? { last_test } : {}) };
      if (def.kind === "sendly") {
        const api_key = await keep(values.api_key, saved?.api_key, `SENDLY_API_KEY_${upper(id)}`, "Sendly API key");
        await onSave({ ...out, kind: "sendly", api_key, webhook_secret: saved?.webhook_secret || "" }, from, values.reply_to.trim());
        return;
      }
      const password = await keep(values.password, saved?.password, `MAIL_SMTP_PASSWORD_${upper(id)}`, `${def.name} password`);
      const { host, port, username } = connectionOf(def, values, saved);
      await onSave({ ...out, host, port, username: def.tokenIsLogin ? password : username, password }, from, values.reply_to.trim());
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
