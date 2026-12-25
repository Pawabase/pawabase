import { inPlan } from "@/app/core/plan";
import { useState } from "react";
import Chart from "@/shared/components/Chart";
import { Loading, Segmented, Table, Tile } from "@/shared/components/ui";
import { Block } from "@/features/traffic/Block";
import { bytes, number, term, useTW } from "@/features/traffic/api";

const SERIES = [{ key: "bytes_out", label: "Sent", color: "var(--color-brand)", type: "area" }, { key: "bytes_in", label: "Received", color: "#3b82f6", type: "line" }];
const BY = [["route", "Path"], ["ip", "Address"], ["key", "Key"], ["agent", "Client"]];

/** A path is counted as "service METHOD /path"; the service is ours to know. */
const label = (by, name) => (by === "route" ? name.split(" ").slice(1).join(" ") : name);
function searchFor(by, name) {
  if (by !== "route") return term(by, name);
  const [service, method, ...path] = name.split(" ");
  const route = path.join(" ");
  return `${term("source", service)} ${term("method", method)} ${route === "(not found)" ? "status:404" : term("route", route)}`;
}

/** How much data went in and out, and what used the most of it. A row opens its requests in Logs. */
export default function Bandwidth({ env, minutes, onFind }) {
  const [by, setBy] = useState("route");
  const state = useTW(env, "/v1/overview", { minutes });
  const most = useTW(env, "/v1/breakdown", { minutes, by, order: "bandwidth", limit: 100 });
  return (
    <>
      <Loading state={state}>
        {(d) => (
          <>
            <div className="mt-8 grid grid-cols-2 overflow-hidden rounded-card border border-line bg-surface">
              <Tile value={bytes(d.totals.bytes_out)} label="Sent" />
              <Tile value={bytes(d.totals.bytes_in)} label="Received" />
            </div>
            <Block framed title="Over time"><Chart data={d.series} series={SERIES} stepSeconds={d.step_seconds} format={bytes} height={160} /></Block>
          </>
        )}
      </Loading>
      <Block flush title="What used the most" actions={<Segmented options={inPlan("audience") ? BY : BY.slice(0, 1)} value={by} onChange={setBy} />}>
        <Loading state={most}>
          {(d) => (
            <Table
              rows={d.data}
              empty="No requests in this period."
              onRowClick={(r) => onFind(searchFor(by, r.name))}
              columns={[
                { label: BY.find(([v]) => v === by)[1], render: (r) => <code className="break-all">{label(by, r.name)}</code> },
                { label: "Requests", align: "right", render: (r) => number(r.n) },
                { label: "Received", align: "right", render: (r) => bytes(r.bytes_in) },
                { label: "Sent", align: "right", render: (r) => bytes(r.bytes_out) },
              ]}
            />
          )}
        </Loading>
      </Block>
    </>
  );
}
