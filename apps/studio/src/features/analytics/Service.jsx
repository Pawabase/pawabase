import { useState } from "react";
import Chart from "@/shared/components/Chart";
import { Loading, Table } from "@/shared/components/ui";
import { TOGETHER, useTW } from "@/features/traffic/api";
import { Pane, Stack } from "@/features/analytics/Pane";
import { bytes, cpu, Measure, mb, ms, number, percent, Strip } from "@/features/analytics/shared";

const COUNTS = [{ key: "good", label: "Succeeded", color: "var(--color-brand)", type: "bar" }, { key: "client_errors", label: "Refused", color: "var(--color-warn)", type: "bar" }, { key: "server_errors", label: "Failed", color: "var(--color-danger)", type: "bar" }];
const TIMES = [{ key: "p50_ms", label: "Typical", color: "var(--color-faint)", type: "line" }, { key: "p95_ms", label: "Slowest 5%", color: "var(--color-brand)", type: "line" }, { key: "p99_ms", label: "Slowest 1%", color: "var(--color-warn)", type: "line" }];
const DATA = [{ key: "bytes_out", label: "Egress", color: "var(--color-brand)", type: "area" }, { key: "bytes_in", label: "Ingress", color: "var(--color-faint)", type: "line" }];
const area = (key, label, color = "var(--color-brand)") => [{ key, label, color, type: "area" }];
const RESOURCES = [["cpu_percent", "CPU", cpu], ["memory_mb", "Memory", mb], ["loop_lag_ms", "Event loop delay", ms], ["tasks", "Running tasks", number], ["threads", "Threads", number], ["open_files", "Open files", number]];

/** One service's own dashboard: the verdict, the figures, what it answered, then what it costs to run. */
export default function Service({ env, minutes, part, onFind }) {
  const [key, label] = part;
  const traffic = useTW(env, "/v1/overview", { minutes, service: key });
  const compute = useTW(env, "/v1/compute", { minutes });
  const slow = useTW(env, "/v1/slow-queries", { minutes, over: 50, limit: 8, service: key });
  const [open, setOpen] = useState(null);
  const mine = compute.data?.services.find((s) => s.service === key);
  const shared = compute.data?.services.some((s) => s.service === TOGETHER && s.reporting); // its memory and CPU are counted with the others'
  const line = (name) => (mine?.series[name] || []).map((p) => ({ t: p.t, v: p.avg }));
  return (
    <Loading state={traffic}>
      {(t) => {
        const series = t.series.map((p) => ({ ...p, good: p.requests - p.client_errors - p.server_errors, rate: p.requests ? (p.server_errors / p.requests) * 100 : 0 }));
        const failing = t.totals.requests > 10 && t.totals.error_rate > 0.05;
        const quiet = mine && !mine.reporting;
        return (
          <Stack>
            <Pane className="md:col-span-6" bodyClass="flex items-center justify-between gap-3 py-4">
              <span className="flex items-center gap-3 text-title font-medium tracking-[-0.01em]">
                <span className={`size-2.5 rounded-full ${failing || quiet ? "bg-danger" : "bg-ok"}`} />
                {quiet ? `${label} has stopped reporting.` : failing ? `${label} is failing ${percent(t.totals.error_rate)} of requests.` : t.totals.requests ? `${label} is running normally.` : `${label} has had no requests.`}
              </span>
              <button type="button" onClick={() => onFind(`service:${key}`)} className="cursor-pointer border-0 bg-transparent text-ui text-muted hover:text-fg">Open in Logs</button>
            </Pane>
            <div className="md:col-span-6"><Strip items={[
              { label: "Requests", value: number(t.totals.requests), delta: t.change.requests, worse: "down" },
              { label: "Failed", value: percent(t.totals.error_rate), delta: t.change.error_rate },
              { label: "Slowest 5%", value: ms(t.totals.p95_ms), delta: t.change.p95_ms },
              ...(shared ? [] : [{ label: "CPU", value: mine ? cpu(mine.latest.cpu_percent) : "–" },
              { label: "Memory", value: mine ? mb(mine.latest.memory_mb) : "–", note: mine?.latest.memory_limit_mb ? `of ${mb(mine.latest.memory_limit_mb)}` : undefined }]),
            ]} /></div>
            <Pane className="md:col-span-6" title="Traffic" flush>
              <Measure title="Requests" value={number(t.totals.requests)} note={`${percent(t.totals.error_rate)} failed`}><Chart data={series} series={COUNTS} stepSeconds={t.step_seconds} height={120} bare /></Measure>
              <Measure title="Response time" value={ms(t.totals.p95_ms)} note="Slowest 5%"><Chart data={series} series={TIMES} stepSeconds={t.step_seconds} format={ms} height={120} bare /></Measure>
              <Measure title="Failure rate" value={percent(t.totals.error_rate)} note={`${number(t.totals.server_errors)} failed`}><Chart data={series} series={area("rate", "Failed", "var(--color-danger)")} stepSeconds={t.step_seconds} format={(v) => `${v.toFixed(1)}%`} height={120} bare /></Measure>
              <Measure title="Data" value={bytes(t.totals.bytes_out)} note={`${bytes(t.totals.bytes_in)} received`}><Chart data={series} series={DATA} stepSeconds={t.step_seconds} format={bytes} height={120} bare /></Measure>
            </Pane>
            <Pane className="md:col-span-6" title="Running costs" description={mine || shared ? undefined : "Appears about a minute after this service starts."} flush>
              {!shared && RESOURCES.filter(([name]) => mine?.series[name]).map(([name, title, fmt]) => (
                <Measure key={name} title={title} value={fmt(mine.latest[name])} note={`Highest ${fmt(mine.peak[name])}`}><Chart data={line(name)} series={area("v", title)} stepSeconds={compute.data.step_seconds} format={fmt} height={100} bare /></Measure>
              ))}
              {shared && <p className="m-0 px-5 py-8 text-center text-ui text-muted">The services share one process on this server. The overview shows what they use together.</p>}
              {!mine && !shared && <p className="m-0 px-5 py-8 text-center text-ui text-muted">No process numbers yet.</p>}
            </Pane>
            {slow.data?.data.length > 0 && (
              <Pane className="md:col-span-6" title="Slowest statements" description="Database work done for this service." flush>
                <Table rows={slow.data.data} onRowClick={(r) => setOpen(open === r ? null : r)} columns={[
                  { label: "Statement", render: (r) => <span className={`block max-w-[460px] font-mono text-ui-sm ${open === r ? "whitespace-pre-wrap break-words" : "truncate"}`}>{r.sql}</span> },
                  { label: "Slow runs", align: "right", render: (r) => number(r.calls) },
                  { label: "Average", align: "right", render: (r) => ms(r.avg_ms) },
                  { label: "Longest", align: "right", render: (r) => ms(r.max_ms) },
                ]} />
              </Pane>
            )}
          </Stack>
        );
      }}
    </Loading>
  );
}
