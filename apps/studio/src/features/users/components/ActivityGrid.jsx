import { useEffect, useMemo, useRef, useState } from "react";
import { heatmapWeeks, monthLabels, streaks } from "@/features/users/lib/heatmap";

import { cn } from "@/shared/ui/cn";

/** One day's square, and its colour by how busy the day was (0 none … 4 busiest). */
const CELL = "inline-block size-(--cell,11px) rounded-hair transition-transform duration-100 ease-smooth";
const LEVEL = ["bg-fg/7 shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--color-fg)_5%,transparent)]", "bg-brand/28", "bg-brand/52", "bg-brand/76", "bg-brand"];

const WEEKDAYS = ["", "Mon", "", "Wed", "", "Fri", ""];
const longDate = (iso) => new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });

/** A year of a person's activity as a grid of days, the way GitHub draws contributions: one square a day, darker is busier. */
export default function ActivityGrid({ days, weeks = 53, total, noun = "events", metric = "total" }) {
  const columns = useMemo(() => heatmapWeeks(days, weeks, new Date(), metric), [days, weeks, metric]);
  const months = useMemo(() => monthLabels(columns), [columns]);
  const { best, current } = useMemo(() => streaks(columns), [columns]);
  const [hover, setHover] = useState(null);
  const scroller = useRef(null);
  // The newest weeks are on the right: start there, so today is in view when the grid is wider than its panel.
  useEffect(() => { if (scroller.current) scroller.current.scrollLeft = scroller.current.scrollWidth; }, [columns]);
  const sum = total ?? columns.flat().reduce((a, c) => a + c.count, 0);
  const active = columns.flat().filter((c) => c.count > 0).length;

  return (
    <div className="grid gap-2.5 rounded-xl border border-line-strong bg-[color-mix(in_srgb,var(--color-surface)_55%,var(--color-canvas))] px-4 pt-3.5 pb-3 not-in-[.uact]:mb-3.5" role="group" aria-label={`${sum} ${noun} in the last year`}>
      <div className="flex flex-wrap items-baseline gap-1.5 text-ui text-muted [&>b]:text-heading [&>b]:text-fg">
        <b>{sum.toLocaleString()}</b> {noun} in the last year
        <span className="ml-auto min-h-[1em] text-xs text-muted [&_b]:text-xs [&_b]:text-fg" aria-live="polite">
          {hover ? <>{hover.count ? `${hover.count} on` : "None on"} <b>{longDate(hover.date)}</b>{hover.failed ? ` · ${hover.failed} failed` : ""}</> : null}
        </span>
      </div>
      <div className="overflow-x-auto pb-1" ref={scroller}>
        <div className="grid w-max min-w-full grid-cols-[26px_auto] grid-rows-[14px_auto] gap-x-1.5 gap-y-1 [--cell:11px] [--gap:3px]" style={{ "--weeks": weeks }}>
          <div className="col-start-2 grid grid-cols-[repeat(var(--weeks),var(--cell))] gap-x-(--gap) text-2xs text-faint [&_span]:whitespace-nowrap" aria-hidden="true">
            {months.map((m) => <span key={m.index} style={{ gridColumn: m.index + 1 }}>{m.name}</span>)}
          </div>
          <div className="row-start-2 grid grid-rows-[repeat(7,var(--cell))] gap-y-(--gap) text-3xs leading-(--cell) text-faint" aria-hidden="true">{WEEKDAYS.map((d, i) => <span key={i}>{d}</span>)}</div>
          <div className="agrid-cells col-start-2 row-start-2 grid auto-cols-(--cell) grid-flow-col grid-rows-[repeat(7,var(--cell))] gap-(--gap)">
            {columns.map((column) => column.map((cell) => (
              <i
                key={cell.date}
                data-level={cell.level} className={cn(CELL, cell.future ? "bg-transparent shadow-none" : LEVEL[cell.level], cell.failed && "shadow-[inset_0_-2px_0_var(--color-danger)]", !cell.future && "hover:relative hover:z-1 hover:scale-[1.35] hover:shadow-[0_0_0_1.5px_var(--color-fg)]")}
                title={cell.future ? undefined : `${cell.count} ${cell.count === 1 ? "event" : "events"} on ${longDate(cell.date)}`}
                onMouseEnter={() => !cell.future && setHover(cell)}
                onMouseLeave={() => setHover(null)}
              />
            )))}
          </div>
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-faint">
        <span>{active} active {active === 1 ? "day" : "days"} · longest streak {best} · current streak {current}</span>
        <span className="inline-flex items-center gap-[3px] [&>i:first-of-type]:ml-1 [&>i:last-of-type]:mr-1" aria-hidden="true">Less <i data-level="0" className={cn(CELL, LEVEL[0])} /><i data-level="1" className={cn(CELL, LEVEL[1])} /><i data-level="2" className={cn(CELL, LEVEL[2])} /><i data-level="3" className={cn(CELL, LEVEL[3])} /><i data-level="4" className={cn(CELL, LEVEL[4])} /> More</span>
      </div>
    </div>
  );
}
