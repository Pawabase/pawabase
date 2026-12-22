// A schedule's last runs: when each fired, how it ended, how long it took and why it failed. A run that made a flow run opens its steps.
// One line per run in Studio's tray table; colour only on the small status dot, where it means something.
import { useState } from "react";
import { Button, Card, EmptyState, Loading, Sheet, Table, useAction, when } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import FlowRunDetail from "@/features/observability/FlowRunDetail";
import { envPath, post, useApi } from "@/app/core/api";
import { dateText } from "@/shared/ui/details";

const DOT = { ok: "hidden", danger: "bg-danger", warn: "bg-warn", idle: "bg-faint" };

/** What happened, in a few words, and the dot's meaning. */
function outcome(run) {
  if (run.status === "limit") return ["Skipped: plan limit reached", "warn"];
  if (run.status === "skipped") return ["Skipped", "idle"];
  if (run.status === "failed") return ["Could not start", "danger"];
  if (run.status === "emitted") return ["Event sent", "ok"];
  if (run.result === "succeeded") return ["Succeeded", "ok"];
  if (run.result === "failed") return ["Failed", "danger"];
  if (run.result === "running") return ["Running", "idle"];
  return ["Waiting to start", "idle"];
}

function Outcome({ run }) {
  const [text, tone] = outcome(run);
  return (
    <span className="inline-flex items-center gap-2.5 whitespace-nowrap">
      <span className={`size-1.5 shrink-0 rounded-full ${DOT[tone]}${run.result === "running" ? " animate-pulse" : ""}`} />
      <span className="font-medium text-fg">{text}</span>
    </span>
  );
}

function took(ms) {
  if (ms == null) return <span className="text-faint">—</span>;
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(ms < 10000 ? 1 : 0)} s`;
}

export default function ScheduleHistory({ env, name, onClose }) {
  const path = `${envPath(env)}/schedules/${encodeURIComponent(name)}`;
  const runs = useApi(`${path}/runs`, { params: { limit: 50 }, interval: 5000 });
  const [open, setOpen] = useState(null);
  const [run, busy] = useAction();
  const runNow = async () => { if (await run(() => post(`${path}/run`), "Schedule fired")) runs.reload(); };
  return (
    <>
      <Sheet title={name} subtitle="Run history" icon="schedules" onClose={onClose}>
        <Loading state={runs}>
          {(data) => (data.runs.length === 0 ? (
            <EmptyState
              art="schedules"
              title="No runs yet"
              action={<Button variant="primary" disabled={busy} onClick={runNow}><Icon name="play" size={15} />Run now</Button>}
              docs={false}
            >
              Each time this schedule fires, the run shows up here: when it went, how it ended and how long it took. Run it now to see one.
            </EmptyState>
          ) : (
            <Card bleed flush title="Runs" description="The last 50, newest first. Open a run to see its steps." actions={<Button size="sm" disabled={busy} onClick={runNow}><Icon name="play" size={14} />Run now</Button>}>
              <Table
                rows={data.runs}
                onRowClick={(r) => r.flow_run && setOpen({ id: r.flow_run })}
                columns={[
                  { label: "Result", render: (r) => <Outcome run={r} /> },
                  { label: "When", render: (r) => <span className="whitespace-nowrap text-muted" title={dateText(r.fired_at)}>{when(r.fired_at)}{r.manual ? " · by hand" : ""}</span> },
                  { label: "Took", align: "right", render: (r) => <span className="whitespace-nowrap tabular-nums text-muted">{took(r.duration_ms)}</span> },
                  { label: "Details", render: (r) => (r.error
                    ? <span className="line-clamp-1 max-w-[340px] text-ui-sm text-muted" title={r.error}>{r.error}</span>
                    : r.flow_run ? <span className="inline-flex items-center gap-1 text-ui-sm text-muted">View steps<Icon name="chevronRight" size={13} /></span> : <span className="text-faint">—</span>) },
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
