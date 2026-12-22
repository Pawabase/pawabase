import { useMemo, useState } from "react";
import { Badge, Button, Card, CopyText, Details, EmptyState, Field, Loading, Modal, SearchInput, Segmented, Table, useAction, when } from "@/shared/components/ui";
import { envPath, post } from "@/app/core/api";
import { PaymentBadge, STATUSES, STATUS_HELP, money } from "@/features/integrations/bachs/shared";

const REFUND_TONE = { processing: "neutral", refunded: "neutral", partially_refunded: "neutral", failed: "warn" };
const REFUND_TEXT = { processing: "Refund in progress", refunded: "Refunded", partially_refunded: "Partly refunded", failed: "Refund failed" };
/** A payment takes one refund, in full or in part, and only once it is paid and has none under way or done. */
const refundable = (p) => p.status === "paid" && !["processing", "refunded", "partially_refunded"].includes(p.refund_status || "");

/** Refund a paid payment. Bachs finishes it in the background and tells Pawabase, which updates the payment. */
function Refund({ env, payment, onClose, onDone }) {
  const [run, busy] = useAction();
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const bad = amount !== "" && (!/^[0-9]+(\.[0-9]+)?$/.test(amount) || Number(amount) <= 0 || Number(amount) > Number(payment.amount));
  const send = async () => {
    const body = { ...(amount ? { amount } : {}), ...(reason ? { reason } : {}) };
    if (await run(() => post(envPath(env, `/integrations/bachs/payments/${encodeURIComponent(payment.reference)}/refund`), body), "Refund started")) onDone();
  };
  return (
    <Modal title="Refund this payment" subtitle={`${money(payment.amount, payment.currency)} · ${payment.reference}`} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={busy || bad} onClick={send}>{amount ? `Refund ${money(amount, payment.currency)}` : "Refund all of it"}</Button></>}>
      <Field label="Amount" hint={`Leave empty to refund all ${money(payment.amount, payment.currency)}. A payment takes one refund, so a part now means no more later.`} error={bad ? `A decimal above zero, up to ${payment.amount}.` : undefined}><input value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="decimal" placeholder={payment.amount} className="w-40" autoFocus /></Field>
      <Field label="Reason" hint="Optional. Kept with the refund."><input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} /></Field>
      <p className="m-0 text-ui-sm text-muted">Bank transfers can't be refunded; cards and mobile money can. Bachs will say if this one can't.</p>
    </Modal>
  );
}

/** One payment in full, and what is worth doing to it: ask Bachs again, or refund it. */
export function PaymentDetail({ env, payment, billing, onClose, onChanged }) {
  const [run, busy] = useAction();
  const [say, setSay] = useState(null);
  const [refunding, setRefunding] = useState(false);
  const check = async () => {
    const result = await run(() => post(envPath(env, `/integrations/bachs/payments/${encodeURIComponent(payment.reference)}/check`)));
    if (result) { setSay(result.status); onChanged(); }
  };
  return (
    <Modal
      title={money(payment.amount, payment.currency)}
      subtitle={payment.reference}
      onClose={onClose}
      width="lg"
      footer={(
        <>
          {payment.status === "pending" && payment.checkout_url && <a className="inline-flex h-control items-center px-3 text-ui text-fg underline decoration-line-strong underline-offset-4 hover:decoration-brand" href={payment.checkout_url} target="_blank" rel="noreferrer">Open the checkout</a>}
          {billing && refundable(payment) && <Button disabled={busy} onClick={() => setRefunding(true)}>Refund</Button>}
          <Button disabled={busy} onClick={check}>Check with Bachs</Button>
          <Button variant="primary" onClick={onClose}>Done</Button>
        </>
      )}
    >
      <div className="flex flex-wrap items-center gap-3">
        <PaymentBadge status={payment.status} />
        <span className="text-ui-sm text-muted">{STATUS_HELP[payment.status]}</span>
        {payment.refund_status && <Badge tone={REFUND_TONE[payment.refund_status] || "neutral"}>{REFUND_TEXT[payment.refund_status] || payment.refund_status}{payment.refunded_amount ? ` · ${money(payment.refunded_amount, payment.currency)}` : ""}</Badge>}
      </div>
      {say && <p className="m-0 text-ui-sm text-muted">Bachs says: <b className="text-fg">{say}</b>.</p>}
      <Details value={payment} hide={["id", "updated_at", "user_id"]} />
      <CopyText text={payment.reference} label="Reference" className="font-mono text-ui-sm" />
      {refunding && <Refund env={env} payment={payment} onClose={() => setRefunding(false)} onDone={() => { setRefunding(false); onChanged(); }} />}
    </Modal>
  );
}

/** Every payment, searchable and filterable by status. */
export default function Payments({ env, payments, status, setStatus, billing }) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(null);
  const rows = payments.data?.data || [];
  const counts = useMemo(() => Object.fromEntries(STATUSES.map((s) => [s, rows.filter((r) => r.status === s).length])), [rows]);
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return rows.filter((r) => (status === "all" || r.status === status) && (!q || `${r.reference} ${r.email || ""} ${r.name || ""} ${r.description || ""} ${r.checkout_id || ""}`.toLowerCase().includes(q)));
  }, [rows, query, status]);
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-3">
        <SearchInput value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search reference, email or description" className="w-full max-w-sm" />
        <Segmented options={[["all", `All ${rows.length}`], ...STATUSES.filter((s) => counts[s] > 0 || s === status).map((s) => [s, `${s[0].toUpperCase()}${s.slice(1)} ${counts[s]}`])]} value={status} onChange={setStatus} />
        <Button size="sm" onClick={payments.reload}>Refresh</Button>
      </div>
      <Card flush>
        <Loading state={payments}>
          {() => shown.length === 0 ? (
            <EmptyState art="activity" icon="resources" title={rows.length ? "No payment matches" : "No payments yet"}>{rows.length ? "Try another status or search." : "Start a test payment from the Overview tab, or call the route from your app."}</EmptyState>
          ) : (
            <Table
              rows={shown}
              onRowClick={setOpen}
              columns={[
                { label: "When", render: (r) => <span className="whitespace-nowrap" title={r.created_at}>{when(r.created_at)}</span>, sort: (r) => r.created_at },
                { label: "Reference", render: (r) => <code>{r.reference}</code> },
                { label: "Amount", render: (r) => <span className="whitespace-nowrap">{money(r.amount, r.currency)}</span>, sort: (r) => Number(r.amount) },
                { label: "Status", render: (r) => <span className="inline-flex items-center gap-2"><PaymentBadge status={r.status} />{r.refund_status && <span className="text-ui-sm text-muted">{REFUND_TEXT[r.refund_status] || r.refund_status}</span>}</span>, sort: (r) => r.status },
                { label: "Buyer", render: (r) => r.email || <span className="text-faint">—</span> },
                { label: "Method", render: (r) => r.payment_method || <span className="text-faint">—</span> },
              ]}
            />
          )}
        </Loading>
      </Card>
      {open && <PaymentDetail env={env} payment={open} billing={billing} onClose={() => setOpen(null)} onChanged={() => { payments.reload(); setOpen(null); }} />}
    </div>
  );
}
