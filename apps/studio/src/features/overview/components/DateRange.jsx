import { useMemo, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Button, cn, Input, Popover } from "@/shared/components/ui";

const DAY = 86400000;
const MAX_DAYS = 90;
const WEEKDAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"];

const startOfDay = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate());
const addDays = (date, n) => new Date(date.getFullYear(), date.getMonth(), date.getDate() + n);
const sameDay = (a, b) => a && b && a.getTime() === b.getTime();
const iso = (date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
const parse = (text) => { const [y, m, d] = text.split("-").map(Number); return y && m && d ? new Date(y, m - 1, d) : null; };
export const formatDay = (date) => date.toLocaleDateString(undefined, { month: "short", day: "numeric", year: date.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });

const PRESETS = [
  ["Today", () => { const t = startOfDay(new Date()); return [t, t]; }],
  ["Yesterday", () => { const t = addDays(startOfDay(new Date()), -1); return [t, t]; }],
  ["Last 7 days", () => { const t = startOfDay(new Date()); return [addDays(t, -6), t]; }],
  ["Last 14 days", () => { const t = startOfDay(new Date()); return [addDays(t, -13), t]; }],
  ["Last 30 days", () => { const t = startOfDay(new Date()); return [addDays(t, -29), t]; }],
  ["Last 90 days", () => { const t = startOfDay(new Date()); return [addDays(t, -(MAX_DAYS - 1)), t]; }],
];

/** The ISO timestamps an analytics request sends for a picked pair of days: midnight of the first to midnight after the last. */
export function rangeParams([from, to]) {
  return { from: from.toISOString(), to: addDays(to, 1).toISOString() };
}

const sameRange = (a, b) => a && b && sameDay(a[0], b[0]) && sameDay(a[1], b[1]);
const describe = (range) => (sameDay(range[0], range[1]) ? formatDay(range[0]) : `${formatDay(range[0])} – ${formatDay(range[1])}`);

function Month({ month, from, to, hover, today, onPick, onHover }) {
  const first = new Date(month.getFullYear(), month.getMonth(), 1);
  const lead = (first.getDay() + 6) % 7;
  const total = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate();
  const cells = [...Array(lead).fill(null), ...Array.from({ length: total }, (_, i) => new Date(month.getFullYear(), month.getMonth(), i + 1))];
  const end = to || hover;
  const lo = from && end ? (from <= end ? from : end) : from;
  const hi = from && end ? (from <= end ? end : from) : from;
  const oldest = addDays(today, -(MAX_DAYS - 1));
  return (
    <div className="grid grid-cols-7 gap-y-0.5" role="grid" aria-label={month.toLocaleDateString(undefined, { month: "long", year: "numeric" })}>
      {WEEKDAYS.map((d) => <span key={d} className="pb-1.5 text-center text-2xs font-semibold text-faint">{d}</span>)}
      {cells.map((day, i) => {
        if (!day) return <span key={`b${i}`} />;
        const off = day > today || day < oldest;
        const inside = lo && hi && day >= lo && day <= hi;
        const start = sameDay(day, lo);
        const stop = sameDay(day, hi);
        const edge = start || stop;
        const col = (lead + day.getDate() - 1) % 7;
        return (
          <div key={day.getTime()} className={cn("grid place-items-center", inside && "bg-brand-soft", inside && (start || col === 0 || day.getDate() === 1) && "rounded-l-chip", inside && (stop || col === 6 || day.getDate() === total) && "rounded-r-chip")}>
            <button
              type="button"
              disabled={off}
              onClick={() => onPick(day)}
              onMouseEnter={() => onHover(day)}
              onFocus={() => onHover(day)}
              aria-label={day.toDateString()}
              aria-pressed={edge}
              aria-current={sameDay(day, today) ? "date" : undefined}
              className={cn(
                "grid size-9 place-items-center rounded-chip border-0 bg-transparent text-ui tabular-nums text-fg transition-colors duration-150",
                "enabled:hover:bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/40 disabled:cursor-not-allowed disabled:text-faint/50",
                sameDay(day, today) && !edge && "font-semibold text-brand-fg",
                inside && !edge && "enabled:hover:bg-brand/15",
                edge && "bg-brand font-semibold text-on-brand enabled:hover:bg-brand-hover",
              )}
            >
              {day.getDate()}
            </button>
          </div>
        );
      })}
    </div>
  );
}

/** The panel: a draft the person edits, applied only on Apply. Mounted fresh each time the popover opens. */
function Panel({ value, today, onApply, close }) {
  const [from, setFrom] = useState(value?.[0] || null);
  const [to, setTo] = useState(value?.[1] || null);
  const [hover, setHover] = useState(null);
  const [month, setMonth] = useState(() => new Date((value?.[1] || today).getFullYear(), (value?.[1] || today).getMonth(), 1));
  const pick = (day) => {
    if (!from || to) { setFrom(day); setTo(null); return; }
    if (day < from) { setTo(from); setFrom(day); } else setTo(day);
  };
  const last = to || from;
  const span = from && last ? Math.round((last - from) / DAY) + 1 : 0;
  const valid = from && last && span <= MAX_DAYS;
  const shift = (n) => setMonth((m) => new Date(m.getFullYear(), m.getMonth() + n, 1));
  const atNow = month.getFullYear() === today.getFullYear() && month.getMonth() === today.getMonth();
  const draft = from && last ? [from, last] : null;
  const choose = (range) => { setFrom(range[0]); setTo(range[1]); setMonth(new Date(range[1].getFullYear(), range[1].getMonth(), 1)); };
  const edit = (setter, other) => (event) => {
    const d = parse(event.target.value);
    if (!d || d > today) return;
    setter(d);
    setMonth(new Date(d.getFullYear(), d.getMonth(), 1));
    if (other && ((setter === setFrom && d > other) || (setter === setTo && d < other))) (setter === setFrom ? setTo : setFrom)(d);
  };
  const apply = () => { if (valid) { onApply([from, last]); close(false); } };
  return (
    <div className="flex max-tablet:flex-col" onKeyDown={(e) => { if (e.key === "Enter" && e.target.tagName === "INPUT") apply(); }}>
      <div className="flex w-40 shrink-0 flex-col gap-px border-r border-line p-1.5 max-tablet:w-auto max-tablet:flex-row max-tablet:flex-wrap max-tablet:border-r-0 max-tablet:border-b">
        {PRESETS.map(([name, make]) => {
          const range = make();
          const current = sameRange(draft, range);
          return (
            <button
              key={name}
              type="button"
              onClick={() => choose(range)}
              aria-pressed={current}
              className={cn("flex min-h-8 items-center justify-between gap-2 rounded-chip border-0 bg-transparent px-2 py-1.5 text-left text-ui text-fg transition-colors duration-150 hover:bg-hover focus-visible:bg-hover focus-visible:outline-none", current && "bg-press font-medium-plus")}
            >
              {name}
              {current && <Icon name="check" size={14} className="text-brand" />}
            </button>
          );
        })}
      </div>
      <div className="w-[308px] p-3 max-tablet:w-auto" onMouseLeave={() => setHover(null)}>
        <div className="mb-2 flex items-center justify-between">
          <Button variant="ghost" size="icon-sm" onClick={() => shift(-1)} aria-label="Previous month"><Icon name="chevronRight" size={15} className="rotate-180" /></Button>
          <span className="text-ui font-semibold text-fg">{month.toLocaleDateString(undefined, { month: "long", year: "numeric" })}</span>
          <Button variant="ghost" size="icon-sm" onClick={() => shift(1)} disabled={atNow} aria-label="Next month"><Icon name="chevronRight" size={15} /></Button>
        </div>
        <Month month={month} from={from} to={to} hover={hover} today={today} onPick={pick} onHover={setHover} />
        <div className="mt-3 grid grid-cols-2 gap-2">
          <label className="grid gap-1 text-xs font-medium text-muted">From<Input type="date" value={from ? iso(from) : ""} max={iso(today)} onChange={edit(setFrom, last)} /></label>
          <label className="grid gap-1 text-xs font-medium text-muted">To<Input type="date" value={last ? iso(last) : ""} max={iso(today)} onChange={edit(setTo, from)} /></label>
        </div>
        <div className="mt-3 flex items-center justify-between gap-3 border-t border-line pt-3">
          <span className={cn("text-ui-sm", span > MAX_DAYS ? "text-danger" : "text-muted")}>
            {span ? `${span} day${span === 1 ? "" : "s"}${span > MAX_DAYS ? ` · up to ${MAX_DAYS}` : ""}` : "Pick a first and last day"}
          </span>
          <span className="flex items-center gap-2">
            <Button size="sm" variant="ghost" onClick={() => close()}>Cancel</Button>
            <Button size="sm" variant="primary" disabled={!valid} onClick={apply}>Apply</Button>
          </span>
        </div>
      </div>
    </div>
  );
}

/** A range picker: presets, a month calendar where you click the first and last day, and typed dates. */
export default function DateRange({ value, onApply, active }) {
  const today = useMemo(() => startOfDay(new Date()), []);
  return (
    <Popover
      label="Choose a date range"
      align="end"
      width={480}
      maxHeight={560}
      trigger={(props) => (
        <button
          type="button"
          {...props}
          aria-haspopup="dialog"
          className={cn(
            "inline-flex h-control items-center gap-1.5 rounded-control border border-transparent px-3 text-ui font-medium-plus transition-colors duration-150",
            "focus-visible:outline-none focus-visible:ring-3 focus-visible:ring-brand/20",
            active ? "bg-brand-soft text-brand-fg" : "bg-transparent text-muted hover:bg-hover hover:text-fg aria-expanded:bg-hover aria-expanded:text-fg",
          )}
        >
          <Icon name="schedules" size={14} />
          <span>{value ? describe(value) : "Custom"}</span>
        </button>
      )}
    >
      {({ close }) => <Panel value={value} today={today} onApply={onApply} close={close} />}
    </Popover>
  );
}
