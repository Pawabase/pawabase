import { useState } from "react";
import Chart from "@/shared/components/Chart";
import { Badge, Button, Loading, Segmented, Table } from "@/shared/components/ui";
import { useTW } from "@/features/traffic/api";
import { Pane, Stack } from "@/features/analytics/Pane";
import { bytes, ms, number, nw, percent, ShareBar, Strip } from "@/features/analytics/shared";

const ORDERS = [["requests", "Most requests"], ["time", "Most time spent"], ["slowest", "Slowest"], ["errors", "Most failures"]];
const TIMES = [{ key: "p50_ms", label: "Typical", color: "var(--color-faint)", type: "line" }, { key: "p95_ms", label: "Slowest 5%", color: "var(--color-brand)", type: "line" }, { key: "p99_ms", label: "Slowest 1%", color: "var(--color-warn)", type: "line" }];
const COUNTS = [{ key: "good", label: "Succeeded", color: "var(--color-brand)", type: "bar" }, { key: "client_errors", label: "Refused", color: "var(--color-warn)", type: "bar" }, { key: "server_errors", label: "Failed", color: "var(--color-danger)", type: "bar" }];

/** Every route, ranked: what is busiest, what is slowest, what costs the most time and what fails. Pick one to see it over time. */
export default function Endpoints({ env, minutes, onFind }) {
  const [order, setOrder] = useState("requests");
  const [pick, setPick] = useState(null);
  const list = useTW(env, "/v1/breakdown", { minutes, by: "route", order, limit: 50 });
  const one = useTW(env, pick ? "/v1/breakdown/one" : null, { minutes, by: "route", name: pick });
  return (
    <Stack>
      {pick && (
        <Pane className="md:col-span-6" title={pick} description="This route over the period." actions={<><Button size="sm" onClick={() => onFind(`route:${pick}`)}>Open in Logs</Button><Button size="sm" variant="ghost" onClick={() => setPick(null)}>Close</Button></>}>
          <Loading state={one}>
            {(d) => {
              const series = d.series.map((p) => ({ ...p, good: p.requests - p.client_errors - p.server_errors }));
              return (
                <div className="flex flex-col gap-4">
                  <Strip items={[
                    { label: "Requests", value: number(d.totals.requests) },
                    { label: "Failed", value: percent(d.totals.error_rate) },
                    { label: "Typical", value: ms(d.totals.p50_ms) },
                    { label: "Slowest 5%", value: ms(d.totals.p95_ms) },
                    { label: "Sent", value: bytes(d.totals.bytes_out) },
                  ]} />
                  <div className="grid gap-4 md:grid-cols-2">
                    <Chart data={series} series={COUNTS} height={170} bare />
                    <Chart data={series} series={TIMES} format={ms} height={170} bare />
                  </div>
                </div>
              );
            }}
          </Loading>
        </Pane>
      )}
      <Pane className="md:col-span-6" title="Routes" description="Click a route to see it over time." actions={<Segmented options={ORDERS} value={order} onChange={setOrder} />} flush>
        <Loading state={list}>
          {(d) => {
            const spent = d.data.reduce((sum, r) => sum + r.avg_ms * r.n, 0) || 1;
            return (
              <Table rows={d.data} exportAs="routes" empty="No requests in this period." onRowClick={(r) => setPick(r.name)} columns={[
                { label: "Route", render: (r) => <span className="block max-w-[360px] truncate font-mono text-ui-sm" title={r.name}>{r.name}</span>, csv: (r) => r.name },
                { label: "Requests", align: "right", render: (r) => <ShareBar share={r.share}>{number(r.n)}</ShareBar>, csv: (r) => r.n },
                { label: "Failed", align: "right", render: (r) => (r.error_rate > 0.02 ? <Badge tone="danger">{percent(r.error_rate)}</Badge> : percent(r.error_rate)), csv: (r) => r.error_rate },
                { label: "Typical", align: "right", render: (r) => nw(ms(r.p50_ms)), csv: (r) => r.p50_ms },
                { label: "Slowest 5%", align: "right", render: (r) => nw(ms(r.p95_ms)), csv: (r) => r.p95_ms },
                { label: "Time spent", align: "right", render: (r) => <ShareBar share={(r.avg_ms * r.n) / spent} tone="warn">{`${Math.round(((r.avg_ms * r.n) / spent) * 100)}%`}</ShareBar>, csv: (r) => Math.round(r.avg_ms * r.n) },
                { label: "Sent", align: "right", render: (r) => nw(bytes(r.bytes_out)), csv: (r) => r.bytes_out },
              ]} />
            );
          }}
        </Loading>
      </Pane>
    </Stack>
  );
}
