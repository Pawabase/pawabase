import { useEffect, useState } from "react";
import { useSection } from "@/app/shell/Layout";
import { Alert, Badge, Button, PageHead, SectionTabs, buttonClass, useAction } from "@/shared/components/ui";
import { envPath, post, useApi } from "@/app/core/api";
import Build from "@/features/integrations/bachs/Build";
import Connection from "@/features/integrations/bachs/Connection";
import Events from "@/features/integrations/bachs/Events";
import Overview from "@/features/integrations/bachs/Overview";
import Payments, { PaymentDetail } from "@/features/integrations/bachs/Payments";
import Payouts from "@/features/integrations/bachs/Payouts";
import Security from "@/features/integrations/bachs/Security";
import Settings from "@/features/integrations/bachs/Settings";
import Subscriptions from "@/features/integrations/bachs/Subscriptions";
import TestPayment from "@/features/integrations/bachs/TestPayment";
import { paymentForReturn } from "@/features/integrations/bachs/shared";
import Webhook from "@/features/integrations/bachs/Webhook";

const BASE_TABS = [["overview", "Overview"], ["payments", "Payments"], ["events", "Events"], ["webhook", "Webhook"], ["settings", "Settings"], ["connection", "Connection"], ["build", "Build"]];
const BILLING_TABS = [["subscriptions", "Subscriptions"], ["payouts", "Payouts"]];
/** Subscriptions and payouts appear once the owner turns billing on; until then Bachs is just payments. */
const tabsFor = (billing) => (billing ? [...BASE_TABS.slice(0, 3), ...BILLING_TABS, ...BASE_TABS.slice(3)] : BASE_TABS);
const HEAD = {
  overview: "Where things stand: what needs your attention, the numbers, and the latest payments.",
  payments: "Every payment started through Bachs. Open one to see it in full, to ask Bachs about it again, or to refund it.",
  subscriptions: "The plans you sell and who has subscribed. Access follows the subscription's status.",
  payouts: "What Bachs holds for you, where money can go, and what you have sent.",
  events: "What Bachs has told Pawabase, and what was done about each delivery.",
  webhook: "How Bachs reaches Pawabase, and how to reconnect it.",
  settings: "The rules you set for payments, and your own function that is asked about each one first.",
  connection: "The key in use, swapping it, and disconnecting.",
  build: "Call it from your app, react to payments, and find what it installed.",
};

const LEAVE = ["bachs_return", "checkout_id"];

/** The buyer is back from Bachs: ask Bachs about the payment right now and say plainly what happened, instead of leaving it to the webhook. */
export function ReturnNotice({ env, onSettled }) {
  const params = new URLSearchParams(typeof window === "undefined" ? "" : window.location.search);
  const kind = params.get("bachs_return");
  const checkout = params.get("checkout_id");
  const found = useApi(kind === "paid" && checkout ? envPath(env, "/resources/bachs_payments/records") : null, { params: { "filter[checkout_id]": `eq.${checkout}` } });
  const [outcome, setOutcome] = useState(null);
  const [gone, setGone] = useState(false);
  // Bachs may hand back the checkout's own id or the token in its address: look at recent payments for either before giving up.
  const recent = useApi(kind === "paid" && checkout && !found.loading && !found.data?.data?.length ? envPath(env, "/resources/bachs_payments/records") : null, { params: { sort: "-created_at", per_page: 50 } });
  const near = paymentForReturn(recent.data?.data, checkout);
  const payment = found.data?.data?.[0] || near;
  useEffect(() => {
    if (!payment || outcome) return;
    let cancelled = false;
    post(envPath(env, `/integrations/bachs/payments/${encodeURIComponent(payment.reference)}/check`), {})
      .then((result) => { if (!cancelled) { setOutcome(result); onSettled?.(); } })
      .catch((error) => { if (!cancelled) setOutcome({ status: "error", message: error.message }); });
    return () => { cancelled = true; };
  }, [payment?.reference]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!kind || gone) return null;
  const dismiss = () => {
    const url = new URL(window.location.href);
    LEAVE.forEach((key) => url.searchParams.delete(key));
    window.history.replaceState({}, "", `${url.pathname}${url.search}`);
    setGone(true);
  };
  let tone = "info";
  let title = "Checking your payment with Bachs…";
  let text = null;
  if (kind === "cancelled") { title = "The checkout was left without paying."; text = "No money moved. Start the test again whenever you like."; }
  else if (kind === "paid" && !checkout) { title = "You are back from Bachs."; text = "Bachs did not say which checkout this was. Open the Payments tab to see where it stands."; }
  else if (found.error) { tone = "warn"; title = "Could not look up the payment."; text = found.error.message; }
  else if (!found.loading && !recent.loading && !payment) { tone = "warn"; title = "No payment matches this checkout."; text = `Bachs sent checkout_id=${checkout}. No payment in this environment has that id; it may belong to another environment. Open the Payments tab to find it.`; }
  else if (outcome) {
    const p = outcome.payment || payment || {};
    const what = p.amount ? `${p.amount} ${p.currency}` : "the payment";
    if (outcome.status === "paid") { tone = "ok"; title = `Payment confirmed: ${what}`; text = "Bachs confirmed it, and the amount, currency and reference match what Pawabase recorded. It is marked paid."; }
    else if (outcome.status === "pending") { title = "Bachs has not confirmed the payment yet."; text = "It is still pending. Open the payment and choose Check with Bachs in a moment."; }
    else if (outcome.status === "flagged") { tone = "warn"; title = "Bachs completed this checkout, but it does not match."; text = "The amount, currency or reference differs from what was recorded. It is flagged for review and was not marked paid."; }
    else if (outcome.status === "error") { tone = "warn"; title = "Pawabase could not check with Bachs."; text = outcome.message; }
    else { tone = "warn"; title = `The payment is ${outcome.status}.`; text = null; }
  }
  return (
    <Alert tone={tone} className="flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-0">
        <div className="font-medium">{title}</div>
        {text && <p className="mt-1 text-ui-sm text-muted">{text}</p>}
      </div>
      <Button onClick={dismiss}>Dismiss</Button>
    </Alert>
  );
}

