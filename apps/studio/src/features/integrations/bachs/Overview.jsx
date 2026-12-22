import { Alert, Button, Card, EmptyState, Figure, Figures, Table, useAction, when } from "@/shared/components/ui";
import { envPath, post } from "@/app/core/api";
import { PaymentBadge, money, totals, volumeText } from "@/features/integrations/bachs/shared";

/** The state of things at a glance: what needs attention, the numbers and the latest payments. */
export default function Overview({ env, status, payments, go, open, reload }) {
  const [run, busy] = useAction();
  const turnOn = async () => { if (await run(() => post(envPath(env, "/integrations/bachs/billing"), {}), "Billing is on")) reload?.(); };
  const rows = payments.data?.data || [];
  const sum = totals(rows);
  const hook = status.webhook;
  return (
    <div className="flex flex-col gap-4">
      {sum.by.flagged > 0 && (
        <Alert tone="warn">
          <span className="flex flex-wrap items-center justify-between gap-3">
            <span><b>{sum.by.flagged} {sum.by.flagged === 1 ? "payment needs" : "payments need"} review.</b> Bachs completed {sum.by.flagged === 1 ? "it" : "them"}, but the amount, currency or reference does not match what was started.</span>
            <Button size="sm" onClick={() => go("payments", "flagged")}>Review</Button>
          </span>
        </Alert>
      )}
      {status.billing && !status.billing.enabled && (
        <Alert tone="info">
          <span className="flex flex-wrap items-center justify-between gap-3">
            <span><b>Refunds, subscriptions and payouts are available.</b> Turning billing on adds two tables and the billing events to your webhook. Nothing is removed and no payment is changed.</span>
            <Button size="sm" disabled={busy} onClick={turnOn}>Turn on billing</Button>
          </span>
        </Alert>
      )}
      {!hook.enabled && (
        <Alert tone="warn">
          <span className="flex flex-wrap items-center justify-between gap-3">
            <span><b>The webhook is not connected.</b> Bachs can't tell Pawabase about payments until it is. Reading a payment still checks with Bachs.</span>
            <Button size="sm" onClick={() => go("webhook")}>Connect it</Button>
          </span>
        </Alert>
      )}
      <Card flush>
        <Figures>
          <Figure label="Payments" value={sum.count.toLocaleString()} sub={payments.data?.data?.length >= 200 ? "the latest 200" : "all so far"} />
          <Figure label="Paid" value={sum.by.paid.toLocaleString()} sub={volumeText(sum.volume)} />
          <Figure label="Waiting" value={sum.by.pending.toLocaleString()} sub="started, not paid yet" />
          <Figure label="Need review" value={sum.by.flagged.toLocaleString()} tone={sum.by.flagged ? "warn" : undefined} sub={sum.by.flagged ? "does not match" : "none"} />
        </Figures>
      </Card>
      <Card flush title="Latest payments" actions={<Button size="sm" onClick={() => go("payments")}>All payments</Button>}>
        {rows.length === 0 ? (
          <EmptyState art="activity" icon="resources" title="No payments yet">Use Test a payment above, or call the route from your app.</EmptyState>
        ) : (
          <Table
            rows={rows.slice(0, 8)}
            onRowClick={open}
            pageSize={8}
            columns={[
              { label: "When", render: (r) => <span className="whitespace-nowrap" title={r.created_at}>{when(r.created_at)}</span> },
              { label: "Reference", render: (r) => <code>{r.reference}</code> },
              { label: "Amount", render: (r) => <span className="whitespace-nowrap">{money(r.amount, r.currency)}</span> },
              { label: "Status", render: (r) => <PaymentBadge status={r.status} /> },
            ]}
          />
        )}
      </Card>
    </div>
  );
}
