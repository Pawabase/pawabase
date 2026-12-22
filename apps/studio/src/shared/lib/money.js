// Kobo (what Cloud stores) as naira on the page. Pay as you go: amounts can be tiny (a few kobo of usage) or below zero (an overdue balance).

const whole = new Intl.NumberFormat("en-NG", { style: "currency", currency: "NGN", maximumFractionDigits: 0 });
const exact = new Intl.NumberFormat("en-NG", { style: "currency", currency: "NGN", minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** ₦12,500 (whole naira from ₦1,000 up), ₦72.00 below that, ₦0 for nothing. */
export function naira(kobo) {
  if (kobo == null || Number.isNaN(Number(kobo))) return "—";
  const value = Number(kobo) / 100;
  if (value === 0) return "₦0";
  return Math.abs(value) >= 1000 ? whole.format(value) : exact.format(value);
}

/** A price a month from a price an hour (730 hours a month, as Cloud bills). */
export const monthly = (hourKobo, hours = 730) => hourKobo * hours;

/** Naira typed into a field as kobo, or null when it is empty or not a number. */
export function toKobo(text) {
  const value = Number(String(text ?? "").replace(/[₦,\s]/g, ""));
  return Number.isFinite(value) && String(text ?? "").trim() !== "" ? Math.round(value * 100) : null;
}

/** "1,500,000 requests", "2.4 GB-month": a meter's quantity with its unit. */
export function quantity(value, unit) {
  const n = Number(value || 0);
  const shown = n >= 100 || Number.isInteger(n) ? Math.round(n).toLocaleString() : n.toLocaleString(undefined, { maximumFractionDigits: 2 });
  return `${shown} ${unit}`;
}
