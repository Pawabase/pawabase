// "Try it": send the call for real from the reader's browser, with their own key. The key stays in this tab (sessionStorage); the page's
// server never sees it. A response, or a plain reason it failed (often: the API only allows some websites to call it), shows below.

import { useMemo, useState } from "react";
import { Button, cn } from "@/shared/ui";
import { Icon } from "@/shared/components/icons";
import { highlight } from "@/shared/ui/code";

const KEYS = "pawabase.docs.try";
const read = () => { try { return JSON.parse(sessionStorage.getItem(KEYS) || "{}"); } catch { return {}; } };
const write = (values) => { try { sessionStorage.setItem(KEYS, JSON.stringify({ ...read(), ...values })); } catch { /* kept for this view only */ } };

const STATUS_TONE = (status) => (status >= 500 ? "text-danger" : status >= 400 ? "text-warn" : "text-ok");

function Input({ label, hint, ...props }) {
  return (
    <label className="flex min-w-0 flex-col gap-1">
      <span className="text-xs font-medium text-muted">{label}{hint && <span className="ml-1.5 font-normal text-faint">{hint}</span>}</span>
      <input {...props} className={cn("h-control-sm w-full font-mono text-ui-sm", props.className)} />
    </label>
  );
}

/** *entry*: what to call (snippets.js). *ctx*: the API's address, project and environment. */
export default function TryIt({ entry, ctx }) {
  const saved = useMemo(read, []);
  const params = useMemo(() => [...String(entry.path).matchAll(/\{([^}]+)\}/g)].map((m) => m[1]), [entry.path]);
  const [key, setKey] = useState(saved.key || "");
  const [token, setToken] = useState(saved.token || "");
  const [values, setValues] = useState({});
  const [query, setQuery] = useState(entry.kind === "list" ? "per_page=20&page=1" : "");
  const sends = ["POST", "PUT", "PATCH"].includes(entry.method) && entry.kind !== "upload";
  const [body, setBody] = useState(sends ? JSON.stringify(entry.body ?? {}, null, 2) : "");
  const [state, setState] = useState(null);

  const send = async () => {
    write({ key, token });
    let parsed;
    if (sends && body.trim()) {
      try { parsed = JSON.parse(body); } catch { setState({ error: "The body isn't valid JSON." }); return; }
    }
    const path = entry.path.replace(/\{([^}]+)\}/g, (_, name) => encodeURIComponent(values[name] || ""));
    const url = `${String(ctx.url).replace(/\/+$/, "")}${path}${query.trim() ? `?${query.trim().replace(/^\?/, "")}` : ""}`;
    const headers = { apikey: key, "x-project-id": ctx.project };
    if (token) headers.authorization = `Bearer ${token}`;
    if (parsed !== undefined) headers["content-type"] = "application/json";
    setState({ busy: true });
    const started = performance.now();
    try {
      const response = await fetch(url, { method: entry.method, headers, body: parsed !== undefined ? JSON.stringify(parsed) : undefined });
      const text = await response.text();
      let shown = text;
      try { shown = JSON.stringify(JSON.parse(text), null, 2); } catch { /* not JSON: shown as it came */ }
      setState({ status: response.status, ms: Math.round(performance.now() - started), body: shown });
    } catch {
      setState({ error: "Couldn't reach the API from this page. If it only allows some websites to call it, this page's address needs to be on that list, or try the call from your own app." });
    }
  };

  const missing = !key || params.some((p) => !values[p]);
  return (
    <div className="flex flex-col gap-3 p-3.5">
      <div className="grid gap-2.5 sm:grid-cols-2">
        <Input label="API key" hint="publishable, pb_pk_…" value={key} onChange={(e) => setKey(e.target.value.trim())} placeholder="pb_pk_…" autoComplete="off" spellCheck={false} />
        <Input label="Access token" hint="optional" value={token} onChange={(e) => setToken(e.target.value.trim())} placeholder="a signed-in person's token" autoComplete="off" spellCheck={false} />
        {params.map((p) => <Input key={p} label={p} hint="in the path" value={values[p] || ""} onChange={(e) => setValues({ ...values, [p]: e.target.value })} placeholder={p === "id" ? "the row's id" : p} />)}
        {entry.method === "GET" && <Input label="Query" hint="optional" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="filter[status]=eq.open&sort=-created_at" />}
      </div>
      {sends && (
        <label className="flex flex-col gap-1">
          <span className="text-xs font-medium text-muted">Body <span className="font-normal text-faint">JSON</span></span>
          <textarea rows={Math.min(10, Math.max(3, body.split("\n").length))} value={body} onChange={(e) => setBody(e.target.value)} spellCheck={false} className="font-mono text-ui-sm" />
        </label>
      )}
      {entry.kind === "upload" && <p className="m-0 text-ui-sm text-faint">Uploading a file isn't something this page can send; use the code on the left.</p>}
      <div className="flex items-center gap-3">
        <Button variant="primary" size="sm" busy={state?.busy} disabled={missing || entry.kind === "upload"} onClick={send}><Icon name="play" size={13} />Send request</Button>
        {missing && entry.kind !== "upload" && <span className="text-xs text-faint">{!key ? "Add a key to send it." : "Fill in the path."}</span>}
        {state?.status && <span className="ml-auto font-mono text-xs"><span className={STATUS_TONE(state.status)}>{state.status}</span><span className="text-faint"> · {state.ms} ms</span></span>}
      </div>
      {state?.error && <p className="m-0 rounded-control bg-danger-soft px-3 py-2 text-ui-sm text-danger">{state.error}</p>}
      {state?.body !== undefined && (
        <pre className="m-0 max-h-[280px] overflow-auto rounded-control bg-sunken px-3 py-2.5 font-mono text-ui-sm leading-[1.6] whitespace-pre text-fg">{highlight("json", state.body || "(empty)")}</pre>
      )}
    </div>
  );
}
