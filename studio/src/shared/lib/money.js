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

/** The rate our prices are made with: `USD_NAIRA` in Cloud's api/src/billing/pricing.rs. */
export const NAIRA_FOR_A_DOLLAR = 1400;
const SHOWN = "pawabase.money";

/** What prices are shown in: dollars, or naira for those who chose it. Every payment is in naira either way. */
export function shownIn() {
  try { return window.localStorage.getItem(SHOWN) === "NGN" ? "NGN" : "USD"; } catch { return "USD"; }
}
export function showIn(currency) {
  try { window.localStorage.setItem(SHOWN, currency); } catch { /* private mode: not remembered */ }
  window.location.reload();
}

/** Kobo as dollars: $15.64, whole from $1,000 up, and enough places for a price of less than a cent. */
export function dollars(kobo) {
  if (kobo == null || Number.isNaN(Number(kobo))) return "—";
  const value = Number(kobo) / 100 / NAIRA_FOR_A_DOLLAR;
  if (value === 0) return "$0";
  const size = Math.abs(value);
  const places = size >= 1000 ? 0 : size >= 0.1 ? 2 : Math.min(8, 1 - Math.floor(Math.log10(size)));
  return `${value < 0 ? "-" : ""}$${size.toLocaleString("en", { minimumFractionDigits: places, maximumFractionDigits: places })}`;
}

/** A price or a balance, in the currency the page shows. */
export const money = (kobo) => (shownIn() === "USD" ? dollars(kobo) : naira(kobo));

/** What a card will be charged: always the naira, with the dollars beside it for who sees dollars. */
export const charged = (kobo) => (shownIn() === "USD" ? `${naira(kobo)} (about ${dollars(kobo)})` : naira(kobo));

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
