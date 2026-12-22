import { useState } from "react";
import { Alert, Badge, Card, CodeBlock, CopyText, Details, Status, cn, when } from "@/shared/components/ui";
import { DockedPanel } from "@/shared/components/DockedTable";
import { serviceName } from "@/features/traffic/api";
import Waterfall from "@/features/observability/Waterfall";
import { MethodBadge, ms, statusTone } from "@/features/observability/shared";

// Notes the request record keeps that have a tab of their own; anything else is shown under "Other notes".
const SKIP = new Set(["spans", "logs", "traceback", "http", "spans_dropped", "logs_dropped"]);
const levelTone = (level) => (level === "error" || level === "critical" ? "danger" : level === "warning" ? "warn" : level === "debug" ? "neutral" : "info");
const bytes = (n) => (n == null ? null : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);

/**
 * One request, opened. Tabs keep each kind of detail apart: Overview (figures, the error, every fact about the request), Headers (the query
 * and the request's and response's headers, credentials hidden by the server), Timeline (the waterfall of timed steps), Logs, and what it
 * started (flow runs, events, jobs).
 */
export default function RequestTrace({ value, onClose }) {
  const summary = value.summary || {};
  const request = (value.requests || [])[0];
  const http = request?.notes?.http || null;
  const started = [
    ...(value.flow_runs || []).map((run) => ({ key: `flow-${run.id}`, kind: "Flow run", name: run.flow, status: run.status, line: `${run.trigger} · ${ms(run.duration_ms)}`, error: run.error, detail: { input: run.input, output: run.output, steps: run.trace || [] } })),
    ...(value.events || []).map((event) => ({ key: `event-${event.id}`, kind: "Event", name: event.name, line: event.id, detail: event })),
    ...(value.jobs || []).map((job) => ({ key: `job-${job.id}`, kind: "Job", name: job.job, status: job.status, line: job.id, detail: job })),
  ];
  const extra = Object.entries(request?.notes || {}).filter(([k, v]) => !SKIP.has(k) && v != null);
  const headerCount = (http?.request_headers?.length || 0) + (http?.response_headers?.length || 0);
  const logs = value.logs || [];
  const [tab, setTab] = useState("overview");

  const tabs = [
    { value: "overview", label: "Overview" },
    { value: "headers", label: "Headers" },
    { value: "timeline", label: "Timeline" },
    { value: "logs", label: "Logs" },
    { value: "started", label: "Started" },
  ].filter((t) => ({ headers: headerCount, timeline: value.spans?.length, logs: logs.length, started: started.length })[t.value] !== 0 && (t.value !== "timeline" || value.spans?.length));

  return (
    <DockedPanel
      title={request ? `${request.method} ${request.path}` : value.request_id}
      subtitle={request ? `${when(request.started_at)} · ${ms(summary.duration_ms)}` : undefined}
      tabs={tabs.length > 1 ? tabs : undefined}
      tab={tab}
      onTab={setTab}
      onClose={onClose}
    >
      {tab === "overview" && <OverviewTab value={value} request={request} http={http} summary={summary} extra={extra} />}
      {tab === "headers" && <HeadersTab http={http} />}
      {tab === "timeline" && (
        <Card title="Timeline" description={summary.slowest_span ? `Every timed step on one axis. Slowest: ${summary.slowest_span.kind} ${summary.slowest_span.name ? `“${summary.slowest_span.name}”` : ""}, ${ms(summary.slowest_span.duration_ms)}.` : "Every timed step, on one axis."} flush>
          {value.spans?.length ? <Waterfall spans={value.spans} total={summary.duration_ms} /> : <Empty>No timed steps were recorded for this request.</Empty>}
          {request?.notes?.spans_dropped ? <p className="m-0 border-t border-line px-4 py-2.5 text-caption text-faint">{request.notes.spans_dropped} more steps were not kept (a request keeps its first 200).</p> : null}
        </Card>
      )}
      {tab === "logs" && <LogsTab logs={logs} dropped={request?.notes?.logs_dropped} />}
      {tab === "started" && <StartedTab started={started} />}
    </DockedPanel>
  );
}

