import { useState } from "react";
import { Alert, Button, Field, Modal, Select, Switch, useAction } from "@/shared/components/ui";
import { envPath, post } from "@/app/core/api";
import { returnAddresses } from "@/features/integrations/bachs/shared";

/** The currencies Bachs can price in. */
export const CURRENCIES = ["NGN", "USD", "GHS", "KES", "UGX", "TZS", "ZMW", "MWK", "RWF", "XAF", "XOF"];
const AMOUNT = /^[0-9]+(\.[0-9]+)?$/;

/** What a person typed in the test form, as the body of the test-payment call. Returns `{ error }` when something is wrong. */
export function testBody(form) {
  if (!AMOUNT.test(form.amount) || Number(form.amount) <= 0) return { error: 'The amount is a number above zero, such as "100.00".' };
  if (!/^[A-Za-z]{3}$/.test(form.currency)) return { error: "The currency is three letters, such as NGN." };
  if (form.email && !form.email.includes("@")) return { error: "That email address does not look right." };
  let metadata;
  if (form.metadata.trim()) {
    try {
      metadata = JSON.parse(form.metadata);
    } catch {
      return { error: "Metadata must be a JSON object, such as {\"order\": \"77\"}." };
    }
    if (!metadata || typeof metadata !== "object" || Array.isArray(metadata)) return { error: "Metadata must be a JSON object, such as {\"order\": \"77\"}." };
  }
  const back = form.back === "custom" ? { success_url: form.success_url.trim(), cancel_url: form.cancel_url.trim() || undefined } : returnAddresses(form.back);
  if (!back.success_url) return { error: "Enter the address to send the buyer to after paying." };
  return {
    body: {
      amount: form.amount,
      currency: form.currency.toUpperCase(),
      email: form.email.trim() || undefined,
      name: form.name.trim() || undefined,
      description: form.description.trim() || undefined,
      metadata,
      ...back,
    },
  };
}

const START = { amount: "100.00", currency: "NGN", email: "", name: "", description: "", metadata: "", back: "overview", success_url: "", cancel_url: "", open: true };

/** A button and a form for trying a payment through the same route the project's app calls. */
export default function TestPayment({ env, onStarted }) {
  const [shown, setShown] = useState(false);
  const [form, setForm] = useState(START);
  const [error, setError] = useState(null);
  const [made, setMade] = useState(null);
  const [run, busy] = useAction();
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const close = () => { setShown(false); setMade(null); setError(null); };
  const start = async () => {
    const { body, error: bad } = testBody(form);
    setError(bad || null);
    if (bad) return;
    const result = await run(() => post(envPath(env, "/integrations/bachs/test-payment"), body));
    if (!result) return;
    setMade(result);
    onStarted?.(result);
    if (form.open && result.checkout_url) window.open(result.checkout_url, "_blank", "noopener");
  };
  return (
    <>
      <Button variant="primary" onClick={() => setShown(true)}>Test a payment</Button>
      {shown && (
        <Modal
          title="Test a payment"
          onClose={close}
          footer={
            made ? (
              <Button variant="primary" onClick={close}>Done</Button>
            ) : (
              <><Button onClick={close}>Cancel</Button><Button variant="primary" disabled={busy} onClick={start}>Start payment</Button></>
            )
          }
        >
          {made ? (
            <div className="flex flex-col gap-3">
              <Alert tone="ok">The payment was started. It stays pending until it is paid at Bachs.</Alert>
              <Field label="Checkout link">
                <a className="min-w-0 break-all font-mono text-ui-sm text-fg underline decoration-line-strong underline-offset-4 hover:decoration-brand" href={made.checkout_url} target="_blank" rel="noreferrer">{made.checkout_url}</a>
              </Field>
              <Field label="Reference"><code>{made.reference}</code></Field>
            </div>
          ) : (
            <div className="flex flex-col gap-4">
              <p className="m-0 text-ui text-muted">Starts a real checkout through the same route your app calls. With a sandbox key, no money moves.</p>
              <div className="flex gap-3">
                <Field label="Amount"><input value={form.amount} onChange={(e) => set({ amount: e.target.value })} inputMode="decimal" className="w-32" /></Field>
                <Field label="Currency">
                  <Select value={form.currency} onChange={(v) => set({ currency: v })} aria-label="Currency">
                    {CURRENCIES.map((c) => <option key={c} value={c}>{c}</option>)}
                  </Select>
                </Field>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label="Buyer's email" hint="Optional. Bachs asks for it if left empty."><input type="email" value={form.email} onChange={(e) => set({ email: e.target.value })} placeholder="ada@example.com" /></Field>
                <Field label="Buyer's name" hint="Optional."><input value={form.name} onChange={(e) => set({ name: e.target.value })} placeholder="Ada Lovelace" /></Field>
              </div>
              <Field label="Description" hint="Optional. Kept with the payment."><input value={form.description} onChange={(e) => set({ description: e.target.value })} placeholder="Pro plan, first month" /></Field>
              <Field label="Metadata" hint='Optional. A JSON object kept with the payment, such as {"order": "77"}.'>
                <textarea rows={3} className="font-mono text-ui-sm" value={form.metadata} onChange={(e) => set({ metadata: e.target.value })} placeholder='{"order": "77"}' />
              </Field>
              <Field label="After paying, send the buyer to">
                <Select value={form.back} onChange={(v) => set({ back: v })} aria-label="After paying">
                  <option value="overview">This Overview page</option>
                  <option value="payments">The Payments tab</option>
                  <option value="custom">Another address…</option>
                </Select>
              </Field>
              {form.back === "custom" && (
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="Success address"><input value={form.success_url} onChange={(e) => set({ success_url: e.target.value })} placeholder="https://shop.example.com/thanks" /></Field>
                  <Field label="Cancel address" hint="Optional."><input value={form.cancel_url} onChange={(e) => set({ cancel_url: e.target.value })} placeholder="https://shop.example.com/cart" /></Field>
                </div>
              )}
              <Switch checked={form.open} onChange={(v) => set({ open: v })} label="Open the checkout in a new tab" />
              {error && <Alert tone="warn">{error}</Alert>}
            </div>
          )}
        </Modal>
      )}
    </>
  );
}
