import { inPlan } from "@/app/core/plan";
import { useState } from "react";
import Chart from "@/shared/components/Chart";
import { Loading, Segmented, Table } from "@/shared/components/ui";
import { term, useTW } from "@/features/traffic/api";
import { Pane, Stack } from "@/features/analytics/Pane";
import { bytes, number, serviceName, Strip } from "@/features/analytics/shared";

const IN = [{ key: "bytes_in", label: "Ingress", color: "var(--color-faint)", type: "area" }];
const OUT = [{ key: "bytes_out", label: "Egress", color: "var(--color-brand)", type: "area" }];
const BY = [["route", "Routes"], ["country", "Countries"], ["key", "Keys"], ["ip", "Addresses"], ["agent", "Clients"]];

/** Data in (ingress), data out (egress) and the rate between them, by service and then by what uses the most. */
export default function Network({ env, minutes, onFind }) {
  const state = useTW(env, "/v1/overview", { minutes });
  const [by, setBy] = useState("route");
  const most = useTW(env, "/v1/breakdown", { minutes, by, order: "bandwidth", limit: 25 });
  return (
    <Loading state={state}>
      {(t) => {
        const rate = (n) => `${bytes(n / (minutes * 60))}/s`;
        return (
          <Stack>
            <div className="md:col-span-6"><Strip items={[
              { label: "Ingress", value: bytes(t.totals.bytes_in), delta: t.change.bytes_in, worse: "none" },
              { label: "Egress", value: bytes(t.totals.bytes_out), delta: t.change.bytes_out, worse: "none" },
              { label: "Average bandwidth", value: rate(t.totals.bytes_in + t.totals.bytes_out) },
              { label: "Sent per request", value: t.totals.requests ? bytes(t.totals.bytes_out / t.totals.requests) : "–" },
            ]} /></div>
            <Pane className="md:col-span-3" title="Ingress"><Chart data={t.series} series={IN} stepSeconds={t.step_seconds} format={bytes} height={160} bare /></Pane>
            <Pane className="md:col-span-3" title="Egress"><Chart data={t.series} series={OUT} stepSeconds={t.step_seconds} format={bytes} height={160} bare /></Pane>
            <Pane className="md:col-span-6" title="By service" flush>
              <Table rows={t.by_service.filter((r) => r.service !== "other" && r.service !== "ai")} columns={[
                { label: "Service", render: (r) => serviceName(r.service) },
                { label: "Requests", align: "right", render: (r) => number(r.requests) },
                { label: "Ingress", align: "right", render: (r) => bytes(r.bytes_in) },
                { label: "Egress", align: "right", render: (r) => bytes(r.bytes_out) },
                { label: "Bandwidth", align: "right", render: (r) => rate(r.bytes_in + r.bytes_out) },
              ]} />
            </Pane>
            <Pane className="md:col-span-6" title="What used the most" actions={<Segmented options={inPlan("audience") ? BY : BY.slice(0, 1)} value={by} onChange={setBy} />} flush>
              <Loading state={most}>
                {(d) => (
                  <Table rows={d.data} empty="Nothing in this period." onRowClick={by === "route" ? undefined : (r) => onFind(term(by, r.name))} columns={[
                    { label: BY.find(([k]) => k === by)[1].replace(/s$/, ""), render: (r) => <span className="block max-w-[340px] truncate">{r.name}</span> },
                    { label: "Requests", align: "right", render: (r) => number(r.n) },
                    { label: "Ingress", align: "right", render: (r) => bytes(r.bytes_in) },
                    { label: "Egress", align: "right", render: (r) => bytes(r.bytes_out) },
                    { label: "Share", align: "right", render: (r) => `${Math.round(r.share * 100)}%` },
                  ]} />
                )}
              </Loading>
            </Pane>
          </Stack>
        );
      }}
    </Loading>
  );
}
