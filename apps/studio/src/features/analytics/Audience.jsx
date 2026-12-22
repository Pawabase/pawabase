import { useState } from "react";
import { Loading, Segmented, Table } from "@/shared/components/ui";
import { term, useTW } from "@/features/traffic/api";
import { Pane, Stack } from "@/features/analytics/Pane";
import { bytes, ms, number, nw, percent, ShareBar, Strip } from "@/features/analytics/shared";

const BY = [["country", "Countries"], ["agent", "Clients"], ["key", "API keys"], ["ip", "Addresses"]];
const ONE = { country: "Country", agent: "Client", key: "API key", ip: "Address" };
const flag = (code) => (/^[A-Z]{2}$/.test(code || "") ? String.fromCodePoint(...[...code].map((c) => 127397 + c.charCodeAt(0))) : "");

/** Who is using the project: where from, with what, and under which key. Click a row to see everything they did. */
export default function Audience({ env, minutes, onFind }) {
  const [by, setBy] = useState("country");
  const list = useTW(env, "/v1/breakdown", { minutes, by, order: "requests", limit: 50 });
  return (
    <Stack>
      <Pane className="md:col-span-6" title="Who is using it" actions={<Segmented options={BY} value={by} onChange={setBy} />} flush>
        <Loading state={list}>
          {(d) => (
            <>
              <div className="border-b border-line p-4">
                <Strip items={[
                  { label: BY.find(([k]) => k === by)[1], value: number(d.data.length) },
                  { label: "Busiest", value: d.data[0] ? (by === "country" ? `${flag(d.data[0].name)} ${d.data[0].name}` : d.data[0].name.slice(0, 18)) : "–", note: d.data[0] ? `${Math.round(d.data[0].share * 100)}% of requests` : "" },
                  { label: "Requests", value: number(d.data.reduce((n, r) => n + r.n, 0)) },
                  { label: "Data sent", value: bytes(d.data.reduce((n, r) => n + r.bytes_out, 0)) },
                ]} />
              </div>
              <Table rows={d.data} exportAs={`audience-${by}`} empty="Nothing in this period." onRowClick={(r) => onFind(term(by, r.name))} columns={[
                { label: ONE[by], render: (r) => <span className="block max-w-[360px] truncate">{by === "country" ? `${flag(r.name)} ` : ""}{r.name}</span>, csv: (r) => r.name },
                { label: "Requests", align: "right", render: (r) => <ShareBar share={r.share}>{number(r.n)}</ShareBar>, csv: (r) => r.n },
                { label: "Failed", align: "right", render: (r) => nw(percent(r.error_rate)), csv: (r) => r.error_rate },
                { label: "Typical", align: "right", render: (r) => nw(ms(r.p50_ms)), csv: (r) => r.p50_ms },
                { label: "Sent", align: "right", render: (r) => nw(bytes(r.bytes_out)), csv: (r) => r.bytes_out },
              ]} />
            </>
          )}
        </Loading>
      </Pane>
    </Stack>
  );
}