function OverviewTab({ value, request, http, summary, extra }) {
  // behind a proxy the platform sees plain http: the scheme the caller used is in x-forwarded-proto
  const forwarded = (http?.request_headers || []).find(([name]) => name === "x-forwarded-proto")?.[1];
  const scheme = (forwarded || http?.scheme || "").split(",")[0].trim().toLowerCase();
  const who = request ? [
    ["Caller", request.user || "No signed-in user"],
    ["Role", request.role],
    ["IP address", request.ip],
    ["Country", request.country],
    ["User agent", request.user_agent],
  ] : [];
  const what = request ? [
    ["Method", request.method],
    ["Path", request.path],
    ["Route", request.route === request.path ? null : request.route || "unmatched route"],
    ["Status", request.status],
    ["Host", http?.host],
    ["Protocol", http?.version ? `HTTP/${http.version}` : null],
    ["Encrypted", scheme ? (scheme === "https" ? "Yes (https)" : "No (http)") : null],
    ["Received", bytes(request.bytes_in)],
    ["Sent", bytes(request.bytes_out)],
  ] : [];
  const where = request ? [
    ["Request ID", value.request_id],
    ["Service", request.service ? serviceName(request.service) : null],
    ["Environment", request.env],
    ["Started", request.started_at ? `${new Date(request.started_at).toLocaleString()} (${when(request.started_at)})` : null],
    ["Took", ms(request.duration_ms)],
  ] : [];
  return (
    <div className="flex flex-col gap-3.5">
      {Boolean(value.spans?.length || summary.logs || summary.flows || summary.events || summary.jobs) && <Card title="Summary" flush>
        <div className="grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] divide-x divide-line max-tablet:divide-x-0">
          <Figure label="Duration" value={ms(summary.duration_ms)} bad={summary.failed} />
          <Figure label="Steps" value={summary.spans || 0} sub={summary.failed_spans ? `${summary.failed_spans} failed` : null} bad={summary.failed_spans > 0} />
          <Figure label="Database" value={summary.db_queries || 0} sub={summary.db_queries ? `queries · ${ms(summary.db_ms)}` : "queries"} />
          <Figure label="Logs" value={summary.logs || 0} />
          <Figure label="Flow runs" value={summary.flows || 0} />
          <Figure label="Events and jobs" value={`${summary.events || 0} / ${summary.jobs || 0}`} />
        </div>
      </Card>}

      {value.error && (
        <Card title="What went wrong" description="The request failed with this error." flush>
          <div className="flex flex-col gap-3 p-4">
            <Alert tone="error">{value.error}</Alert>
            {value.traceback && <CodeBlock code={value.traceback} label="traceback" className="max-h-[360px] overflow-auto" />}
          </div>
        </Card>
      )}

      {request ? (
        <div className="grid grid-cols-1 gap-3.5">
          <Facts title="The request" rows={what} />
          <Facts title="Who called" rows={who} />
          <Facts title="Where it ran" rows={where} copy="Request ID" />
        </div>
      ) : <Card title="Request" flush><Empty>No request record: only what it started was kept.</Empty></Card>}

      {extra.length > 0 && (
        <Card title="Other notes" description="Anything else the platform noted while it ran (cache hits, the policy decision, events emitted)." flush>
          <div className="px-4 py-3"><Details value={Object.fromEntries(extra)} /></div>
        </Card>
      )}
    </div>
  );
}

