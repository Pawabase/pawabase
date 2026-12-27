import { useEffect, useState } from "react";
import { savedMinutes } from "@/features/observability/windows";

/** The period being looked at. Remembered, so Traffic and Logs show the same one. */
export function useMinutes() {
  const [minutes, setMinutes] = useState(savedMinutes);
  useEffect(() => { try { localStorage.setItem("pawabase.observability.minutes", String(minutes)); } catch { /* optional */ } }, [minutes]);
  return [minutes, setMinutes];
}
