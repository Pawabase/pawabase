import { useState } from "react";
import { Badge, Button, Modal } from "@/shared/components/ui";

/** The protections that depend on the project's own choices, each with whether it is in place. Those Pawabase always applies are not listed. */
export function checks(status) {
  const cfg = status.settings;
  return [
    ["Prices set on your server", Boolean(cfg.before_start_function), cfg.before_start_function ? `Your function ${cfg.before_start_function} decides the amount.` : "The amount comes from the buyer's browser. Choose a before-start function to price from your own data."],
    ["Return addresses limited", cfg.redirect_hosts.length > 0, cfg.redirect_hosts.length ? cfg.redirect_hosts.join(", ") : "Buyers can be sent to any address after paying. List your own hosts."],
    ["Amounts and currencies limited", cfg.currencies.length > 0 || cfg.min_amount !== null || cfg.max_amount !== null, "Set the currencies and the smallest and largest amount you accept."],
    ["Unpaid payments capped", cfg.max_pending_per_user > 0, cfg.max_pending_per_user ? `${cfg.max_pending_per_user} open at once per person.` : "One person can open endless checkouts."],
    ["Guests kept out", !cfg.allow_guest_payments, cfg.allow_guest_payments ? "Anyone can start a payment without signing in. Require the email and price it in a before-start function." : "Only signed-in people can start a payment."],
    ["Webhook verified", status.webhook.enabled, status.webhook.enabled ? "Every delivery is signed, checked and confirmed with Bachs." : "Connect it on the Webhook tab."],
  ];
}

/** A button that says how many protections are still open, and a window that lists them all. */
export default function Security({ status, go }) {
  const [shown, setShown] = useState(false);
  const list = checks(status);
  const open = list.filter(([, ok]) => !ok).length;
  return (
    <>
      <Button onClick={() => setShown(true)}>
        Security
        <Badge tone={open ? "warn" : "ok"}>{open ? `${open} open` : "All on"}</Badge>
      </Button>
      {shown && (
        <Modal
          title="Security"
          onClose={() => setShown(false)}
          footer={<><Button onClick={() => setShown(false)}>Close</Button><Button variant="primary" onClick={() => { setShown(false); go("settings"); }}>Open settings</Button></>}
        >
          <div className="flex flex-col gap-4">
            <p className="m-0 text-ui text-muted">What protects your payments, and what is still up to you. Signatures, amount checks and one-time settlement are always on.</p>
            <ul className="m-0 flex list-none flex-col gap-3 p-0 text-ui-sm">
              {list.map(([label, ok, why]) => (
                <li key={label} className="flex items-start gap-2.5">
                  <Badge tone={ok ? "ok" : "warn"} dot>{ok ? "On" : "Open"}</Badge>
                  <span className="min-w-0"><b className="font-semibold text-fg">{label}</b><span className="block text-muted">{why}</span></span>
                </li>
              ))}
            </ul>
          </div>
        </Modal>
      )}
    </>
  );
}
