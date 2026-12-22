// "Try it" inside Studio: the same panel readers get on the published reference, but sent through Studio's explorer proxy, so no key
// is needed and none enters the browser. A call goes as anyone (the anonymous role), or as one of your users once you sign in as them
// here; that session is shared by every endpoint on the page and kept only in this tab.

import { createContext, useContext, useMemo, useState } from "react";
import { Button, Segmented, cn } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import { highlight } from "@/shared/ui/code";
import { post } from "@/app/core/api";

/** What every Try it panel on the page shares: the environment, the API version and who calls are sent as. */
export const TryContext = createContext({ env: "", version: "v1", session: null, setSession: () => {} });

const STATUS_TONE = (status) => (status >= 500 ? "text-danger" : status >= 400 ? "text-warn" : "text-ok");

function Input({ label, hint, ...props }) {
  return (
    <label className="flex min-w-0 flex-col gap-1">
      <span className="text-xs font-medium text-muted">{label}{hint && <span className="ml-1.5 font-normal text-faint">{hint}</span>}</span>
      <input {...props} className={cn("h-control-sm w-full font-mono text-ui-sm", props.className)} />
    </label>
  );
}

/** Sign in as one of the environment's users (with their second factor when they have one), or paste a token. */
function SignIn({ env, onSession }) {
  const [form, setForm] = useState({ email: "", password: "", code: "", mfa_token: "" });
  const [pasting, setPasting] = useState(false);
  const [token, setToken] = useState("");
  const [state, setState] = useState({});
  const submit = async (e) => {
    e.preventDefault();
    setState({ busy: true });
    try {
      const result = await post("/sign-in", { env, ...form }, { service: "explorer" });
      if (result.mfa_required) {
        setForm((f) => ({ ...f, password: "", mfa_token: result.mfa_token }));
        setState({ message: "Enter the code from their authenticator." });
      } else if (result.access_token) {
        onSession({ token: result.access_token, who: form.email });
      } else setState({ error: "That didn't sign in." });
    } catch (error) {
      setState({ error: error.message || "That didn't sign in." });
    }
  };
  if (pasting) {
    return (
      <div className="flex flex-col gap-2">
        <Input label="Access token" value={token} onChange={(e) => setToken(e.target.value.trim())} placeholder="eyJ…" autoComplete="off" spellCheck={false} />
        <div className="flex items-center gap-2">
          <Button size="sm" variant="primary" disabled={!token} onClick={() => onSession({ token: token.replace(/^bearer\s+/i, ""), who: "a pasted token" })}>Use it</Button>
          <Button size="sm" variant="ghost" onClick={() => setPasting(false)}>Sign in instead</Button>
        </div>
      </div>
    );
  }
  return (
    <form className="flex flex-col gap-2" onSubmit={submit}>
      <div className="grid gap-2.5 sm:grid-cols-2">
        {form.mfa_token ? (
          <Input label="Code" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value.trim() })} placeholder="123456" autoComplete="one-time-code" />
        ) : (
          <>
            <Input label="User's email" type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} placeholder="ada@example.com" autoComplete="off" />
            <Input label="Their password" type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} autoComplete="off" />
          </>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" type="submit" busy={state.busy} disabled={form.mfa_token ? !form.code : !form.email || !form.password}>Sign in as them</Button>
        <Button size="sm" variant="ghost" onClick={() => setPasting(true)}>Paste a token</Button>
        {state.message && <span className="text-xs text-muted">{state.message}</span>}
        {state.error && <span className="text-xs text-danger">{state.error}</span>}
      </div>
    </form>
  );
}

