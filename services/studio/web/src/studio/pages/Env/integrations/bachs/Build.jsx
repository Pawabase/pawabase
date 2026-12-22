import { useState } from "react";
import { envHref } from "../../../../components/Layout";
import { Card, CodeBlock, Segmented, Table } from "../../../../components/ui";

const TS = `// Start a payment from your app, then send the buyer to the link.
const payment = await pawabase.routes.post("bachs/payments", {
  amount: "5000.00",                 // a decimal string
  currency: "NGN",
  email: "ada@example.com",          // optional: prefills the checkout
  success_url: "https://yourapp.com/thanks",
  idempotency_key: \`order-\${order.id}\`, // the same key never starts a second payment
});
window.location.href = payment.checkout_url;

// When they come back, ask for the result. Pawabase checks with Bachs itself,
// so this is right even if the webhook has not arrived yet.
const { payment: result } = await pawabase.routes.get(\`bachs/payments/\${payment.reference}\`);
if (result.status === "paid") unlockOrder();`;

const CURL = `# Start a payment (as a signed-in person)
curl -X POST "$URL/rest/v1/bachs/payments" \
  -H "apikey: $PAWABASE_KEY" -H "x-project-id: $PAWABASE_PROJECT" \
  -H "Authorization: Bearer $ACCESS_TOKEN" -H "content-type: application/json" \
  -H "Idempotency-Key: order-77" \
  -d '{"amount":"5000.00","currency":"NGN","success_url":"https://yourapp.com/thanks"}'

# Read it
curl "$URL/rest/v1/bachs/payments/$REFERENCE" \
  -H "apikey: $PAWABASE_KEY" -H "x-project-id: $PAWABASE_PROJECT" \
  -H "Authorization: Bearer $ACCESS_TOKEN"`;

const RESPONSE = `{
  "payment_id": "01JD8Z3QK6V9X2N4P7R5T1W0YB",
  "reference": "bp_8fK2xQ9mLpT0aZwRdVe1NhYc",
  "status": "pending",
  "checkout_url": "https://checkout.bachs.io/c/chk_2N3o4P5q6R7s8T9u",
  "expires_at": "2026-11-20T13:00:00Z"
}`;

const EVENTS = [
  ["bachs.payment.created", "A payment was started and has a checkout"],
  ["bachs.payment.paid", "A payment was confirmed by Bachs"],
  ["bachs.payment.flagged", "A completed checkout did not match: review it"],
  ["bachs.payment.expired", "A checkout expired unpaid"],
  ["bachs.payment.cancelled", "A checkout was cancelled"],
];

const BUILT_IN = [
  ["Payment endpoints", "POST /rest/v1/bachs/payments and GET /rest/v1/bachs/payments/{reference}", "Served by Pawabase for your app. They do not appear under Routes."],
  ["Webhook", "/hooks/v1/{env}/bachs", "Signature checked, each event handled once, then confirmed with Bachs. It does not appear under Webhooks."],
  ["Settling", "Asks Bachs before marking anything paid", "The only thing that changes a payment's status. It is not a flow, so it cannot be edited or skipped."],
];

const OWN = [
  ["Tables", "tables", "bachs_payments and bachs_events: yours to read, query and build on"],
  ["Settings", null, "Currencies, limits, redirect hosts, expiry, buyer email (the Settings tab)"],
  ["Before-start flow", "flows", "One of your flows, asked about each payment first (the Settings tab)"],
  ["Events", "subscriptions", "Flows of yours that start on the events above"],
];

/** How to call it from an app, what to build on, and what is built in versus yours. */
export default function Build({ env }) {
  const [lang, setLang] = useState("ts");
  return (
    <div className="flex flex-col gap-4">
      <Card icon="code" title="Use it in your app" description="Two calls. The rest happens on the server, where the key stays.">
        <Segmented options={[["ts", "TypeScript"], ["curl", "cURL"]]} value={lang} onChange={setLang} />
        <CodeBlock code={lang === "ts" ? TS : CURL} label="Bachs payment" language={lang === "ts" ? "ts" : "bash"} />
        <p className="m-0 text-ui-sm text-muted">The answer:</p>
        <CodeBlock code={RESPONSE} label="Bachs payment response" language="json" />
        <p className="m-0 text-ui-sm text-muted"><b className="font-semibold text-fg">Always send an idempotency key</b> (the <code>Idempotency-Key</code> header, or <code>idempotency_key</code> in the body): a double click or a retry after a lost response then finds the payment the first request made, instead of starting another. Sent again, you get the same payment back with status <code>200</code>, an <code>Idempotent-Replayed: true</code> header and <code>"replayed": true</code>. A different payment under the same key is refused with <code>409</code>.</p>
      </Card>
      <Card flush title="Events to build on" description="Start a flow with a trigger.event block on any of these to fulfil an order, send a receipt or grant access. Each carries reference, payment_id, user_id, email, amount, currency, status and your metadata.">
        <Table rows={EVENTS} pageSize={10} columns={[{ label: "Event", render: (r) => <code>{r[0]}</code> }, { label: "When", render: (r) => r[1] }]} />
      </Card>
      <Card flush title="Built in" description="Pawabase runs these. They are not flows, routes or hooks, so nothing in your project can change or delete them.">
        <Table rows={BUILT_IN} pageSize={10} columns={[
          { label: "What", render: (r) => <b>{r[0]}</b> },
          { label: "Where", render: (r) => <code className="text-ui-sm">{r[1]}</code> },
          { label: "Notes", render: (r) => <span className="text-ui-sm text-muted">{r[2]}</span> },
        ]} />
      </Card>
      <Card flush title="Yours" description="Where your project shapes it, and the data it keeps.">
        <Table rows={OWN} pageSize={10} onRowClick={(r) => { if (r[1]) window.location.assign(envHref(env, r[1])); }} columns={[
          { label: "What", render: (r) => <b>{r[0]}</b> },
          { label: "Notes", render: (r) => <span className="text-ui-sm text-muted">{r[2]}</span> },
        ]} />
      </Card>
    </div>
  );
}
