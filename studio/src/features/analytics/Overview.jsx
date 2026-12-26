import { useState } from "react";
import Chart from "@/shared/components/Chart";
import { Loading, Segmented } from "@/shared/components/ui";
import { inPlan } from "@/app/core/plan";
import { useTW } from "@/features/traffic/api";
import { Pane, Stack } from "@/features/analytics/Pane";
import { CapacityBody, useServices, useServiceSeries } from "@/features/analytics/Panes";
import { Table } from "@/shared/components/ui";
import { ago, bytes, Heat, ms, nw, number, percent, ShareBar, serviceName, Strip } from "@/features/analytics/shared";

const VIEWS = [["requests", "Requests"], ["time", "Response time"], ["data", "Data"], ["failed", "Failures"]];
const SERIES = {
  requests: [{ key: "good", label: "Succeeded", color: "var(--color-brand)", type: "bar" }, { key: "client_errors", label: "Refused", color: "var(--color-warn)", type: "bar" }, { key: "server_errors", label: "Failed", color: "var(--color-danger)", type: "bar" }],
  time: [{ key: "p50_ms", label: "Typical", color: "var(--color-faint)", type: "line" }, { key: "p95_ms", label: "Slowest 5%", color: "var(--color-brand)", type: "line" }, { key: "p99_ms", label: "Slowest 1%", color: "var(--color-warn)", type: "line" }],
  data: [{ key: "bytes_out", label: "Egress", color: "var(--color-brand)", type: "area" }, { key: "bytes_in", label: "Ingress", color: "var(--color-faint)", type: "line" }],
  failed: [{ key: "rate", label: "Failed", color: "var(--color-danger)", type: "area" }],
};
const FORMAT = { requests: undefined, time: ms, data: bytes, failed: (v) => `${v.toFixed(1)}%` };

/** What is worth knowing right now, worked out from the numbers. */
function findings({ t, services, holders, slow, rows }) {
  const out = [];
  const c = t.change;
  if (c.requests != null && Math.abs(c.requests) > 0.25) out.push({ tone: "info", text: `Traffic is ${c.requests > 0 ? "up" : "down"} ${Math.abs(c.requests) >= 10 ? `${Math.round(Math.abs(c.requests))}×` : `${Math.round(Math.abs(c.requests) * 100)}%`} on the period before.` });
  if (t.totals.error_rate > 0.01) out.push({ tone: "bad", text: `${percent(t.totals.error_rate)} of requests failed.` });
  for (const r of rows || []) if (r.total && r.total.requests > 20 && r.total.error_rate > 0.05) out.push({ tone: "bad", text: `${serviceName(r.key)} failed ${percent(r.total.error_rate)} of its requests.` });
  if (c.p95_ms != null && c.p95_ms > 0.5 && t.totals.p95_ms > 100) out.push({ tone: "bad", text: `The slowest 5% of requests got ${Math.round(c.p95_ms * 100)}% slower, now ${ms(t.totals.p95_ms)}.` });
  for (const s of services) if (!s.reporting) out.push({ tone: "bad", text: `${serviceName(s.service)} has stopped reporting.` });
  for (const s of holders) {
    const limit = s.latest.memory_limit_mb, used = s.latest.memory_container_mb || s.latest.memory_mb;
    if (limit && used / limit > 0.8) out.push({ tone: "bad", text: `${serviceName(s.service)} is using ${Math.round((used / limit) * 100)}% of its memory.` });
    if (s.latest.loop_lag_ms > 100) out.push({ tone: "bad", text: `${serviceName(s.service)} is slow to react (${ms(s.latest.loop_lag_ms)} delay).` });
  }
  const worst = slow?.data?.[0];
  if (worst && worst.max_ms >= 500) out.push({ tone: "warn", text: `A database statement took ${ms(worst.max_ms)}: ${worst.sql.slice(0, 70)}${worst.sql.length > 70 ? "…" : ""}` });
  return out;
}

