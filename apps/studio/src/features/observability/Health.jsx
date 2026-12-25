// The analytics of one feature, shown as an Insights view on that feature's own page (Flows, Events, Webhooks, Mail) instead of under Activity,
// and never above the feature's own list:
// Activity keeps what spans the whole app (requests, errors, jobs, logs, audit); alerts have their own page.
import { withinPlan } from "@/app/core/plan";
import { useEffect, useState } from "react";
import { Segmented } from "@/shared/components/ui";
import Flows from "@/features/observability/Flows";
import { Events, Mail, Webhooks } from "@/features/observability/Messaging";
import { useSystem } from "@/features/observability/system";

/** The time ranges a health view can look back over. */
const WINDOWS = [[15, "15m"], [60, "1h"], [360, "6h"], [1440, "24h"], [10080, "7d"], [43200, "30d"], [129600, "90d"]];
/** The ranges this project's plan reaches. */
export const windows = () => withinPlan(WINDOWS);
const KEY = "pawabase.observability.minutes";

/** The range last chosen, here or on Activity (they share it). */
export const savedMinutes = () => {
  try { const n = Number(localStorage.getItem(KEY)); return windows().some(([v]) => v === n) ? n : 60; } catch { return 60; }
};

/** The chosen range and the system's figures over it, refreshed as Activity's are. */
function useHealth(env) {
  const [minutes, setMinutes] = useState(savedMinutes);
  useEffect(() => { try { localStorage.setItem(KEY, String(minutes)); } catch { /* optional */ } }, [minutes]);
  return { minutes, setMinutes, system: useSystem(env, minutes) };
}

/** An analytics view: the time range on the right, then the charts and breakdowns over it. */
function Insights({ health, children }) {
  return (
    <div className="flex flex-col gap-3">
      <div className="flex justify-end"><Segmented options={windows()} value={health.minutes} onChange={health.setMinutes} /></div>
      {children}
    </div>
  );
}

/** Flows: how runs went over the range, by flow, and what failed. */
export function FlowInsights({ env }) {
  const health = useHealth(env);
  return <Insights health={health}><Flows env={env} system={health.system} /></Insights>;
}

/** Events: how many were emitted over the range, the busiest ones and where they came from. */
export function EventInsights({ env }) {
  const health = useHealth(env);
  return <Insights health={health}><Events env={env} system={health.system} /></Insights>;
}

/** Webhooks: deliveries sent, failed and waiting over the range, by endpoint. */
export function WebhookInsights({ env }) {
  const health = useHealth(env);
  return <Insights health={health}><Webhooks env={env} system={health.system} /></Insights>;
}

/** Mail: what was sent and what failed over the range, by template. */
export function MailInsights({ env }) {
  const health = useHealth(env);
  return <Insights health={health}><Mail env={env} system={health.system} /></Insights>;
}
