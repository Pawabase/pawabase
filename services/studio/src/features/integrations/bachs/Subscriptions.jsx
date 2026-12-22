import { useState } from "react";
import { Badge, Button, Card, EmptyState, Field, Loading, Modal, Select, Table, useAction, when } from "@/shared/components/ui";
import { envPath, post, useApi } from "@/app/core/api";
import { money } from "@/features/integrations/bachs/shared";

const TONE = { active: "ok", trialing: "ok", past_due: "warn", unpaid: "danger", canceled: "neutral" };
const EVERY = { day: "day", week: "week", month: "month", year: "year" };
const price = (p) => `${money(p.amount, p.currency)}${p.interval ? ` / ${p.frequency > 1 ? `${p.frequency} ` : ""}${EVERY[p.interval] || p.interval}` : ""}`;

/** Make a plan: a product at a fixed price, recurring when it has an interval. Bachs sells subscriptions from these. */
function NewPlan({ env, onClose, onMade }) {
  const [run, busy] = useAction();
  const [form, setForm] = useState({ name: "", amount: "", currency: "USD", interval: "month", trial_days: "" });
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const ready = form.name.trim() && /^[0-9]+(\.[0-9]+)?$/.test(form.amount) && form.currency.trim().length === 3;
  const save = async () => {
    const body = { name: form.name.trim(), amount: form.amount, currency: form.currency.trim().toUpperCase() };
    if (form.interval) { body.interval = form.interval; if (form.trial_days) body.trial_days = Number(form.trial_days); }
    const made = await run(() => post(envPath(env, "/integrations/bachs/products"), body), "Plan created");
    if (made) { onMade(); onClose(); }
  };
  return (
    <Modal title="New plan" subtitle="Bachs bills the buyer each period at this price." onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={busy || !ready} onClick={save}>Create plan</Button></>}>
      <Field label="Name"><input value={form.name} onChange={(e) => set({ name: e.target.value })} placeholder="Pro" autoFocus /></Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Price" hint='A decimal, such as "5.00".'><input value={form.amount} onChange={(e) => set({ amount: e.target.value })} inputMode="decimal" placeholder="5.00" /></Field>
        <Field label="Currency" hint="Bachs does not offer NGN subscriptions yet."><input value={form.currency} onChange={(e) => set({ currency: e.target.value })} maxLength={3} className="w-24 uppercase" /></Field>
      </div>
      <Field label="Billed">
        <Select value={form.interval} onChange={(v) => set({ interval: v })} aria-label="Billed">
          <option value="month">Every month</option>
          <option value="year">Every year</option>
          <option value="week">Every week</option>
          <option value="day">Every day</option>
          <option value="">Once (not a subscription)</option>
        </Select>
      </Field>
      {form.interval && <Field label="Free trial" hint="Days before the first charge. Empty for none."><input value={form.trial_days} onChange={(e) => set({ trial_days: e.target.value })} inputMode="numeric" className="w-28" /></Field>}
    </Modal>
  );
}

/** The plans you sell, and who has subscribed. Access should follow a subscription's status, which Pawabase keeps in step with Bachs. */
export default function Subscriptions({ env }) {
  const plans = useApi(envPath(env, "/integrations/bachs/products"));
  const subs = useApi(envPath(env, "/resources/bachs_subscriptions/records"), { params: { per_page: 100, sort: "-created_at" }, interval: 15000 });
  const [making, setMaking] = useState(false);
  const [run, busy] = useAction();
  const names = Object.fromEntries((plans.data?.data || []).map((p) => [p.id, p.name]));
  const archive = async (p) => { if (await run(() => post(envPath(env, `/integrations/bachs/products/${encodeURIComponent(p.id)}/archive`)), "Plan archived")) plans.reload(); };
  return (
    <div className="flex flex-col gap-4">
      <Card flush title="Plans" description="What buyers can subscribe to. Your app starts one with POST /rest/v1/bachs/subscriptions and the plan's id." actions={<Button size="sm" variant="primary" onClick={() => setMaking(true)}>New plan</Button>}>
        <Loading state={plans}>
          {() => (plans.data?.data || []).length === 0 ? (
            <EmptyState art="activity" icon="resources" title="No plans yet">Make a plan with an interval to sell a subscription.</EmptyState>
          ) : (
            <Table
              rows={plans.data.data}
              columns={[
                { label: "Plan", render: (p) => <span className="font-medium-plus">{p.name}</span> },
                { label: "Price", render: (p) => <span className="whitespace-nowrap">{price(p)}</span> },
                { label: "Type", render: (p) => (p.recurring ? "Subscription" : "One-time") },
                { label: "Status", render: (p) => <Badge tone={p.status === "active" ? "neutral" : "warn"}>{p.status}</Badge> },
                { label: "Id", render: (p) => <code>{p.id}</code> },
                { label: "", render: (p) => (p.status === "active" ? <Button size="sm" disabled={busy} onClick={(e) => { e.stopPropagation(); archive(p); }}>Archive</Button> : null) },
              ]}
            />
          )}
        </Loading>
      </Card>
      <Card flush title="Subscribers" description="Each person's subscription as Bachs reports it. Give access from the status, never from the checkout redirect." actions={<Button size="sm" onClick={subs.reload}>Refresh</Button>}>
        <Loading state={subs}>
          {() => (subs.data?.data || []).length === 0 ? (
            <EmptyState art="activity" icon="resources" title="No subscribers yet">A subscription appears here once Bachs confirms the buyer's first payment.</EmptyState>
          ) : (
            <Table
              rows={subs.data.data}
              columns={[
                { label: "Since", render: (s) => <span className="whitespace-nowrap" title={s.created_at}>{when(s.created_at)}</span>, sort: (s) => s.created_at },
                { label: "Person", render: (s) => <code>{s.user_id || "—"}</code> },
                { label: "Plan", render: (s) => names[s.product_id] || <code>{s.product_id}</code> },
                { label: "Price", render: (s) => <span className="whitespace-nowrap">{price(s)}</span> },
                { label: "Status", render: (s) => <Badge tone={TONE[s.status] || "neutral"}>{s.status}</Badge>, sort: (s) => s.status },
                { label: "Next", render: (s) => (s.status === "canceled" ? <span className="text-faint">ended {when(s.canceled_at)}</span> : <span className="whitespace-nowrap">{s.cancel_at_period_end ? "ends" : "renews"} {when(s.next_billed_at || s.current_period_end)}</span>) },
              ]}
            />
          )}
        </Loading>
      </Card>
      {making && <NewPlan env={env} onClose={() => setMaking(false)} onMade={plans.reload} />}
    </div>
  );
}
