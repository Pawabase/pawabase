import { useEffect, useState } from "react";
import { withinLogs } from "@/app/core/plan";
import { Icon } from "@/shared/components/icons";
import { Button, Input, Select } from "@/shared/components/ui";
import { Popover } from "@/shared/components/ui";

const KEY = "pawabase.logs.range";
const PRESETS = [[15, "Last 15 minutes"], [60, "Last hour"], [360, "Last 6 hours"], [1440, "Last 24 hours"], [4320, "Last 3 days"], [10080, "Last 7 days"], [20160, "Last 14 days"], [43200, "Last 30 days"]];
const UNITS = [["minutes", 1, "minutes"], ["hours", 60, "hours"], ["days", 1440, "days"]];

/** The period being looked at: ``{ minutes }`` moves with the clock, ``{ since, until }`` stands still. */
export const loadRange = () => {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY));
    if (saved?.since && saved?.until) return { since: saved.since, until: saved.until };
    if (Number(saved?.minutes) > 0) return { minutes: Number(saved.minutes) };
  } catch { /* use the default */ }
  return { minutes: 60 };
};
export const saveRange = (range) => { try { localStorage.setItem(KEY, JSON.stringify(range)); } catch { /* lasts for this page only */ } };

/** What to send with a request. */
export const rangeQuery = (range) => (range.since ? { since: range.since, until: range.until } : { minutes: range.minutes });

const local = (iso) => { const d = new Date(iso); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };
const day = (d) => d.toLocaleDateString([], { month: "short", day: "numeric" });
const clock = (d) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });

export function describeRange(range) {
  if (!range.since) {
    const preset = PRESETS.find(([m]) => m === range.minutes);
    if (preset) return preset[1];
    return range.minutes % 1440 === 0 ? `Last ${range.minutes / 1440} days` : range.minutes % 60 === 0 ? `Last ${range.minutes / 60} hours` : `Last ${range.minutes} minutes`;
  }
  const a = new Date(range.since), b = new Date(range.until);
  return a.toDateString() === b.toDateString() ? `${day(a)}, ${clock(a)} – ${clock(b)}` : `${day(a)} ${clock(a)} – ${day(b)} ${clock(b)}`;
}

function Panel({ range, onApply, close }) {
  const [amount, setAmount] = useState("");
  const [unit, setUnit] = useState("hours");
  const now = new Date();
  const [from, setFrom] = useState(range.since ? local(range.since) : local(new Date(now.getTime() - 3600000)));
  const [to, setTo] = useState(range.until ? local(range.until) : local(now));
  const pick = (next) => { onApply(next); close(); };
  const count = Number(amount);
  const factor = UNITS.find(([k]) => k === unit)[1];
  const custom = from && to && new Date(from) < new Date(to);
  const apply = (next) => pick(next);
  return (
    <div className="flex w-[300px] flex-col gap-3 p-3">
      <div className="flex flex-col gap-0.5">
        {withinLogs(PRESETS).map(([m, label]) => (
          <button key={m} type="button" onClick={() => apply({ minutes: m })} className={`h-8 rounded-control border-0 px-2 text-left text-ui-sm hover:bg-hover ${!range.since && range.minutes === m ? "bg-brand-soft text-brand-fg" : "bg-transparent"}`}>{label}</button>
        ))}
      </div>
      <div className="-mx-3 border-t border-line" />
      <div className="flex flex-col gap-1.5">
        <span className="text-ui-sm text-muted">Last</span>
        <div className="flex gap-2">
          <Input type="number" min="1" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="Number" aria-label="Amount" />
          <div className="w-[110px] shrink-0"><Select aria-label="Unit" value={unit} onChange={(e) => setUnit(e.target.value)}>{UNITS.map(([k, , label]) => <option key={k} value={k}>{label}</option>)}</Select></div>
          <Button disabled={!(count >= 1)} onClick={() => apply({ minutes: Math.min(Math.round(count * factor), 400 * 1440) })}>Set</Button>
        </div>
      </div>
      <div className="-mx-3 border-t border-line" />
      <div className="flex flex-col gap-1.5">
        <span className="text-ui-sm text-muted">Between</span>
        <Input type="datetime-local" value={from} max={to || undefined} onChange={(e) => setFrom(e.target.value)} aria-label="From" />
        <Input type="datetime-local" value={to} min={from || undefined} onChange={(e) => setTo(e.target.value)} aria-label="To" />
        <Button disabled={!custom} onClick={() => apply({ since: new Date(from).toISOString(), until: new Date(to).toISOString() })}>Show this period</Button>
      </div>
    </div>
  );
}

/** A button that says which period is shown and opens the ways to change it. */
export default function TimeRange({ value, onChange }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 60000); return () => clearInterval(t); }, []);
  return (
    <Popover label="Time range" align="end" width={316} maxHeight={640} trigger={(props) => <Button {...props}><Icon name="schedules" size={14} />{describeRange(value)}<Icon name="chevronDown" size={14} /></Button>}>
      {({ close }) => <Panel range={value} onApply={onChange} close={close} />}
    </Popover>
  );
}
