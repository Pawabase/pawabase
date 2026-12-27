import { Badge, Card, cn } from "@/shared/components/ui";

/** The parts of Pawabase a request can be for, as the server names them (the edge's route groups), with their labels. */
export const AREAS = [
  ["auth", "Auth"],
  ["data", "Data API"],
  ["storage", "Storage"],
  ["functions", "Functions"],
  ["realtime", "Realtime"],
  ["ai", "AI"],
  ["webhooks", "Webhooks"],
  ["hooks", "Payment webhooks"],
  ["management", "Management API"],
  ["connect", "Connectors"],
  ["docs", "API docs"],
  ["health", "Health"],
  ["internal", "Internal"],
];
export const areaLabel = (area) => AREAS.find(([value]) => value === area)?.[1] || area || "Other";

export const statusTone = (status) => (status >= 500 ? "red" : status >= 400 ? "yellow" : "green");

export const ms = (value) => {
  const n = Number(value || 0);
  if (n >= 1000) return `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)} s`;
  if (n >= 100) return `${Math.round(n)} ms`;
  return `${n.toFixed(n >= 10 ? 0 : 1)} ms`;
};

export const percent = (value) => `${Number(value || 0).toFixed(Number(value) % 1 ? 1 : 0)}%`;

// One colour per step kind, so a waterfall and a "time by kind" bar read the same.
export const KIND_COLOR = {
  db: "var(--color-brand)",
  cache: "var(--color-ok)",
  http: "var(--color-warn)",
  storage: "var(--color-info)",
  event: "var(--color-series-1)",
  job: "var(--color-series-2)",
  function: "var(--color-series-4)",
  policy: "var(--color-faint)",
  mail: "var(--color-series-5)",
  realtime: "var(--color-series-6)",
};
export const kindColor = (kind) => KIND_COLOR[kind] || "var(--color-muted)";

export function MethodBadge({ method }) {
  return <Badge tone="blue">{method}</Badge>;
}

export function RateBar({ value, tone }) {
  const width = Math.min(100, Math.max(value > 0 ? 3 : 0, value));
  return (
    <div className="rate-bar flex-1 h-1.5 bg-sunken rounded-sm overflow-hidden min-w-10 [&_div]:h-full [&_div]:rounded-sm" title={percent(value)}>
      <div style={{ width: `${width}%`, background: tone }} />
    </div>
  );
}

/** Per-bucket requests with the failing part stacked on top. */
export function Timeline({ points, height = 90 }) {
  const max = Math.max(...points.map((p) => p.requests), 1);
  return (
    <div className="timeline flex items-end gap-0.5" style={{ height }}>
      {points.map((p) => {
        const ok = p.requests - p.server_errors - p.client_errors;
        const title = `${new Date(p.at).toLocaleString()}\n${p.requests} requests · ${p.server_errors} server errors · ${p.client_errors} client errors · p95 ${ms(p.p95_ms)}`;
        return (
          <div key={p.at} className="timeline-col flex-1 flex flex-col-reverse h-full justify-start [&_div]:min-h-0 [&:hover]:outline-[1px_solid_var(--color-brand)]" title={title}>
            <div style={{ height: `${(p.server_errors / max) * 100}%`, background: "var(--color-danger)" }} />
            <div style={{ height: `${(p.client_errors / max) * 100}%`, background: "var(--color-warn)" }} />
            <div style={{ height: `${(Math.max(ok, 0) / max) * 100}%`, background: "var(--color-series-1)" }} />
          </div>
        );
      })}
    </div>
  );
}

export function KindBars({ items }) {
  if (!items?.length) return <div className="text-faint">No steps were recorded for these requests.</div>;
  return (
    <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5">
      <div className="kind-strip flex h-3.5 rounded-sm overflow-hidden gap-0.5">
        {items.map((k) => <div key={k.kind} title={`${k.kind} ${ms(k.total_ms)}`} style={{ flex: Math.max(k.share, 0.01), background: kindColor(k.kind) }} />)}
      </div>
      <div className="kind-legend grid gap-1.5 text-ui">
        {items.map((k) => (
          <div key={k.kind} className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">
            <span className="swatch w-2.5 h-2.5 rounded-xs inline-block flex-none" style={{ background: kindColor(k.kind) }} />
            <b>{k.kind}</b>
            <span className="text-faint">{k.calls} calls · avg {ms(k.avg_ms)} · {Math.round(k.share * 100)}% of time</span>
            {k.errors > 0 && <Badge tone="red">{k.errors} failed</Badge>}
          </div>
        ))}
      </div>
    </div>
  );
}

/** "1.4 MB": a size in bytes for people. */
export const byteLabel = (value) => {
  const n = Number(value) || 0;
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let size = n / 1024, unit = 0;
  while (size >= 1024 && unit < units.length - 1) { size /= 1024; unit += 1; }
  return `${size >= 100 ? size.toFixed(0) : size.toFixed(1)} ${units[unit]}`;
};

/** A detail panel's figures: a titled card holding a ruled strip of label, value and an optional line under it. */
export function SummaryCard({ title = "Summary", description, items }) {
  return (
    <Card title={title} description={description} flush>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(140px,1fr))] divide-x divide-line max-tablet:divide-x-0">
        {items.filter(Boolean).map((it) => (
          <div key={it.label} className="flex min-w-0 flex-col gap-1 px-4 py-3.5">
            <span className="text-ui-sm text-muted">{it.label}</span>
            <span className={cn("text-display-sm leading-tight font-semibold tracking-[-0.02em] tabular-nums", it.bad ? "text-danger" : "text-fg")}>{it.value}</span>
            {it.sub && <span className="text-caption text-faint">{it.sub}</span>}
          </div>
        ))}
      </div>
    </Card>
  );
}

/** A small legend: a swatch and a word per series. */
export function Legend({ items }) {
  return (
    <div className="flex flex-wrap items-center gap-4 text-xs text-muted">
      {items.map(([color, text]) => <span key={text} className="inline-flex items-center gap-1.5"><i className="inline-block size-2 rounded-full" style={{ background: color }} />{text}</span>)}
    </div>
  );
}
