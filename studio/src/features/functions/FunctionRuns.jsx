import { useEffect, useRef, useState } from "react";
import { Button, Empty, Select, Table, useAction, when } from "@/shared/components/ui";
import { post, useApi } from "@/app/core/api";
import { causeOf } from "@/features/runs/Runs";
import { AskPawa } from "@/features/pawa/AskPawa";
import { usePawaPage } from "@/features/pawa/lib/state";
import { Logs } from "@/features/runs/parts";

/** Every kept run of one function, each open to what it logged. */
export default function FunctionRuns({ name }) {
  const [result, setResult] = useState("");
  const runs = useApi(`/functions/${name}/runs`, { params: { result, limit: 200 }, interval: 10_000 });
  const [open, setOpen] = useState(null);
  const rows = runs.data?.data;
  const shown = rows?.find((r) => r.id === open);
  const [run, busy] = useAction();
  const replay = async () => { if (await run(() => post(`/function-jobs/${shown.job_id}/again`), "Started")) runs.reload(); };
  const panel = useRef(null);
  const failed = shown && (shown.failed || shown.status >= 400);
  usePawaPage(shown ? { label: `a run of ${name}`, asks: [failed ? "Why did this run fail?" : "What happened in this run?", `Which runs of ${name} failed lately?`], read: () => ({ item: { run: shown } }) } : null);
  useEffect(() => { if (shown) panel.current?.scrollIntoView({ block: "nearest" }); }, [shown]);
  return (
    <div className="flex min-h-0 flex-1 overflow-auto max-tablet:flex-col">
      <div className="min-w-0 flex-1 p-4">
        <Table
          framed
          state={runs}
          rows={rows}
          search="runs"
          text={(r) => `${r.path} ${r.status} ${r.logs.map((l) => l[1]).join(" ")}`}
          filters={[{ any: "Any start", of: (r) => (r.started_by === "call" ? "Call" : causeOf(r)) }]}
          tools={<div className="w-[150px]"><Select aria-label="Result" value={result} onChange={(e) => setResult(e.target.value)}><option value="">Any result</option><option value="failed">Failed</option><option value="ok">Worked</option></Select></div>}
          onRowClick={(r) => setOpen(r.id === open ? null : r.id)}
          empty={<EmptyRuns result={result} />}
          columns={[
            { label: "When", sort: (r) => r.id, render: (r) => when(r.at) },
            { label: "Started by", sort: (r) => r.started_by, render: (r) => (r.started_by === "call" ? <code>{r.method} {r.path}</code> : causeOf(r)) },
            { label: "Status", sort: (r) => r.status, render: (r) => <span className={r.failed || r.status >= 500 ? "text-danger" : ""}>{r.status}</span> },
            { label: "Time", sort: (r) => r.ms, align: "right", render: (r) => `${r.ms < 10 ? r.ms : Math.round(r.ms)} ms` },
            { label: "Last line logged", render: (r) => <span className="block max-w-[320px] truncate text-muted">{r.logs.at(-1)?.[1] || ""}</span> },
          ]}
        />
      </div>
      {shown && (
        <aside ref={panel} aria-label="Run" className="w-[380px] flex-none border-l border-line p-4 max-tablet:w-full max-tablet:border-t max-tablet:border-l-0">
          <div className="mb-3 flex items-center justify-between"><h2 className="text-body font-semibold">{shown.method} {shown.path}</h2><div className="flex gap-1.5">{failed && <AskPawa message="Why did this run fail, and how do I fix it?">Ask why</AskPawa>}{shown.job_id && <Button size="sm" disabled={busy} onClick={replay}>Replay</Button>}<Button size="sm" variant="ghost" onClick={() => setOpen(null)}>Close</Button></div></div>
          <Logs lines={shown.logs} />
        </aside>
      )}
    </div>
  );
}

const EmptyRuns = ({ result }) => <Empty>{result ? "No runs like that." : "It hasn't been called yet."}</Empty>;
