// A flow's last runs, the way a schedule shows its own: how each ended, what started it, when, how long it took and why it failed.
// Opening a run shows every step it took. Opened from the flows list and from the flow's editor.
import { useState } from "react";
import { Card, EmptyState, Loading, Segmented, Sheet, Table, when } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import FlowRunDetail from "@/features/observability/FlowRunDetail";
import { envPath, useApi } from "@/app/core/api";
import { dateText } from "@/shared/ui/details";

const DOT = { succeeded: "hidden", failed: "bg-danger", running: "bg-faint animate-pulse", waiting: "bg-faint" };
const WORDS = { succeeded: "Succeeded", failed: "Failed", running: "Running", waiting: "Waiting" };
const FILTERS = [["", "All"], ["failed", "Failed"], ["succeeded", "Succeeded"]];

function Outcome({ run }) {
  return (
    <span className="inline-flex items-center gap-2.5 whitespace-nowrap">
      <span className={`size-1.5 shrink-0 rounded-full ${DOT[run.status] || "bg-faint"}`} />
      <span className="font-medium text-fg">{WORDS[run.status] || run.status}</span>
    </span>
  );
}

function took(ms) {
  if (ms == null) return <span className="text-faint">—</span>;
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(ms < 10000 ? 1 : 0)} s`;
}

export default function FlowHistory({ env, name, onClose }) {
  const [status, setStatus] = useState("");
  const runs = useApi(`${envPath(env)}/flow-runs`, { params: { flow: name, status, limit: 50 }, interval: 5000 });
  const [open, setOpen] = useState(null);
  return (
    <>
      <Sheet title={name} subtitle="Run history" icon="flows" onClose={onClose}>
        <Loading state={runs}>
          {(data) => (data.data.length === 0 && !status ? (
            <EmptyState art="flows" title="No runs yet" docs={false}>
              Each time this flow runs, the run shows up here: what started it, how it ended and how long it took. Use <b>Test run</b> in the
              editor to see one now. A flow with <b>Record runs</b> turned off keeps no history.
            </EmptyState>
          ) : (
            <Card bleed flush title="Runs" description="The last 50, newest first. Open a run to see its steps."
              actions={<Segmented options={FILTERS} value={status} onChange={setStatus} />}>
              <Table
                rows={data.data}
                empty="No runs match."
                onRowClick={setOpen}
                columns={[
                  { label: "Result", render: (r) => <Outcome run={r} /> },
                  { label: "When", render: (r) => <span className="whitespace-nowrap text-muted" title={dateText(r.created_at)}>{when(r.created_at)}</span> },
                  { label: "Started by", render: (r) => <span className="text-muted">{r.trigger || "—"}</span> },
                  { label: "Took", align: "right", render: (r) => <span className="whitespace-nowrap tabular-nums text-muted">{took(r.duration_ms)}</span> },
                  { label: "Details", render: (r) => (r.error
                    ? <span className="line-clamp-1 max-w-[340px] text-ui-sm text-muted" title={r.error}>{r.error}</span>
                    : <span className="inline-flex items-center gap-1 text-ui-sm text-muted">View steps<Icon name="chevronRight" size={13} /></span>) },
                ]}
              />
            </Card>
          ))}
        </Loading>
      </Sheet>
      {open && <FlowRunDetail env={env} run={open} onClose={() => setOpen(null)} />}
    </>
  );
}
