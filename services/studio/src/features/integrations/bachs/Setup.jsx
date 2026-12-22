import { useState } from "react";
import { Alert, Badge, Button, Card, CopyText, Field, PasswordField, Switch, useAction } from "@/shared/components/ui";
import { envPath, post } from "@/app/core/api";
import { Step, publicAddress } from "@/features/integrations/bachs/shared";

/** First time: add the key, then install. */
export default function Setup({ env, status, reload }) {
  const [key, setKey] = useState("");
  const [checked, setChecked] = useState(null);
  const [secret, setSecret] = useState("");
  const [dropOld, setDropOld] = useState(true);
  const [run, busy] = useAction();
  const tables = status.table_state || [];
  const stuck = tables.filter((t) => t.state === "unusable");
  const old = status.legacy || {};
  const oldItems = Object.entries(old).filter(([, items]) => items?.length);
  const base = envPath(env, "/integrations/bachs");
  const check = async () => {
    const result = await run(() => post(`${base}/check`, { api_key: key.trim() }));
    if (result) setChecked(result);
  };
  const install = async () => {
    const result = await run(() => post(`${base}/install`, { api_key: key.trim(), public_url: publicAddress(), webhook_secret: secret.trim() || undefined, replace_legacy: oldItems.length > 0 && dropOld }), "Bachs installed");
    if (result) reload();
  };
  return (
    <Card icon="link" title="Set up Bachs" description="Add your key and install. Everything it adds is an ordinary table, flow and route that you can read and change.">
      <ol className="m-0 flex list-none flex-col p-0">
        <Step n={1} done={Boolean(checked)} title="Add your Bachs key" hint="Create a secret key in the Bachs Developer Portal with the View payments and Create & charge scopes (and Webhooks, so the webhook can be made for you). Use a sandbox key (sk_sandbox_…) while you build.">
          <Field label="Secret key" className="max-w-md">
            <PasswordField value={key} onChange={(e) => { setKey(e.target.value); setChecked(null); }} placeholder="sk_sandbox_…" autoComplete="off" />
          </Field>
          <div className="flex flex-wrap items-center gap-2.5">
            <Button disabled={busy || key.trim().length < 12} onClick={check}>Check key</Button>
            {checked && <Badge tone={checked.mode === "live" ? "warn" : "ok"} dot>{checked.mode === "live" ? "Live key: real money" : "Sandbox key: simulated money"}</Badge>}
          </div>
        </Step>
        <Step n={2} last title="Install" hint="Adds your two tables, turns on the built-in payment endpoints, and connects Bachs's webhook so a payment is confirmed the moment it is made.">
          <ul className="m-0 flex list-none flex-col gap-1 p-0 text-ui-sm text-muted">
            <li><b className="font-semibold text-fg">2 tables of yours:</b> <code>bachs_payments</code> and <code>bachs_events</code>, to read, query and build on</li>
            <li><b className="font-semibold text-fg">Built in, by Pawabase:</b> the payment endpoints, the webhook and the checks that decide a payment is paid. Not something to edit or delete</li>
            <li><b className="font-semibold text-fg">For your own rules:</b> settings, a before-start flow and events</li>
          </ul>
          <ul className="m-0 flex list-none flex-col gap-1 p-0 text-ui-sm">
            {tables.map((t) => (
              <li key={t.name} className="flex flex-wrap items-center gap-2">
                <code>{t.name}</code>
                {t.state === "missing" && <Badge>Will be created</Badge>}
                {t.state === "usable" && <Badge tone="ok" dot>Your table is used as it is, with its data</Badge>}
                {t.state === "unusable" && <Badge tone="danger" dot>Can't be used</Badge>}
                {t.state === "unusable" && <span className="text-muted">{t.problems.join("; ")}. Fix it in Data → Tables, or remove it.</span>}
              </li>
            ))}
          </ul>
          {oldItems.length > 0 && (
            <Alert tone="warn">
              <span className="flex flex-col gap-2">
                <span><b>The first version of this integration is still here.</b> Pawabase now runs it itself, so these editable pieces are no longer needed: {oldItems.map(([kind, items]) => `${kind}: ${items.join(", ")}`).join("; ")}.</span>
                <Switch checked={dropOld} onChange={setDropOld} label="Remove them when I install" hint="Your payments and tables are not touched." />
              </span>
            </Alert>
          )}
          <details className="text-ui-sm text-muted">
            <summary className="cursor-pointer select-none text-fg">I already made the webhook in Bachs</summary>
            <div className="mt-2.5 flex flex-col gap-2">
              <p className="m-0">Paste its signing secret. Without it, Pawabase creates the endpoint for you when Bachs can reach this server.</p>
              <div className="max-w-md"><PasswordField value={secret} onChange={(e) => setSecret(e.target.value)} placeholder="whsec_…" autoComplete="off" /></div>
              <CopyText text={status.webhook.url} label="Webhook address" className="font-mono text-ui-sm" />
            </div>
          </details>
          <div><Button variant="primary" disabled={busy || key.trim().length < 12 || stuck.length > 0 || (oldItems.length > 0 && !dropOld)} onClick={install}>Install Bachs</Button></div>
        </Step>
      </ol>
    </Card>
  );
}