/** The whole project in one look: a verdict, the figures that moved, what to look at, how busy each part was, and what it costs. */
export default function Overview({ env, minutes, go }) {
  const routes = useTW(env, "/v1/breakdown", { minutes, by: "route", order: "time", limit: 6 });
  const errors = useTW(env, "/v1/errors", { status: "open", limit: 5 });
  const traffic = useTW(env, "/v1/overview", { minutes, each: 1 });
  const compute = useServices(env, minutes);
  const slow = useTW(env, inPlan("queries") ? "/v1/slow-queries" : null, { minutes, over: 100, limit: 20 });
  const rows = useServiceSeries(env, minutes);
  const [view, setView] = useState("requests");
  return (
    <Loading state={traffic}>
      {(t) => {
        const series = t.series.map((p) => ({ ...p, good: p.requests - p.client_errors - p.server_errors, rate: p.requests ? (p.server_errors / p.requests) * 100 : 0 }));
        const notes = findings({ t, services: compute.services, holders: compute.holders, slow: slow.data, rows });
        const bad = notes.some((n) => n.tone === "bad");
        return (
          <Stack>
            <Pane className="md:col-span-6" bodyClass="flex items-center gap-3 py-4">
              <span className={`size-2.5 shrink-0 rounded-full ${bad ? "bg-danger" : "bg-ok"}`} />
              <span className="text-title font-medium tracking-[-0.01em]">{!t.totals.requests ? "Waiting for traffic." : bad ? "Something needs a look." : "Everything is running normally."}</span>
            </Pane>
            <div className="md:col-span-6"><Strip items={[
              { label: "Requests", value: number(t.totals.requests), delta: t.change.requests, worse: "down" },
              { label: "Failed", value: percent(t.totals.error_rate), delta: t.change.error_rate },
              { label: "Typical response", value: ms(t.totals.p50_ms), delta: t.change.p50_ms },
              { label: "Slowest 5%", value: ms(t.totals.p95_ms), delta: t.change.p95_ms },
              { label: "Ingress", value: bytes(t.totals.bytes_in), delta: t.change.bytes_in, worse: "none" },
              { label: "Egress", value: bytes(t.totals.bytes_out), delta: t.change.bytes_out, worse: "none" },
            ]} /></div>
            <Pane className="md:col-span-6" title="Traffic" actions={<Segmented options={VIEWS} value={view} onChange={setView} />}>
              <Chart data={series} series={SERIES[view]} stepSeconds={t.step_seconds} format={FORMAT[view]} height={210} bare />
            </Pane>
            <Pane className="md:col-span-3" title="Worth knowing" description="Worked out from the numbers.">
              {notes.length === 0 ? <p className="m-0 text-ui text-muted">Nothing unusual in this period.</p> : (
                <ul className="m-0 flex list-none flex-col gap-3 p-0">
                  {notes.slice(0, 6).map((n, i) => <li key={i} className="flex gap-2.5 text-ui"><span className={`mt-[7px] size-1.5 shrink-0 rounded-full ${n.tone === "bad" ? "bg-danger" : n.tone === "warn" ? "bg-warn" : "bg-faint"}`} /><span>{n.text}</span></li>)}
                </ul>
              )}
            </Pane>
            <Pane className="md:col-span-3" title="Capacity" description="What each service holds against what it is allowed."><CapacityBody services={compute.holders} /></Pane>
            <Pane className="md:col-span-3" title="Where the time goes" description="Routes that use the most response time." actions={<button type="button" onClick={() => go("endpoints")} className="cursor-pointer border-0 bg-transparent text-ui-sm text-muted hover:text-fg">All routes</button>} flush>
              <Table rows={routes.data?.data || []} empty="No requests yet." columns={[
                { label: "Route", render: (r) => <span className="block max-w-[210px] truncate font-mono text-ui-sm" title={r.name}>{r.name.replace(/^\w+ /, "")}</span> },
                { label: "Typical", align: "right", render: (r) => nw(ms(r.p50_ms)) },
                { label: "Share of time", align: "right", render: (r) => { const all = (routes.data?.data || []).reduce((n, x) => n + x.avg_ms * x.n, 0) || 1; return <ShareBar share={(r.avg_ms * r.n) / all} tone="warn">{`${Math.round(((r.avg_ms * r.n) / all) * 100)}%`}</ShareBar>; } },
              ]} />
            </Pane>
            <Pane className="md:col-span-3" title="Open errors" description="Failures that have not been resolved." actions={<button type="button" onClick={() => go("errors")} className="cursor-pointer border-0 bg-transparent text-ui-sm text-muted hover:text-fg">All errors</button>} flush>
              <Table rows={errors.data?.data || []} empty="No open errors." columns={[
                { label: "What went wrong", render: (r) => <span className="block max-w-[230px] truncate" title={r.title}>{r.title}</span> },
                { label: "Times", align: "right", render: (r) => number(r.n) },
                { label: "Last", align: "right", render: (r) => nw(ago(r.last_seen)) },
              ]} />
            </Pane>
            <Pane className="md:col-span-6" title="Activity by service" description="Each square is a slice of the period. Darker is busier; red is mostly failures.">
              {rows ? <Heat rows={rows} /> : <p className="m-0 text-ui text-muted">Loading…</p>}
            </Pane>
            {inPlan("queries") && <Pane className="md:col-span-6" title="Database" actions={<button type="button" onClick={() => go("queries")} className="cursor-pointer border-0 bg-transparent text-ui-sm text-muted hover:text-fg">Query performance</button>}>
              <div className="grid grid-cols-2 gap-6 md:grid-cols-4">
                {[["Statements run", slow.data ? number(slow.data.total_queries) : "–"], ["Average time", slow.data ? ms(slow.data.avg_ms) : "–"], ["Slower than 100 ms", slow.data ? number(slow.data.data.length) : "–"], ["Longest", slow.data ? ms(Math.max(0, ...slow.data.data.map((q) => q.max_ms))) : "–"]].map(([l, v]) => (
                  <div key={l} className="flex flex-col gap-1"><span className="text-ui-sm text-muted">{l}</span><span className="text-display-sm font-semibold tracking-[-0.03em]">{v}</span></div>
                ))}
              </div>
            </Pane>}
          </Stack>
        );
      }}
    </Loading>
  );
}
