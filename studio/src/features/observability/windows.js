// The time ranges Traffic, Logs and Analytics can look back over.
import { withinPlan } from "@/app/core/plan";

const WINDOWS = [[15, "15m"], [60, "1h"], [360, "6h"], [1440, "24h"], [10080, "7d"], [43200, "30d"], [129600, "90d"]];
/** The ranges this project's plan reaches. */
export const windows = () => withinPlan(WINDOWS);
const KEY = "pawabase.observability.minutes";

/** The range last chosen. */
export const savedMinutes = () => {
  try { const n = Number(localStorage.getItem(KEY)); return windows().some(([v]) => v === n) ? n : 60; } catch { return 60; }
};