/** A newer release exists: say what it changes and wait to be asked. Nothing about the project's tables changes until the owner updates. */
export function UpdateNotice({ env, release, reload }) {
  const [run, busy] = useAction();
  if (!release?.available) return null;
  const update = async () => {
    const result = await run(() => post(envPath(env, "/integrations/bachs/update"), {}), "Bachs is up to date");
    if (result) reload();
  };
  return (
    <Alert tone="info" className="flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-0">
        <div className="font-medium">An update is available for Bachs</div>
        {release.notes.map((note) => <p key={note.version} className="mt-1 text-ui-sm text-muted">{note.text}</p>)}
        <p className="mt-1 text-ui-sm text-muted">Until you update, your payments keep working as they are and your tables are not touched.</p>
      </div>
      <Button variant="primary" disabled={busy} onClick={update}>Update Bachs</Button>
    </Alert>
  );
}

/** Bachs once it is installed: a workspace of tabs. The payments are read once here and shared by the tabs that show them. */
export default function Workspace({ env, status, reload }) {
  const billing = Boolean(status.billing?.enabled);
  const TABS = tabsFor(billing);
  const [tab, setTab] = useSection([...BASE_TABS, ...BILLING_TABS].map(([key]) => key), "overview");
  const [filter, setFilter] = useState("all");
  const [open, setOpen] = useState(null);
  const payments = useApi(envPath(env, "/resources/bachs_payments/records"), { params: { per_page: 200, sort: "-created_at" }, interval: 60000 });
  const go = (to, next = "all") => { setFilter(next); setTab(to); };
  const live = status.mode === "live";
  return (
    <>
      <SectionTabs groups={[{ title: "Bachs", items: TABS }]} value={tab} onChange={setTab} />
      <PageHead
        title="Bachs"
        description={HEAD[tab]}
        tab={TABS.find(([key]) => key === tab)?.[1]}
        actions={(
          <>
            <Badge tone={live ? "warn" : "ok"} dot>{live ? "Live" : "Sandbox"}</Badge>
            <a className={buttonClass("secondary")} href="https://docs.bachs.io" target="_blank" rel="noreferrer">Docs</a>
            <Security status={status} go={go} />
            <TestPayment env={env} onStarted={() => payments.reload()} />
          </>
        )}
      />
      <div className="mx-auto flex w-full max-w-[1100px] flex-col gap-4 pb-6">
        <ReturnNotice env={env} onSettled={() => payments.reload()} />
        <UpdateNotice env={env} release={status.release} reload={reload} />
        {tab === "overview" && <Overview env={env} status={status} payments={payments} go={go} open={setOpen} reload={reload} />}
        {tab === "payments" && <Payments env={env} payments={payments} status={filter} setStatus={setFilter} billing={billing} />}
        {tab === "subscriptions" && billing && <Subscriptions env={env} />}
        {tab === "payouts" && billing && <Payouts env={env} status={status} go={go} />}
        {tab === "events" && <Events env={env} />}
        {tab === "webhook" && <Webhook env={env} status={status} reload={reload} />}
        {tab === "settings" && <Settings env={env} status={status} reload={reload} />}
        {tab === "connection" && <Connection env={env} status={status} reload={reload} payments={payments} />}
        {tab === "build" && <Build env={env} />}
      </div>
      {open && tab !== "payments" && <PaymentDetail env={env} payment={open} billing={billing} onClose={() => setOpen(null)} onChanged={() => { payments.reload(); setOpen(null); }} />}
    </>
  );
}
