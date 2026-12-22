import { useState } from "react";
import { Alert, Badge, Button, Card, CopyText, Field, PasswordField, Table, useAction, when } from "@/shared/components/ui";
import { envPath, post } from "@/app/core/api";
import { publicAddress } from "@/features/integrations/bachs/shared";

/** What each event Bachs sends does here. */
const EVENTS = [
  ["collection.succeeded", "A payment was collected", "Pawabase asks Bachs about the checkout and, if it matches, marks the payment paid."],
  ["checkout.completed", "A buyer finished a checkout", "Same check as above. Whichever arrives first settles it; the other finds it already settled."],
  ["collection.failed", "A payment attempt failed", "Checked with Bachs; the payment stays pending because the checkout stays open for another try."],
  ["checkout.expired", "A checkout ran out of time", "Checked with Bachs, then the payment is marked expired."],
];

/** Where Bachs delivers, whether it is arriving, and how to reconnect it. */
export default function Webhook({ env, status, reload }) {
  const hook = status.webhook;
  const [secret, setSecret] = useState("");
  const [note, setNote] = useState(null);
  const [run, busy] = useAction();
  const base = envPath(env, "/integrations/bachs/webhook");
  const recreate = async () => {
    const result = await run(() => post(base, { public_url: publicAddress() }), undefined);
    if (result?.status === "connected") { setNote(null); reload(); } else if (result?.reason) setNote(result.reason);
  };
  const save = async () => {
    const result = await run(() => post(base, { secret: secret.trim() }), "Signing secret saved");
    if (result) { setSecret(""); setNote(null); reload(); }
  };
  return (
    <div className="flex flex-col gap-4">
      <Card icon="webhooks" title="Delivery" description="Bachs posts each event here. Every delivery is signed, and Pawabase checks the signature, and its age, before anything runs." actions={<Badge tone={hook.enabled ? "ok" : "warn"} dot>{hook.enabled ? "Connected" : "Not connected"}</Badge>}>
        <div className="flex min-w-0 flex-col gap-2 rounded-control border border-line bg-sunken px-3 py-2.5">
          <span className="text-ui-sm text-muted">Address</span>
          <CopyText text={hook.url} label="Webhook address" className="font-mono text-ui-sm" />
        </div>
        <div className="grid gap-3 text-ui-sm sm:grid-cols-3">
          <div><div className="text-muted">Received</div><div className="text-display-sm font-semibold tabular-nums">{hook.received.toLocaleString()}</div></div>
          <div><div className="text-muted">Last delivery</div><div className="text-heading font-medium">{hook.last_received_at ? when(hook.last_received_at) : "None yet"}</div></div>
          <div><div className="text-muted">Verification</div><div className="text-heading font-medium">HMAC-SHA256, 5 min</div></div>
        </div>
        <p className="m-0 text-ui-sm text-muted">Deliveries are handled inside Pawabase. It is not an inbound hook or a flow you can open or change; to react to payments, use the events on the Build tab.</p>
      </Card>
      <Card flush title="Events it listens to" description="Anything else Bachs sends is recorded and ignored.">
        <Table rows={EVENTS} pageSize={10} columns={[
          { label: "Event", render: (r) => <code>{r[0]}</code> },
          { label: "When", render: (r) => r[1] },
          { label: "What Pawabase does", render: (r) => <span className="text-ui-sm text-muted">{r[2]}</span> },
        ]} />
      </Card>
      <Card icon="keys" title="Reconnect" description="If deliveries stopped, or the endpoint was deleted at Bachs, make a new one. Or paste the signing secret of an endpoint you made yourself.">
        {note && <Alert tone="warn">{note}</Alert>}
        <div><Button disabled={busy} onClick={recreate}>Create the endpoint at Bachs</Button></div>
        <div className="flex flex-wrap items-end gap-2.5">
          <Field label="Signing secret" hint="Starts with whsec_. Replaces the one in use, so the endpoint must be the one pointing at the address above." className="w-full max-w-md">
            <PasswordField value={secret} onChange={(e) => setSecret(e.target.value)} placeholder="whsec_…" autoComplete="off" />
          </Field>
          <Button disabled={busy || secret.trim().length < 16} onClick={save}>Save secret</Button>
        </div>
      </Card>
    </div>
  );
}
