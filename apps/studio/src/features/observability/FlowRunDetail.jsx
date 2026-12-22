// One flow run, opened from the runs list: how it went, what it was given and returned, and each step it took.
import { router } from "@/app/core/nav";
import { envHref } from "@/app/shell/Layout";
import { Alert, Button, Card, Details, Loading, Sheet, when } from "@/shared/components/ui";
import { SummaryCard } from "@/features/observability/shared";
import { envPath, useApi } from "@/app/core/api";
import { dateText } from "@/shared/ui/details";


/** What a step produced, on one line. */
function stepOutput(output) {
  if (output === null || output === undefined) return "";
  const text = typeof output === "string" ? output : JSON.stringify(output);
  return text.length > 220 ? `${text.slice(0, 220)}…` : text;
}

export default function FlowRunDetail({ env, run, onClose }) {
  const detail = useApi(`${envPath(env)}/flow-runs/${run.id}`);
  const data = detail.data || run;
  return (
    <Sheet
      title={data.flow}
      subtitle={`${dateText(data.created_at)} · ${when(data.created_at)}`}
      icon="flows"
      onClose={onClose}
      footer={<Button onClick={() => router.visit(envHref(env, "flows", data.flow))}>Open the flow</Button>}
    >
      <SummaryCard items={[
        { label: "Status", value: data.status, bad: data.status === "failed" },
        { label: "Started by", value: data.trigger || "—" },
        { label: "Took", value: data.duration_ms != null ? `${Math.round(data.duration_ms).toLocaleString()} ms` : "—" },
      ]} />
        {data.error && <Alert tone="error">{data.error}{data.node && <> at <code>{data.node}</code></>}</Alert>}
        <Loading state={detail}>
          {(full) => (
            <>
              <Card title="Steps" description="Each step it took, in order.">
                {(full.trace || []).length === 0 ? <p className="m-0 text-ui-sm text-muted">No steps were recorded for this run.</p> : (
                  <ol className="m-0 flex list-none flex-col p-0">
                    {full.trace.map((step, index) => (
                      <li key={index} className={`border-l-2 py-1.5 pl-3 ${step.error ? "border-l-danger" : "border-l-line-strong"}`}>
                        <div className="flex items-baseline justify-between gap-3">
                          <code className="font-mono text-ui-sm text-fg">{step.node}</code>
                          <span className="shrink-0 text-xs text-faint tabular-nums">{step.duration_ms} ms{step.handle ? ` → ${step.handle}` : ""}</span>
                        </div>
                        {step.error
                          ? <div className="text-ui-sm font-medium text-danger">{step.error}</div>
                          : stepOutput(step.output) && <div className="truncate font-mono text-xs text-faint" title={stepOutput(step.output)}>{stepOutput(step.output)}</div>}
                      </li>
                    ))}
                  </ol>
                )}
              </Card>
              {full.input != null && <Card title="What it was given"><Details value={full.input} /></Card>}
              {full.output != null && <Card title="What it returned"><Details value={full.output} /></Card>}
              {full.logs?.length > 0 && <Card title="Logs"><Details value={full.logs} /></Card>}
            </>
          )}
        </Loading>
    </Sheet>
  );
}
