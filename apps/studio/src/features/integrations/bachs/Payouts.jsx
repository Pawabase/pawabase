import { useState } from "react";
import { Alert, Badge, Button, Card, EmptyState, Field, Figure, Figures, Loading, Modal, Select, Switch, Table, useAction, when } from "@/shared/components/ui";
import { envPath, post, useApi } from "@/app/core/api";
import { money } from "@/features/integrations/bachs/shared";

const TONE = { completed: "ok", processing: "neutral", pending: "neutral", failed: "danger" };

/** Send money out of the Bachs balance. A second, deliberate step: money leaves, so it asks for a tick first. */
function SendPayout({ env, destinations, onClose, onSent }) {
  const [run, busy] = useAction();
  const usable = destinations.filter((d) => d.usable);
  const [form, setForm] = useState({ destination: usable[0]?.id || "", amount: "", narration: "", sure: false });
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const ready = form.destination && /^[0-9]+(\.[0-9]+)?$/.test(form.amount) && Number(form.amount) > 0 && form.sure;
  const send = async () => {
    const body = { destination: form.destination, amount: form.amount, ...(form.narration ? { narration: form.narration } : {}) };
    if (await run(() => post(envPath(env, "/integrations/bachs/payouts"), body), "Payout sent to Bachs")) { onSent(); onClose(); }
  };
  return (
    <Modal title="Send a payout" subtitle="Moves money out of your Bachs balance. The destination receives the amount; Bachs's fee is charged on top." onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={busy || !ready} onClick={send}>Send payout</Button></>}>
      <Field label="To">
        <Select value={form.destination} onChange={(v) => set({ destination: v })} aria-label="Destination">
          {usable.map((d) => <option key={d.id} value={d.id}>{d.name} · {d.bank || d.type} {d.account || ""} · {d.currency}</option>)}
        </Select>
      </Field>
      <Field label="Amount" hint="What the destination receives, such as 50000.00."><input value={form.amount} onChange={(e) => set({ amount: e.target.value })} inputMode="decimal" className="w-48" autoFocus /></Field>
      <Field label="Narration" hint="Optional. Shown on the transfer."><input value={form.narration} onChange={(e) => set({ narration: e.target.value })} maxLength={200} /></Field>
      <Switch checked={form.sure} onChange={(v) => set({ sure: v })} label="I want to send this money out of my Bachs balance" hint="A payout can't be undone from Pawabase." />
    </Modal>
  );
}

/** What is in the balance, where money can go, and what was sent. Off until the project turns payouts on in Settings. */
export default function Payouts({ env, status, go }) {
  const allowed = Boolean(status.settings?.allow_payouts);
  const balances = useApi(envPath(env, "/integrations/bachs/balances"));
  const dests = useApi(envPath(env, "/integrations/bachs/payout-destinations"));
  const sent = useApi(envPath(env, "/integrations/bachs/payouts"), { interval: 20000 });
  const [sending, setSending] = useState(false);
  const destinations = dests.data?.data || [];
  const cap = status.settings?.max_payout_amount;
  return (
    <div className="flex flex-col gap-4">
      {!allowed && (
        <Alert tone="info">
          <span className="flex flex-wrap items-center justify-between gap-3">
            <span><b>Payouts are off.</b> Pawabase will not send money out of your Bachs balance until you turn them on.</span>
            <Button size="sm" onClick={() => go("settings")}>Open settings</Button>
          </span>
        </Alert>
      )}
      <Card flush title="Balance" description="What Bachs holds for you, by currency.">
        <Loading state={balances}>
          {() => (balances.data?.balances || []).length === 0 ? (
            <EmptyState art="activity" icon="resources" title="Nothing in the balance">Collected payments land here once they settle.</EmptyState>
          ) : (
            <Figures>
              {balances.data.balances.map((b) => <Figure key={b.currency} label={b.currency} value={money(b.available, b.currency)} sub={Number(b.pending) ? `${money(b.pending, b.currency)} pending` : "available"} />)}
            </Figures>
          )}
        </Loading>
      </Card>
      <Card flush title="Where money can go" description="Saved destinations. Add and approve them in the Bachs dashboard.">
        <Loading state={dests}>
          {() => destinations.length === 0 ? (
            <EmptyState art="activity" icon="resources" title="No destinations yet">Add a bank account or wallet in the Bachs dashboard, then it shows here.</EmptyState>
          ) : (
            <Table
              rows={destinations}
              columns={[
                { label: "Name", render: (d) => <span className="font-medium-plus">{d.name}</span> },
                { label: "Where", render: (d) => `${d.bank || d.type} ${d.account || ""}` },
                { label: "Currency", render: (d) => d.currency },
                { label: "Status", render: (d) => <Badge tone={d.usable ? "neutral" : "warn"}>{d.usable ? "usable" : d.status}</Badge> },
              ]}
            />
          )}
        </Loading>
      </Card>
      <Card flush title="Payouts" description={cap ? `Sent from Pawabase. One payout may be at most ${cap}.` : "Sent from Pawabase."} actions={<Button size="sm" variant="primary" disabled={!allowed || !destinations.some((d) => d.usable)} onClick={() => setSending(true)}>Send a payout</Button>}>
        <Loading state={sent}>
          {() => (sent.data?.data || []).length === 0 ? (
            <EmptyState art="activity" icon="resources" title="No payouts yet">Payouts you send from here are listed with their outcome.</EmptyState>
          ) : (
            <Table
              rows={sent.data.data}
              columns={[
                { label: "When", render: (p) => <span className="whitespace-nowrap" title={p.created_at}>{when(p.created_at)}</span>, sort: (p) => p.created_at },
                { label: "Amount", render: (p) => <span className="whitespace-nowrap">{money(p.amount, p.currency)}</span> },
                { label: "Fee", render: (p) => (p.fee ? money(p.fee, p.currency) : <span className="text-faint">—</span>) },
                { label: "Status", render: (p) => <Badge tone={TONE[p.status] || "neutral"} dot>{p.status}</Badge> },
                { label: "Reference", render: (p) => <code>{p.reference}</code> },
                { label: "Why", render: (p) => p.failure || <span className="text-faint">—</span> },
              ]}
            />
          )}
        </Loading>
      </Card>
      {sending && <SendPayout env={env} destinations={destinations} onClose={() => setSending(false)} onSent={() => { sent.reload(); balances.reload(); }} />}
    </div>
  );
}