/** A card of label/value rows; empty values are left out. */
function Facts({ title, rows, copy }) {
  const shown = rows.filter(([, v]) => v != null && v !== "");
  return (
    <Card title={title} flush>
      <dl className="m-0 grid grid-cols-[minmax(96px,auto)_minmax(0,1fr)] text-ui [&>dd]:m-0">
        {shown.map(([label, v]) => (
          <div key={label} className="contents">
            <dt className="border-b border-line px-4 py-2.5 text-muted last-of-type:border-b-0">{label}</dt>
            <dd className="min-w-0 border-b border-line px-4 py-2.5 font-mono text-ui-sm break-words">{label === copy ? <CopyText text={String(v)} /> : String(v)}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

function HeadersTab({ http }) {
  if (!http) {
    return <Card title="Headers" flush><Empty>This request was recorded before headers were kept. Newer requests show their query and headers here.</Empty></Card>;
  }
  return (
    <div className="flex flex-col gap-3.5">
      <p className="m-0 text-ui-sm text-muted">Passwords, keys, tokens, cookies and signatures are never stored: only their kind and first characters, so you can tell which was used.</p>
      <Pairs title="Query parameters" pairs={http.query} empty="No query string." />
      <Pairs title="Request headers" description="What the caller sent." pairs={http.request_headers} empty="No headers were recorded." />
      <Pairs title="Response headers" description="What the platform answered with." pairs={http.response_headers} empty="No response headers were recorded." />
    </div>
  );
}

/** A name/value table in the order they were sent (a name can repeat). */
function Pairs({ title, description, pairs, empty }) {
  const rows = pairs || [];
  return (
    <Card title={rows.length ? `${title} · ${rows.length}` : title} description={description} flush>
      {rows.length ? (
        <table className="w-full table-fixed border-collapse text-left">
          <tbody>
            {rows.map(([name, v], index) => (
              <tr key={`${name}-${index}`} className="border-b border-line last:border-b-0 hover:bg-hover">
                <th scope="row" className="w-[34%] px-4 py-2 align-top font-mono text-ui-sm font-normal text-muted break-words">{name}</th>
                <td className={cn("px-4 py-2 align-top font-mono text-ui-sm break-all", String(v).includes("(hidden,") && "text-faint italic")}>{v}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <Empty>{empty}</Empty>}
    </Card>
  );
}

function LogsTab({ logs, dropped }) {
  return (
    <Card title="Logs" description={`${logs.length} written while it ran, by the request and the flows it started`} flush>
      {logs.length ? (
        <div className="flex flex-col">
          {logs.map((log, index) => (
            <div key={`${log.run_id || "request"}-${index}`} className="flex flex-col gap-1.5 border-b border-line px-4 py-2.5 last:border-b-0">
              <div className="flex items-baseline gap-2.5">
                <Badge tone={levelTone(log.level)}>{log.level || "info"}</Badge>
                <span className="min-w-0 flex-1 font-mono text-ui-sm break-words">{log.message}</span>
                <span className="shrink-0 text-caption text-faint">{log.source}{log.at_ms != null ? ` · +${ms(log.at_ms)}` : ""}</span>
              </div>
              {(log.data != null || Object.keys(log.tags || {}).length > 0) && <Details value={{ ...(Object.keys(log.tags || {}).length ? { tags: log.tags } : {}), ...(log.data != null ? { data: log.data } : {}) }} />}
            </div>
          ))}
          {dropped ? <p className="m-0 px-4 py-2.5 text-caption text-faint">{dropped} more lines were not kept (a request keeps its first 200).</p> : null}
        </div>
      ) : <Empty>Nothing was logged.</Empty>}
    </Card>
  );
}

function StartedTab({ started }) {
  return (
    <Card title="What it started" description="Flow runs, events and jobs this request set going." flush>
      {started.length ? (
        <div className="flex flex-col">
          {started.map((item) => (
            <details key={item.key} className="group border-b border-line last:border-b-0" open={item.status === "failed"}>
              <summary className="flex cursor-pointer list-none items-center gap-3 px-4 py-3 hover:bg-hover [&::-webkit-details-marker]:hidden">
                <span className="w-[72px] shrink-0 text-ui-sm text-muted">{item.kind}</span>
                <code className="min-w-0 flex-1 truncate">{item.name}</code>
                <span className="truncate text-ui-sm text-faint max-tablet:hidden">{item.line}</span>
                {item.status && <Status value={item.status} />}
              </summary>
              <div className="flex flex-col gap-2.5 bg-sunken px-4 py-3.5">
                {item.error && <Alert tone="error">{item.error}</Alert>}
                <Details value={item.detail} />
              </div>
            </details>
          ))}
        </div>
      ) : <Empty>It did not start any flows, events or jobs.</Empty>}
    </Card>
  );
}

function Empty({ children }) {
  return <p className="m-0 px-4 py-5 text-ui text-muted">{children}</p>;
}

/** One figure in the summary strip. */
function Figure({ label, value, sub, bad }) {
  return (
    <div className="flex min-w-0 flex-col gap-1 px-4 py-3.5">
      <span className="text-ui-sm text-muted">{label}</span>
      <span className={cn("text-display-sm leading-tight font-semibold tracking-[-0.02em] tabular-nums", bad ? "text-danger" : "text-fg")}>{value}</span>
      {sub && <span className="text-caption text-faint">{sub}</span>}
    </div>
  );
}
