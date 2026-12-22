import { useState } from "react";
import { Alert, Badge, Button, Card, Field, PasswordField, useAction, when } from "@/shared/components/ui";
import { del, envPath, post } from "@/app/core/api";
import { Step, totals } from "@/features/integrations/bachs/shared";

/** Which key is in use, and swapping it (a rotated key, or sandbox to live). */
export default function Connection({ env, status, reload, payments }) {
  const [key, setKey] = useState("");
  const [checked, setChecked] = useState(null);
  const [sure, setSure] = useState(false);
  const [run, busy] = useAction();
  const base = envPath(env, "/integrations/bachs");
  const live = status.mode === "live";
  const check = async () => {
    const result = await run(() => post(`${base}/check`, { api_key: key.trim() }));
    if (result) setChecked(result);
  };
  const replace = async () => {
    const result = await run(() => post(`${base}/key`, { api_key: key.trim() }), "Key replaced");
    if (result) { setKey(""); setChecked(null); reload(); }
  };
  const disconnect = async () => {
    const result = await run(() => del(base), "Bachs disconnected");
    if (result !== undefined) reload();
  };
  const hook = status.webhook;
  const paid = totals(payments?.data?.data || []).by.paid;
  return (
    <div className="flex flex-col gap-4">
      <Card icon="activity" title="Health" description="Is Bachs ready to take and confirm a payment?">
        <ol className="m-0 flex list-none flex-col p-0">
          <Step n={1} done title="Key" hint={live ? "A live key: payments move real money." : "A sandbox key: payments are simulated."} />
          <Step n={2} done={hook.enabled} title="Webhook" hint={hook.enabled ? (hook.received ? `${hook.received} received, last ${when(hook.last_received_at)}` : "Connected. Nothing received yet.") : "Not connected."} />
          <Step n={3} last done={paid > 0} title="A payment confirmed" hint={paid ? `${paid} paid` : "None yet: use Test a payment."} />
        </ol>
      </Card>
      <Card icon="keys" title="Key in use" description="Kept as the BACHS_API_KEY secret. It is only ever used from the server, never sent to a browser." actions={<Badge tone={live ? "warn" : "ok"} dot>{live ? "Live" : "Sandbox"}</Badge>}>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-1 text-ui-sm">
          <span className="text-muted">Key</span><code>{status.key_hint}</code>
          <span className="text-muted">Bachs address</span><code>{live ? "api.bachs.io" : "sandbox-api.bachs.io"}</code>
        </div>
      </Card>
      <Card icon="refresh" title="Replace the key" description="Bachs checks the new key first. If it is refused, nothing changes.">
        <Field label="New secret key" className="max-w-md">
          <PasswordField value={key} onChange={(e) => { setKey(e.target.value); setChecked(null); }} placeholder="sk_live_… or sk_sandbox_…" autoComplete="off" />
        </Field>
        {checked && checked.mode !== status.mode && <Alert tone={checked.mode === "live" ? "warn" : "info"}>This is a {checked.mode} key. New payments will use {checked.mode === "live" ? "real money" : "Bachs's sandbox"}. Payments already started are settled with whichever key is current.</Alert>}
        <div className="flex flex-wrap gap-2.5">
          <Button disabled={busy || key.trim().length < 12} onClick={check}>Check key</Button>
          <Button variant="primary" disabled={busy || key.trim().length < 12} onClick={replace}>Replace key</Button>
        </div>
      </Card>
      {!live && (
        <Card icon="bolt" title="Going live" description="Bachs's sandbox and live environments share nothing.">
          <ol className="m-0 flex list-none flex-col p-0">
            <Step n={1} title="Get a live key" hint="Verify your Bachs account, then create a secret key with the same scopes in live mode." />
            <Step n={2} title="Replace the key above" hint="Pawabase switches to Bachs's live address with it." />
            <Step n={3} last title="Reconnect the webhook" hint="Open the Webhook tab and create the endpoint again: the live Bachs has its own endpoints and signing secrets." />
          </ol>
        </Card>
      )}
      <Card icon="trash" title="Disconnect" description="Stops the payment endpoints and refuses Bachs's webhook. Your two tables and every payment in them are kept, and you can install again later.">
        {sure ? (
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="text-ui-sm text-muted">Disconnect Bachs from this environment?</span>
            <Button variant="danger" disabled={busy} onClick={disconnect}>Yes, disconnect</Button>
            <Button disabled={busy} onClick={() => setSure(false)}>Keep it</Button>
          </div>
        ) : (
          <div><Button onClick={() => setSure(true)}>Disconnect</Button></div>
        )}
      </Card>
    </div>
  );
}