/** *entry*: what to call (docs/snippets.js). */
export default function StudioTryIt({ entry }) {
  const { env, version, session, setSession } = useContext(TryContext);
  const params = useMemo(() => [...String(entry.path).matchAll(/\{([^}]+)\}/g)].map((m) => m[1]), [entry.path]);
  const [as, setAs] = useState(session ? "user" : "anyone");
  const [values, setValues] = useState({});
  const [query, setQuery] = useState(entry.kind === "list" ? "per_page=20&page=1" : "");
  const sends = ["POST", "PUT", "PATCH"].includes(entry.method) && entry.kind !== "upload";
  const [body, setBody] = useState(sends ? JSON.stringify(entry.body ?? {}, null, 2) : "");
  const [state, setState] = useState(null);

  const send = async () => {
    let parsed;
    if (sends && body.trim()) {
      try { parsed = JSON.parse(body); } catch { setState({ error: "The body isn't valid JSON." }); return; }
    }
    const endpoint = entry.path.replace(/\{([^}]+)\}/g, (_, name) => encodeURIComponent(values[name] || ""));
    const queryValues = Object.fromEntries(new URLSearchParams(query.trim().replace(/^\?/, "")));
    setState({ busy: true });
    try {
      const result = await post("/request", {
        env, version, method: entry.method, endpoint, query: queryValues, headers: {},
        body: parsed, body_present: parsed !== undefined, content_type: "application/json",
        access_token: as === "user" ? session?.token || "" : "",
      }, { service: "explorer" });
      const shown = typeof result.body === "string" ? result.body : JSON.stringify(result.body, null, 2);
      setState({ status: result.status, ms: Math.round(result.duration_ms ?? 0), body: shown ?? "" });
    } catch (error) {
      setState({ error: error.message || "The request couldn't be sent." });
    }
  };

  const needsUser = as === "user" && !session;
  const missing = needsUser || params.some((p) => !values[p]);
  return (
    <div className="flex flex-col gap-3 p-3.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-medium text-muted">Send as</span>
        <Segmented options={[["anyone", "Anyone"], ["user", "A signed-in user"]]} value={as} onChange={setAs} />
        {as === "user" && session && (
          <span className="flex min-w-0 items-center gap-1.5 text-xs text-muted">
            <Icon name="users" size={13} /><span className="truncate">{session.who}</span>
            <button type="button" onClick={() => setSession(null)} className="border-0 bg-transparent p-0 text-xs text-faint hover:text-fg">Sign out</button>
          </span>
        )}
      </div>
      {needsUser && <SignIn env={env} onSession={setSession} />}
      {(params.length > 0 || entry.method === "GET") && (
        <div className="grid gap-2.5 sm:grid-cols-2">
          {params.map((p) => <Input key={p} label={p} hint="in the path" value={values[p] || ""} onChange={(e) => setValues({ ...values, [p]: e.target.value })} placeholder={p === "id" ? "the row's id" : p} />)}
          {entry.method === "GET" && <Input label="Query" hint="optional" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="filter[status]=eq.open&sort=-created_at" />}
        </div>
      )}
      {sends && (
        <label className="flex flex-col gap-1">
          <span className="text-xs font-medium text-muted">Body <span className="font-normal text-faint">JSON</span></span>
          <textarea rows={Math.min(10, Math.max(3, body.split("\n").length))} value={body} onChange={(e) => setBody(e.target.value)} spellCheck={false} className="font-mono text-ui-sm" />
        </label>
      )}
      <div className="flex items-center gap-3">
        <Button variant="primary" size="sm" busy={state?.busy} disabled={missing} onClick={send}><Icon name="play" size={13} />Send request</Button>
        {missing && <span className="text-xs text-faint">{needsUser ? "Sign in as a user first." : "Fill in the path."}</span>}
        {state?.status && <span className="ml-auto font-mono text-xs"><span className={STATUS_TONE(state.status)}>{state.status}</span><span className="text-faint"> · {state.ms} ms</span></span>}
      </div>
      {state?.error && <p className="m-0 rounded-control bg-danger-soft px-3 py-2 text-ui-sm text-danger">{state.error}</p>}
      {state?.body !== undefined && (
        <pre className="m-0 max-h-[320px] overflow-auto rounded-control bg-sunken px-3 py-2.5 font-mono text-ui-sm leading-[1.6] whitespace-pre text-fg">{highlight("json", state.body || "(empty)")}</pre>
      )}
    </div>
  );
}
