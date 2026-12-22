import { Icon } from "../../../../components/icons";
import { cn } from "../../../../../ui/cn";
import { Badge } from "../../../../components/ui";
import { connectionNow } from "../../../../lib/host";

/** One numbered step: a ring with the number (a tick once done), a line down to the next, and the step's own content beside it. */
export function Step({ n, title, hint, done, last, children }) {
  return (
    <li className="grid grid-cols-[28px_minmax(0,1fr)] gap-x-4">
      <div className="flex flex-col items-center">
        <span className={cn("grid size-7 shrink-0 place-items-center rounded-full border text-ui-sm font-semibold transition-colors", done ? "border-ok/40 bg-ok-soft text-ok" : "border-line-strong bg-sunken text-muted")}>
          {done ? <Icon name="check" size={14} /> : n}
        </span>
        {!last && <span aria-hidden="true" className="mt-1.5 w-px flex-1 bg-line" />}
      </div>
      <div className={cn("flex min-w-0 flex-col gap-3", last ? "pb-0" : "pb-7")}>
        <div className="pt-[3px]">
          <h3 className="m-0 text-base leading-snug font-semibold tracking-[-0.01em]">{title}</h3>
          {hint && <p className="m-0 mt-0.5 text-ui-sm text-muted">{hint}</p>}
        </div>
        {children}
      </div>
    </li>
  );
}

export const STATUS_TONE = { paid: "ok", pending: "neutral", flagged: "danger", failed: "danger", expired: "warn", cancelled: "warn" };
export const STATUSES = ["paid", "pending", "flagged", "expired", "cancelled", "failed"];
export const STATUS_HELP = {
  paid: "Bachs confirmed it, and the amount, currency and reference matched.",
  pending: "Started, waiting for the buyer. A failed card attempt leaves it pending, because the checkout stays open for another try.",
  flagged: "Bachs completed the checkout, but the amount, currency or reference does not match. Look at it before doing anything.",
  expired: "The checkout expired unpaid.",
  cancelled: "Cancelled before it was completed.",
  failed: "Bachs refused to create the checkout.",
};

export function PaymentBadge({ status }) {
  return <Badge tone={STATUS_TONE[status] || "neutral"} dot>{status}</Badge>;
}

/** An amount as a person reads it: 5,000.00 NGN. */
export function money(amount, currency) {
  const n = Number(amount);
  if (!Number.isFinite(n)) return `${amount} ${currency}`;
  const places = String(amount).includes(".") ? String(amount).split(".")[1].length : 0;
  return `${n.toLocaleString(undefined, { minimumFractionDigits: places, maximumFractionDigits: Math.max(places, 2) })} ${currency}`;
}

/** Counts by status and the paid volume per currency, for the rows given. */
export function totals(rows) {
  const by = Object.fromEntries(STATUSES.map((s) => [s, 0]));
  const volume = {};
  for (const r of rows) {
    by[r.status] = (by[r.status] || 0) + 1;
    if (r.status === "paid") volume[r.currency] = (volume[r.currency] || 0) + Number(r.amount || 0);
  }
  return { count: rows.length, by, volume };
}

export const volumeText = (volume) => Object.entries(volume).map(([cur, n]) => money(n.toFixed(2), cur)).join(" · ") || "Nothing paid yet";

/** The public https address of this server, for Bachs to deliver to. Only offered when it is one Bachs could reach. */
export function publicAddress() {
  const url = connectionNow()?.apiUrl || "";
  return url.startsWith("https://") ? url.replace(/\/$/, "") : undefined;
}

/** Where Studio's own test payment sends the buyer, and what it sends a buyer who leaves: back here, to be told how it went. */
export function returnAddresses(section = "payments") {
  const base = `${window.location.origin}${window.location.pathname}`;
  return { success_url: `${base}?section=${section}&bachs_return=paid`, cancel_url: `${base}?section=overview&bachs_return=cancelled` };
}

/** The payment a buyer's return belongs to. Bachs puts the token from the end of the checkout address in `checkout_id`, not the `chk_` id Pawabase stores, so both are accepted. */
export function paymentForReturn(payments, checkout) {
  if (!checkout) return undefined;
  return (payments || []).find((p) => p.checkout_id === checkout || p.reference === checkout || (p.checkout_url || "").split("?")[0].split("/").pop() === checkout);
}
