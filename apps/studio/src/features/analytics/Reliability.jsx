import { useState } from "react";
import Chart from "@/shared/components/Chart";
import { Badge, Loading, Segmented, Table } from "@/shared/components/ui";
import { useTW } from "@/features/traffic/api";
import { Pane, Stack } from "@/features/analytics/Pane";
import { ms, number, nw, percent, serviceName, Strip } from "@/features/analytics/shared";

const TARGETS = [["99", "99%"], ["99.9", "99.9%"], ["99.99", "99.99%"]];
const KEY = "pawabase.analytics.target";
const loadTarget = () => { try { return localStorage.getItem(KEY) || "99.9"; } catch { return "99.9"; } };
const PERCENTILES = [{ key: "p50_ms", label: "Typical", color: "var(--color-faint)", type: "line" }, { key: "p95_ms", label: "Slowest 5%", color: "var(--color-brand)", type: "line" }, { key: "p99_ms", label: "Slowest 1%", color: "var(--color-warn)", type: "line" }];
const FAILED = [{ key: "rate", label: "Failed", color: "var(--color-danger)", type: "area" }];
const STATUS_TONE = { "2xx": "var(--color-ok)", "3xx": "var(--color-info)", "4xx": "var(--color-warn)", "5xx": "var(--color-danger)" };

/** How reliable the project has been: availability against a target, the error budget left, latency percentiles and the mix of answers. */
export default function Reliability({ env, minutes }) {
  const state = useTW(env, "/v1/overview", { minutes });
  const [target, setTarget] = useState(loadTarget);
  const pick = (value) => { setTarget(value); try { localStorage.setItem(KEY, value); } catch { /* this page only */ } };
  return (
    <Loading state={state}>
      {(t) => {
        const total = t.totals.requests, failed = t.totals.server_errors;
        const availability = total ? 1 - failed / total : 1;
        const goal = Number(target) / 100;
        const allowed = Math.floor(total * (1 - goal));
        const left = allowed - failed;
        const used = allowed ? Math.min(1, failed / allowed) : failed ? 1 : 0;
        const series = t.series.map((p) => ({ ...p, rate: p.requests ? (p.server_errors / p.requests) * 100 : 0 }));
        const mix = Object.entries(t.by_status || {});
        const mixTotal = mix.reduce((n, [, v]) => n + v, 0) || 1;
        return (
          <Stack>
            <Pane className="md:col-span-6" title="Availability" description="Share of requests that did not fail on our side (5xx)." actions={<Segmented options={TARGETS} value={target} onChange={pick} />}>
              <div className="flex flex-col gap-5">
                <Strip items={[
                  { label: "Availability", value: total ? `${(availability * 100).toFixed(availability > 0.999 ? 3 : 2)}%` : "–", note: availability >= goal ? `meets ${target}%` : `below ${target}%` },
                  { label: "Failed requests", value: number(failed), note: `of ${number(total)}` },
                  { label: "Budget left", value: total ? (left >= 0 ? number(left) : `over by ${number(-left)}`) : "–", note: `${number(allowed)} allowed` },
                  { label: "Slowest 1%", value: ms(t.totals.p99_ms) },
                ]} />
                <div>
                  <div className="mb-1.5 flex justify-between text-ui-sm text-muted"><span>Error budget used</span><span>{Math.round(used * 100)}%</span></div>
                  <div className="h-2 overflow-hidden rounded-full bg-sunken"><div className={`h-full rounded-full ${used >= 1 ? "bg-danger" : used > 0.7 ? "bg-warn" : "bg-ok"}`} style={{ width: `${used * 100}%` }} /></div>
                </div>
              </div>
            </Pane>
            <Pane className="md:col-span-3" title="Failures over time"><Chart data={series} series={FAILED} stepSeconds={t.step_seconds} format={(v) => `${v.toFixed(1)}%`} height={170} bare /></Pane>
            <Pane className="md:col-span-3" title="Response time"><Chart data={series} series={PERCENTILES} stepSeconds={t.step_seconds} format={ms} height={170} bare /></Pane>
            <Pane className="md:col-span-3" title="Kinds of answers" description="What requests ended in.">
              <div className="flex flex-col gap-3">
                <div className="flex h-3 overflow-hidden rounded-full bg-sunken">{mix.map(([k, v]) => <span key={k} title={`${k}: ${number(v)}`} style={{ width: `${(v / mixTotal) * 100}%`, background: STATUS_TONE[k] || "var(--color-faint)" }} />)}</div>
                <ul className="m-0 flex list-none flex-col gap-1.5 p-0">{mix.map(([k, v]) => <li key={k} className="flex items-center justify-between text-ui"><span className="flex items-center gap-2"><span className="size-2 rounded-full" style={{ background: STATUS_TONE[k] || "var(--color-faint)" }} />{k}</span><span className="tabular-nums text-muted">{number(v)} · {Math.round((v / mixTotal) * 100)}%</span></li>)}</ul>
              </div>
            </Pane>
            <Pane className="md:col-span-3" title="By service" flush>
              <Table rows={t.by_service.filter((r) => r.service !== "other" && r.service !== "ai")} exportAs="availability" columns={[
                { label: "Service", render: (r) => serviceName(r.service), csv: (r) => r.service },
                { label: "Availability", align: "right", render: (r) => { const a = r.requests ? 1 - r.server_errors / r.requests : 1; return <Badge tone={a >= goal ? "ok" : "danger"}>{(a * 100).toFixed(2)}%</Badge>; }, csv: (r) => (r.requests ? 1 - r.server_errors / r.requests : 1) },
                { label: "Failed", align: "right", render: (r) => nw(percent(r.error_rate)), csv: (r) => r.error_rate },
                { label: "Slowest 5%", align: "right", render: (r) => nw(ms(r.p95_ms)), csv: (r) => r.p95_ms },
              ]} />
            </Pane>
          </Stack>
        );
      }}
    </Loading>
  );
}
