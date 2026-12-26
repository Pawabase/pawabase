import Chart from "@/shared/components/Chart";
import { Loading, Table, Tile } from "@/shared/components/ui";
import { Block } from "@/features/traffic/Block";
import { bytes, ms, number, percent, useTW } from "@/features/traffic/api";

const points = (series) => series.map((p) => ({ ...p, good: p.requests - p.client_errors - p.server_errors, p50: p.requests ? p.p50_ms : null, p95: p.requests ? p.p95_ms : null }));
const COUNTS = [{ key: "good", label: "Succeeded", color: "var(--color-brand)", type: "bar" }, { key: "client_errors", label: "Refused", color: "var(--color-warn)", type: "bar" }, { key: "server_errors", label: "Failed", color: "var(--color-danger)", type: "bar" }];
const TIMES = [{ key: "p50", label: "Typical", color: "var(--color-faint)", type: "line" }, { key: "p95", label: "Slowest 5%", color: "var(--color-brand)", type: "line" }];

/** Four numbers, then requests and speed over time. Something unusual shows above the charts, only while it lasts. */
export default function Overview({ env, minutes }) {
  const state = useTW(env, "/v1/overview", { minutes });
  return (
    <Loading state={state}>
      {(d) => {
        const wrong = d.detections.filter((n) => !n.closed_at);
        const series = points(d.series);
        if (!d.totals.requests) return (
          <>
            <div className="mt-8 grid grid-cols-2 overflow-hidden rounded-card border border-line bg-surface md:grid-cols-4">
              <Tile value={number(d.totals.requests)} label="Requests" />
              <Tile value={percent(d.totals.error_rate)} label="Failed" />
              <Tile value={ms(d.totals.p50_ms)} label="Typical response" />
              <Tile value={bytes(d.totals.bytes_out)} label="Data sent" />
            </div>
            <p className="m-0 py-10 text-center text-ui text-muted">No requests in this period. They appear here as they arrive.</p>
          </>
        );
        return (
          <>
            <div className="mt-8 grid grid-cols-2 overflow-hidden rounded-card border border-line bg-surface md:grid-cols-4">
              <Tile value={number(d.totals.requests)} label="Requests" />
              <Tile value={percent(d.totals.error_rate)} label="Failed" />
              <Tile value={ms(d.totals.p50_ms)} label="Typical response" />
              <Tile value={bytes(d.totals.bytes_out)} label="Data sent" />
            </div>
            {wrong.length > 0 && (
              <Block flush title="Unusual right now">
                <Table rows={wrong} columns={[{ label: "What", render: (n) => n.title }, { label: "Since", align: "right", render: (n) => <span className="whitespace-nowrap text-muted">{new Date(n.opened_at).toLocaleString()}</span> }]} />
              </Block>
            )}
            <Block framed title="Requests"><Chart data={series} series={COUNTS} stepSeconds={d.step_seconds} height={160} /></Block>
            <Block framed title="Response time"><Chart data={series} series={TIMES} stepSeconds={d.step_seconds} format={ms} height={160} /></Block>
          </>
        );
      }}
    </Loading>
  );
}
