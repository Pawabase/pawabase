import { useState } from "react";
import { Button, Card, CodeBlock, Field, Select, Switch, useAction } from "../../../../components/ui";
import { envPath, put, useApi } from "../../../../lib/api";

const list = (text) => text.split(/[\s,]+/).map((t) => t.trim()).filter(Boolean);

const HOOK_CODE = `// Your flow starts with a "Manual" trigger and ends with a "Respond" block.
// It is asked about every payment before it begins.
//
// It receives:   amount, currency, email, name, description, metadata,
//                success_url, cancel_url, user_id (who is paying),
//                studio (true for the test payment in Studio)
//
// It may return any of:
//   { "amount": "250.00", "currency": "NGN" }       price it on the server
//   { "metadata": { "order_id": "..." } }            add to the payment's metadata
//   { "allow": false, "message": "Sold out" }        refuse it (403)
// and an "Fail" block refuses it with that block's status and message.`;

/** The rules a project may set. The payment logic itself is Pawabase's, so this is where a project shapes it. */
export default function Settings({ env, status, reload }) {
  const saved = status.settings;
  const flows = useApi(envPath(env, "/flows")).data?.data || [];
  const [form, setForm] = useState(() => ({
    currencies: saved.currencies.join(", "),
    min_amount: saved.min_amount ?? "",
    max_amount: saved.max_amount ?? "",
    redirect_hosts: saved.redirect_hosts.join(", "),
    expires_in_minutes: String(saved.expires_in_minutes),
    require_email: saved.require_email,
    allow_guest_payments: Boolean(saved.allow_guest_payments),
    before_start_flow: saved.before_start_flow || "",
    max_pending_per_user: String(saved.max_pending_per_user),
    allow_payouts: Boolean(saved.allow_payouts),
    max_payout_amount: saved.max_payout_amount ?? "",
  }));
  const billing = Boolean(status.billing?.enabled);
  const [run, busy] = useAction();
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const save = async () => {
    const body = {
      currencies: list(form.currencies),
      min_amount: form.min_amount === "" ? null : form.min_amount,
      max_amount: form.max_amount === "" ? null : form.max_amount,
      redirect_hosts: list(form.redirect_hosts),
      expires_in_minutes: Number(form.expires_in_minutes),
      require_email: form.require_email,
      allow_guest_payments: form.allow_guest_payments,
      before_start_flow: form.before_start_flow,
      max_pending_per_user: Number(form.max_pending_per_user),
      ...(billing ? { allow_payouts: form.allow_payouts, max_payout_amount: form.max_payout_amount === "" ? null : form.max_payout_amount } : {}),
    };
    const result = await run(() => put(envPath(env, "/integrations/bachs/settings"), body), "Settings saved");
    if (result) reload();
  };
  return (
    <div className="flex flex-col gap-4">
      <Card icon="settings" title="Rules for payments" description="The payment logic is Pawabase's own, so it is not something to edit. These are the rules you can set; every payment is checked against them before Bachs is asked." actions={<Button variant="primary" disabled={busy} onClick={save}>Save</Button>}>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Accepted currencies" hint="Such as NGN, USD. Empty accepts any currency Bachs supports."><input value={form.currencies} onChange={(e) => set({ currencies: e.target.value })} placeholder="NGN, USD" /></Field>
          <Field label="Checkout stays open for" hint="Minutes, 1 to 1440."><input value={form.expires_in_minutes} onChange={(e) => set({ expires_in_minutes: e.target.value })} inputMode="numeric" className="w-32" /></Field>
          <Field label="Smallest amount" hint="Empty for no minimum."><input value={form.min_amount} onChange={(e) => set({ min_amount: e.target.value })} placeholder="100.00" inputMode="decimal" className="w-40" /></Field>
          <Field label="Largest amount" hint="Empty for no maximum."><input value={form.max_amount} onChange={(e) => set({ max_amount: e.target.value })} placeholder="1000000.00" inputMode="decimal" className="w-40" /></Field>
        </div>
        <Field label="Allowed redirect hosts" hint="The success and cancel addresses must be on one of these hosts. Empty allows any."><input value={form.redirect_hosts} onChange={(e) => set({ redirect_hosts: e.target.value })} placeholder="shop.example.com" /></Field>
        <Field label="Unpaid payments one person may have open" hint="Stops one account from opening endless checkouts. 0 is no limit."><input value={form.max_pending_per_user} onChange={(e) => set({ max_pending_per_user: e.target.value })} inputMode="numeric" className="w-32" /></Field>
        <Switch checked={form.require_email} onChange={(v) => set({ require_email: v })} label="Require the buyer's email" hint="Refuse a payment started without one, instead of letting the checkout ask." />
        <Switch checked={form.allow_guest_payments} onChange={(v) => set({ allow_guest_payments: v })} label="Allow guest payments" hint="Let someone who is not signed in start a payment, such as a public checkout or a donation page. Off: only signed-in people can. A guest reads their payment with its reference, and is held to the open-payment limit by email, so also require the email and price the payment in a before-start flow." />
      </Card>
      {billing && (
        <Card icon="settings" title="Payouts" description="Sending money out of your Bachs balance is off until you turn it on here. Refunds and subscriptions need no setting." actions={<Button variant="primary" disabled={busy} onClick={save}>Save</Button>}>
          <Switch checked={form.allow_payouts} onChange={(v) => set({ allow_payouts: v })} label="Allow payouts from Pawabase" hint="Lets people who manage this environment send money to your saved destinations. Each one asks for a deliberate confirmation." />
          <Field label="Largest single payout" hint="A safety cap, such as 500000.00. Empty for none of Pawabase's own."><input value={form.max_payout_amount} onChange={(e) => set({ max_payout_amount: e.target.value })} placeholder="500000.00" inputMode="decimal" className="w-48" /></Field>
        </Card>
      )}
      <Card icon="flows" title="Your own rule: a before-start flow" description="Choose one of your flows to be asked about each payment before it begins. It can refuse the payment, or price it on the server so the buyer's browser never decides the amount.">
        <Field label="Flow">
          <Select value={form.before_start_flow} onChange={(v) => set({ before_start_flow: v })} aria-label="Before-start flow">
            <option value="">None</option>
            {flows.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
          </Select>
        </Field>
        <CodeBlock code={HOOK_CODE} label="Before-start flow" language="ts" />
        <p className="m-0 text-ui-sm text-muted">If the flow you chose is deleted, payments stop with an error instead of starting without your rule. What it returns is held to the rules above.</p>
      </Card>
    </div>
  );
}
