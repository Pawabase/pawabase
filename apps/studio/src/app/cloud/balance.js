import { useQuery } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";
import { orgs, overviewView, route, who } from "@/app/cloud/pawabase";

/**
 * The organization's billing as the bars need it: its balance and state (free, active, overdue, paused, capped), this month so far, and
 * what role this person has in it. Shares its queries with the dashboard's overview and organization list.
 */
export function useOrgBilling(org) {
  const overview = useQuery({ queryKey: [org, "overview"], queryFn: () => route("/cloud/overview").then(overviewView), enabled: !!org, staleTime: 60_000 });
  const mine = useQuery({ queryKey: ["orgs"], queryFn: orgs.mine, enabled: !!org, staleTime: 60_000 });
  const role = (mine.data || []).find((o) => o.slug === org)?.role || who()?.role || null;
  const b = overview.data?.billing;
  return {
    loaded: !!b, state: b?.state || "free", balance: b?.balance ?? null, credits: b?.credits ?? b?.balance ?? null,
    planCreditLeft: b?.plan_credit_left ?? 0, month: b?.month ?? null, forecast: b?.forecast ?? null, spendLimit: b?.spend_limit ?? null,
    planLabel: b?.plan_label || "", text: b?.state_text || "", role,
  };
}

/** What the state is called on a badge. */
export const STATE_LABEL = { free: "Free allowance", active: "Pay as you go", overdue: "Below zero", paused: "Paused", capped: "Limit reached" };

// Hiding the balance: someone sharing their screen, or working in a café, can mask the amount everywhere at once (the dashboard and
// Studio). Kept on this device only; a page that cannot store it still hides for as long as it is open.
const HIDE_KEY = "pawabase:hide-balance";
let hidden = (() => { try { return window.localStorage.getItem(HIDE_KEY) === "1"; } catch { return false; } })();
const listeners = new Set();

function setHidden(value) {
  hidden = value;
  try { window.localStorage.setItem(HIDE_KEY, value ? "1" : "0"); } catch { /* private mode: this page only */ }
  listeners.forEach((listener) => listener());
}

function subscribe(listener) {
  listeners.add(listener);
  const fromOtherTab = (event) => { if (event.key === HIDE_KEY) { hidden = event.newValue === "1"; listener(); } };
  window.addEventListener("storage", fromOtherTab);
  return () => { listeners.delete(listener); window.removeEventListener("storage", fromOtherTab); };
}

/** `[hidden, toggle]`: whether amounts are masked, shared by every place that shows the balance. */
export function useHiddenBalance() {
  const value = useSyncExternalStore(subscribe, () => hidden, () => false);
  return [value, () => setHidden(!value)];
}

/** What a hidden amount looks like. */
export const MASK = "₦ ••••";
