import { tw } from "@/features/traffic/api";

/**
 * One request from Trafficwatch, in the shape the request window (observability/RequestTrace) draws: what the edge saw, each service's timed
 * steps on one axis, and every line logged while it ran.
 */
export async function loadTrace(env, id) {
  const found = await tw(env, "/v1/trace", { params: { id } });
  const edge = found.requests[0];
  const main = found.services.find((s) => s.service === edge?.service) || found.services[0];
  const notes = main?.data?.notes || {};
  const began = Math.min(...found.services.map((s) => Date.parse(s.ts)), edge ? Date.parse(edge.ts) : Infinity);
  let last = 0;
  const spans = found.services.flatMap((s) => {
    // each service numbers its own steps from 1, and times them from when the request reached it
    const base = last, shift = Date.parse(s.ts) - began, root = base + 1;
    const own = s.data?.notes?.spans || [];
    last = base + 1 + Math.max(0, ...own.map((x) => x.id));
    return [
      { id: root, parent: null, kind: "http", name: `${s.service} ${s.data?.method || ""} ${s.data?.path || ""}`, start_ms: shift, duration_ms: s.duration_ms || 0, status: s.status >= 500 ? "error" : "ok", service: s.service, attrs: {} },
      ...own.map((x) => ({ ...x, id: root + x.id, parent: x.parent ? root + x.parent : root, start_ms: x.start_ms + shift, service: s.service })),
    ];
  });
  const steps = found.services.flatMap((s) => s.data?.notes?.spans || []);
  const queries = steps.filter((s) => s.kind === "db");
  const total = edge?.duration_ms ?? main?.duration_ms ?? 0;
  // what each service kept with the request (every level), then lines sent on their own that are not among those (warnings written after it ended)
  const kept = found.services.flatMap((s) => (s.data?.notes?.logs || []).map((l) => ({ ...l, source: l.source || s.service })));
  const said = new Set(kept.map((l) => l.message));
  const logs = [...kept, ...found.logs.filter((l) => !said.has(l.message)).map((l) => ({ level: l.level, message: l.message, source: l.source, at_ms: Math.max(0, Date.parse(l.ts) - began) }))];
  const error = found.services.map((s) => s.data?.error).find(Boolean) || null;
  return {
    request_id: id,
    error,
    traceback: found.services.map((s) => s.data?.notes?.traceback).find(Boolean) || null,
    requests: [{ ...(main?.data || {}), ...(edge ? { method: edge.method, path: edge.path, status: edge.status, ip: edge.ip, country: edge.country, role: edge.role || main?.data?.role, user_agent: edge.ua, bytes_in: edge.bytes_in, bytes_out: edge.bytes_out, service: edge.service, route: main?.data?.route || edge.route, started_at: edge.ts, duration_ms: edge.duration_ms } : {}), notes }],
    spans,
    logs,
    summary: {
      duration_ms: total, failed: (edge?.status || main?.status || 0) >= 500, spans: steps.length, failed_spans: steps.filter((s) => s.status === "error").length,
      db_queries: queries.length, db_ms: queries.reduce((sum, s) => sum + s.duration_ms, 0), logs: logs.length, flows: 0, events: 0, jobs: 0,
      slowest_span: steps.reduce((a, b) => (!a || b.duration_ms > a.duration_ms ? b : a), null),
    },
  };
}

const REFUSED = { 401: "Refused before it reached your project: the API key was missing or not valid.", 403: "Refused before it reached your project: this key is not allowed here.", 429: "Refused before it reached your project: too many requests." };

/** A request that never reached a service, from its row in the list. */
export function traceFromRow(row) {
  return {
    error: REFUSED[row.status] || null,
    requests: [{ ...row, user_agent: row.ua, started_at: row.ts, notes: {} }],
    spans: [],
    logs: [],
    summary: { duration_ms: row.duration_ms, failed: row.status >= 500 },
  };
}
