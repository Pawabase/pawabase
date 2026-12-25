import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { logsFetch } from "@/app/core/host";

/** One call to the log service (``path`` is ``/v1/…``). */
export async function tw(env, path, { params, method = "GET", body } = {}) {
  const query = new URLSearchParams(Object.entries(params || {}).filter(([, v]) => v !== "" && v != null)).toString();
  const response = await logsFetch(`${path}${query ? `?${query}` : ""}`, { method, ...(body ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : data.message || `Request failed (${response.status})`);
  return data;
}

/** Whether the page refreshes itself. */
export const Refresh = createContext({ live: true });

/** A read that refreshes itself. Same shape as Studio's other loaders: ``{ data, error, loading, reload }``. */
export function useTW(env, path, params, { interval = 10000 } = {}) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const key = JSON.stringify([env, path, params]);
  const latest = useRef(0);
  const { live } = useContext(Refresh);
  const load = useCallback(async () => {
    if (!path) { setState({ data: null, error: null, loading: false }); return; }
    const mine = ++latest.current;
    try {
      const data = await tw(env, path, { params });
      if (mine === latest.current) setState({ data, error: null, loading: false });
    } catch (error) {
      if (mine === latest.current) setState((now) => ({ ...now, error, loading: false }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  useEffect(() => {
    setState((now) => ({ ...now, loading: true }));
    load();
    if (!path || !interval || !live) return undefined;
    const timer = setInterval(load, interval);
    return () => clearInterval(timer);
  }, [load, interval, live]);
  return { ...state, reload: load };
}

export const number = (n) => Number(n || 0).toLocaleString();
export const ms = (v) => (v >= 1000 ? `${(v / 1000).toFixed(2)} s` : v >= 10 ? `${Math.round(v)} ms` : `${Number(v || 0).toFixed(1)} ms`);
export const bytes = (n) => {
  const v = Number(n) || 0;
  if (v >= 1073741824) return `${(v / 1073741824).toFixed(2)} GB`;
  if (v >= 1048576) return `${(v / 1048576).toFixed(1)} MB`;
  if (v >= 1024) return `${(v / 1024).toFixed(1)} KB`;
  return v >= 10 || Number.isInteger(v) ? `${Math.round(v)} B` : `${v.toFixed(1)} B`;
};
export const percent = (r) => `${(r * 100).toFixed(r < 0.01 && r > 0 ? 2 : 1)}%`;
export const clock = (t) => new Date(t).toLocaleTimeString([], { hour12: false });
export const statusTone = (s) => (s >= 500 ? "danger" : s >= 400 ? "warn" : s >= 300 ? "info" : "ok");
export const levelTone = (l) => ({ error: "danger", critical: "danger", fatal: "danger", warning: "warn", warn: "warn" }[l] || "neutral");
/** A value as a search term: quoted when it has a space in it. */
export const term = (field, value) => `${field}:${/\s/.test(value) ? `"${value}"` : value}`;

/** The services by what they do for the person building, not by their names inside. */
export const SERVICES = [["tablo", "Data API"], ["idhub", "Sign-in"], ["storage_api", "Storage"], ["flowrun", "FLOWRUN"], ["realtime", "Realtime"], ["mail", "Mail"], ["ai", "AI"], ["control", "Control"], ["postgres", "Postgres"], ["pgbouncer", "PgBouncer"]];
/** On a small server the services share one process, which reports what they cost together under this name. */
export const TOGETHER = "pawabase";
export const serviceName = (key) => key === TOGETHER ? "All services" : SERVICES.find(([v]) => v === key)?.[1] || key;
