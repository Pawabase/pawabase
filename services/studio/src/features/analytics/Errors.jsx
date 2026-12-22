import { useState } from "react";
import { Badge, Loading, Segmented, Table } from "@/shared/components/ui";
import { term, useTW } from "@/features/traffic/api";
import { Pane, Stack } from "@/features/analytics/Pane";
import { ago, number, serviceName, Spark } from "@/features/analytics/shared";

const STATES = [["open", "Open"], ["resolved", "Resolved"], ["all", "All"]];

/** Failures grouped by what went wrong, so a thousand of the same error is one row, with how often and how lately. */
export default function Errors({ env, onFind }) {
  const [status, setStatus] = useState("open");
  const list = useTW(env, "/v1/errors", { status, limit: 50 });
  return (
    <Stack>
      <Pane className="md:col-span-6" title="Errors" description="Each row is one kind of failure. Click it to see every occurrence in Logs." actions={<Segmented options={STATES} value={status} onChange={setStatus} />} flush>
        <Loading state={list}>
          {(d) => (
            <Table rows={d.data} exportAs="errors" empty={status === "open" ? "No open errors. Nothing has failed lately." : "Nothing here."} onRowClick={(r) => onFind(term("message", r.title))} columns={[
              { label: "What went wrong", render: (r) => <span className="block max-w-[420px] truncate" title={r.title}>{r.title}</span>, csv: (r) => r.title },
              { label: "Where", render: (r) => serviceName(r.service), csv: (r) => r.service },
              { label: "Times", align: "right", render: (r) => number(r.n), csv: (r) => r.n },
              { label: "Lately", render: (r) => <span className="block w-[120px]"><Spark values={(r.series || []).map((p) => p.n)} height={24} /></span>, csv: () => "" },
              { label: "Last seen", render: (r) => ago(r.last_seen), csv: (r) => r.last_seen },
              { label: "State", render: (r) => <Badge tone={r.status === "open" ? "danger" : "neutral"}>{r.regressed_at ? "Came back" : r.status}</Badge>, csv: (r) => r.status },
            ]} />
          )}
        </Loading>
      </Pane>
    </Stack>
  );
}
