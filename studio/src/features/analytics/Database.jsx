import { useState } from "react";
import Chart from "@/shared/components/Chart";
import { Loading, Segmented, Table } from "@/shared/components/ui";
import { useTW } from "@/features/traffic/api";
import { Pane, Stack } from "@/features/analytics/Pane";
import { ms, number, serviceName, Strip } from "@/features/analytics/shared";

const OVER = [[50, "50 ms"], [100, "100 ms"], [250, "250 ms"], [1000, "1 s"]];
const CALLS = [{ key: "calls", label: "Statements", color: "var(--color-faint)", type: "bar" }, { key: "slow", label: "Slow", color: "var(--color-warn)", type: "bar" }];

/** The statements that took longest, grouped by their text. Select one to read it in full. */
export default function Database({ env, minutes, onFind }) {
  const [over, setOver] = useState(100);
  const [open, setOpen] = useState(null);
  const state = useTW(env, "/v1/slow-queries", { minutes, over, limit: 50 });
  return (
    <Loading state={state}>
      {(d) => (
        <Stack>
          <div className="md:col-span-6"><Strip items={[
            { label: "Statements run", value: number(d.total_queries) },
            { label: "Average time", value: ms(d.avg_ms) },
            { label: `Slower than ${OVER.find(([v]) => v === over)[1]}`, value: number(d.data.length) },
            { label: "Longest", value: ms(Math.max(0, ...d.data.map((q) => q.max_ms))) },
          ]} /></div>
          <Pane className="md:col-span-6" title="Statements over time"><Chart data={d.series} series={CALLS} stepSeconds={d.series.length > 1 ? (new Date(d.series[1].t) - new Date(d.series[0].t)) / 1000 : 60} height={150} bare /></Pane>
          <Pane className="md:col-span-6" title="Slow queries" description="Grouped by statement. Select one to read it in full." actions={<Segmented options={OVER} value={over} onChange={setOver} />} flush>
            <Table rows={d.data} empty="Nothing this slow in this period." onRowClick={(r) => setOpen(open === r ? null : r)} columns={[
              { label: "Statement", render: (r) => <span className="block max-w-[380px] truncate font-mono text-ui-sm">{r.sql}</span> },
              { label: "Service", render: (r) => serviceName(r.service) },
              { label: "Slow runs", align: "right", render: (r) => number(r.calls) },
              { label: "Average", align: "right", render: (r) => ms(r.avg_ms) },
              { label: "Slowest 5%", align: "right", render: (r) => ms(r.p95_ms) },
              { label: "Longest", align: "right", render: (r) => ms(r.max_ms) },
              { label: "Total time", align: "right", render: (r) => ms(r.total_ms) },
            ]} />
          </Pane>
          {open && (
            <Pane className="md:col-span-6" title="Statement" actions={open.slowest_request && <button type="button" onClick={() => onFind(`request:${open.slowest_request}`)} className="cursor-pointer border-0 bg-transparent text-ui-sm text-muted hover:text-fg">Open slowest request</button>}>
              <pre className="m-0 whitespace-pre-wrap break-words font-mono text-ui-sm">{open.sql}</pre>
              <p className="m-0 mt-3 text-ui-sm text-muted">{number(open.calls)} slow runs, about {Math.round(open.rows || 0)} rows each{open.failed ? `, ${open.failed} failed` : ""}.</p>
            </Pane>
          )}
        </Stack>
      )}
    </Loading>
  );
}
