import { Fragment, useState } from "react";
import { Badge, cn } from "@/shared/components/ui";
import { kindColor, ms } from "@/features/observability/shared";

/**
 * Every timed step of a request on one time axis, nested under the step that started it. A table in three columns: the step (its
 * kind's colour, its kind, its name), the track (gridlines at quarters, the bar), and how long it took. Open a row to see the
 * step in full.
 */
export default function Waterfall({ spans, total }) {
  const [open, setOpen] = useState(null);
  if (!spans?.length) return <p className="m-0 px-4 py-5 text-ui text-muted">No steps were timed for this request (it predates step tracing, or it did no work).</p>;
  const end = Math.max(total || 0, ...spans.map((s) => s.start_ms + s.duration_ms), 1);
  const depth = {};
  const byId = Object.fromEntries(spans.map((s) => [s.id, s]));
  const levelOf = (s) => (s.parent && byId[s.parent] ? (depth[s.id] ??= levelOf(byId[s.parent]) + 1) : 0);
  const rows = [...spans].sort((a, b) => a.start_ms - b.start_ms || a.id - b.id);
  const grid = "grid grid-cols-[minmax(180px,34%)_minmax(0,1fr)_72px] items-center gap-4 px-4";
  return (
    <div className="text-ui-sm">
      <div className={cn(grid, "h-9 border-b border-line text-2xs text-faint")}>
        <span>Step</span>
        <span className="relative h-full">
          {[0, 0.25, 0.5, 0.75, 1].map((t) => (
            <span key={t} className={cn("absolute top-1/2 -translate-y-1/2 whitespace-nowrap tabular-nums", t === 0 ? "" : t === 1 ? "-translate-x-full" : "-translate-x-1/2")} style={{ left: `${t * 100}%` }}>{ms(end * t)}</span>
          ))}
        </span>
        <span className="text-right">Took</span>
      </div>
      {rows.map((s) => {
        const left = (s.start_ms / end) * 100;
        const width = Math.max((s.duration_ms / end) * 100, 0.5);
        const selected = open === s.id;
        const failed = s.status === "error";
        return (
          <Fragment key={`${s.service}-${s.id}`}>
            <button
              type="button"
              aria-expanded={selected}
              onClick={() => setOpen(selected ? null : s.id)}
              className={cn(grid, "h-9 w-full border-0 border-b border-line bg-transparent text-left transition-colors hover:bg-hover", selected && "bg-hover")}
            >
              <span className="flex min-w-0 items-center gap-2" style={{ paddingLeft: levelOf(s) * 14 }}>
                <span className="size-2 shrink-0 rounded-full" style={{ background: failed ? "var(--color-danger)" : kindColor(s.kind) }} />
                <span className="shrink-0 font-medium text-muted">{s.kind}</span>
                <code className="truncate text-fg" title={s.name}>{s.name}</code>
              </span>
              <span className="relative h-full">
                {[25, 50, 75].map((t) => <span key={t} className="absolute inset-y-0 w-px bg-line" style={{ left: `${t}%` }} />)}
                <span className="absolute top-1/2 h-2 -translate-y-1/2 rounded-full" style={{ left: `${left}%`, width: `${width}%`, minWidth: 3, background: failed ? "var(--color-danger)" : kindColor(s.kind) }} />
              </span>
              <span className={cn("text-right tabular-nums", failed ? "text-danger" : "text-muted")}>{ms(s.duration_ms)}</span>
            </button>
            {selected && (
              <div className="grid animate-enter gap-2.5 border-b border-line bg-sunken px-4 py-3.5">
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-ui-sm text-muted">
                  {failed && <Badge tone="danger">failed</Badge>}
                  <span>Starts at <b className="font-medium text-fg">{ms(s.start_ms)}</b></span>
                  <span>Takes <b className="font-medium text-fg">{ms(s.duration_ms)}</b></span>
                  {s.service && <span>{s.service}</span>}
                </div>
                <pre className="m-0 max-h-[320px] overflow-auto rounded-control border border-line bg-canvas px-3.5 py-3 font-mono text-ui-sm leading-[1.6]">{s.name}</pre>
                {Object.keys(s.attrs || {}).length > 0 && <pre className="m-0 max-h-[320px] overflow-auto rounded-control border border-line bg-canvas px-3.5 py-3 font-mono text-ui-sm leading-[1.6]">{JSON.stringify(s.attrs, null, 2)}</pre>}
              </div>
            )}
          </Fragment>
        );
      })}
    </div>
  );
}
