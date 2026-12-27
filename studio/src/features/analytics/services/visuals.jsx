import { useState } from "react";
import { Button, CountUp, Empty, SearchInput } from "@/shared/components/ui";
import { term, TOGETHER, useTW } from "@/features/traffic/api";
import { Pane } from "@/features/analytics/Pane";
import { cpu, Delta, mb, ms, number, percent } from "@/features/analytics/shared";

/** Shades of the one ink, darkest first: what tells the parts of a whole apart without a colour for each. */
export const SHADES = [100, 62, 38, 22, 13, 7].map((share) => `color-mix(in srgb, var(--color-brand) ${share}%, var(--color-surface))`);
export const shade = (i) => SHADES[Math.min(i, SHADES.length - 1)];

/** The line every service page opens with: is it well, how much it was asked, and the way into its logs. */
export function Verdict({ env, minutes, service, label, onFind }) {
  const { data } = useTW(env, "/v1/overview", { minutes, service });
  const compute = useTW(env, "/v1/compute", { minutes });
  const mine = compute.data?.services.find((s) => s.service === service);
  const totals = data?.totals;
  const quiet = mine && !mine.reporting;
  const failing = totals && totals.requests > 10 && totals.error_rate > 0.05;
  const words = !totals ? "Checking…" : quiet ? `${label} has stopped reporting` : failing ? `${label} is failing ${percent(totals.error_rate)} of requests` : totals.requests ? (totals.error_rate > 0.05 ? "Running, with some failures" : "Running normally") : "No requests in this period";
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-ui text-muted md:col-span-6">
      <span className="inline-flex items-center gap-2 font-medium text-fg"><span className={`size-2 rounded-full ${!totals ? "bg-line-hover" : failing || quiet ? "bg-danger" : totals.error_rate > 0.05 ? "bg-warn" : "bg-ok"}`} />{words}</span>
      {totals?.requests > 0 && <>
        <span className="tabular-nums">{number(totals.requests)} requests</span>
        <span className="tabular-nums">{percent(totals.error_rate)} failed</span>
        <span className="tabular-nums">95% within {ms(totals.p95_ms)}</span>
      </>}
      <Button size="sm" variant="ghost" className="ml-auto" onClick={() => onFind(term("service", service))}>Open in Logs</Button>
    </div>
  );
}

/** What the service takes to run, in one row at the foot of its page. Nothing when the services share a process: the overview has that. */
export function Costs({ env, minutes, service }) {
  const { data } = useTW(env, "/v1/compute", { minutes });
  const mine = data?.services.find((s) => s.service === service);
  if (!mine || !mine.series.cpu_percent || data.services.some((s) => s.service === TOGETHER && s.reporting)) return null;
  const shown = [["cpu_percent", "CPU", cpu], ["memory_mb", "Memory", mb], ["loop_lag_ms", "Delay before it starts work", ms]].filter(([key]) => mine.series[key]);
  return (
    <Pane className="md:col-span-6" title="What it takes to run" bodyClass="grid gap-6 sm:grid-cols-3">
      {shown.map(([key, name, format]) => <div key={key} className="flex min-w-0 items-end justify-between gap-4"><Fact label={name} value={format(mine.latest[key])} note={`highest ${format(mine.peak[key])}`} /><Trace values={mine.series[key].map((p) => p.avg)} /></div>)}
    </Pane>
  );
}

/** One headline number: what it is, how much, and how it moved. */
export function Fact({ label, value, count, format, note, delta, worse, big }) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <span className="truncate text-ui-sm text-muted">{label}</span>
      <span className={`${big ? "text-display" : "text-display-md"} leading-none font-semibold tracking-[-0.03em] tabular-nums`}>{count != null ? <CountUp value={count} format={format || ((v) => number(Math.round(v)))} duration={500} /> : value}</span>
      <span className="flex min-h-4 items-center gap-1.5"><Delta value={delta} worse={worse} />{note && <span className="truncate text-ui-sm text-faint">{note}</span>}</span>
    </div>
  );
}

/** How a number moved, as a share of what it was; nothing when there was nothing before. */
export const moved = (now, before) => (before ? (now - before) / before : null);

/** A small line without axes. */
export function Trace({ values, width = 96, height = 30 }) {
  const top = Math.max(...values, 1e-9), last = Math.max(values.length - 1, 1);
  return (
    <svg viewBox={`0 0 100 ${height}`} preserveAspectRatio="none" width={width} height={height} className="shrink-0" aria-hidden="true">
      <polyline points={values.map((v, i) => `${(i / last) * 100},${height - 1.5 - (v / top) * (height - 3)}`).join(" ")} fill="none" stroke="var(--color-muted)" strokeWidth="1.5" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

/** One bar cut into the parts of a whole, with what each part is beneath it. ``items`` is ``[{ key, label, value, note? }]``. */
export function Split({ items, format = number, height = "h-3" }) {
  const total = items.reduce((n, item) => n + item.value, 0) || 1;
  const shown = items.filter((item) => item.value > 0);
  return (
    <div className="flex flex-col gap-4">
      <div className={`flex w-full gap-0.5 overflow-hidden rounded-chip ${height}`}>
        {shown.map((item, i) => <span key={item.key} title={`${item.label}: ${format(item.value)}`} style={{ width: `${(item.value / total) * 100}%`, background: shade(i) }} className="min-w-0.5" />)}
      </div>
      <div className="flex flex-wrap gap-x-7 gap-y-3">
        {shown.map((item, i) => (
          <div key={item.key} className="flex min-w-0 items-start gap-2">
            <i className="mt-1 size-2.5 shrink-0 rounded-hair" style={{ background: shade(i) }} />
            <span className="flex min-w-0 flex-col"><span className="text-ui text-fg">{item.label} <span className="text-faint tabular-nums">{item.value / total < 0.005 ? "<1" : Math.round((item.value / total) * 100)}%</span></span><span className="text-ui-sm text-muted tabular-nums">{format(item.value)}{item.note ? ` · ${item.note}` : ""}</span></span>
          </div>
        ))}
      </div>
    </div>
  );
}

/** Things ranked by how much of something they had: a name over a thin bar, the figure at the end. ``bad`` is the part of the bar that went wrong. */
export function Ranked({ items, format = number, tone, empty = "Nothing in this period.", onPick, search }) {
  const [query, setQuery] = useState("");
  const top = Math.max(...items.map((item) => item.value), 1);
  const shown = items.filter((item) => String(item.label).toLowerCase().includes(query.trim().toLowerCase()));
  if (!items.length) return <Empty>{empty}</Empty>;
  return (
    <div className="flex flex-col gap-3.5">
      {search && items.length > 5 && <SearchInput value={query} onChange={(e) => setQuery(e.target.value)} placeholder={`Search ${search}`} aria-label={`Search ${search}`} />}
      {shown.map((item) => {
        const inner = (
          <>
            <span className="flex w-full items-baseline justify-between gap-4 text-ui"><span className={`truncate text-fg ${item.mono ? "font-mono text-ui-sm" : ""}`} title={String(item.label)}>{item.label}</span><span className="shrink-0 text-muted tabular-nums">{item.note && <span className="mr-2.5 text-ui-sm text-faint">{item.note}</span>}{format(item.value)}</span></span>
            <span className="flex h-1.5 w-full overflow-hidden rounded-full bg-sunken">
              <span className={tone === "danger" ? "bg-danger" : "bg-brand"} style={{ width: `${Math.max(((item.value - (item.bad || 0)) / top) * 100, item.value ? 1 : 0)}%` }} />
              {item.bad > 0 && <span className="bg-danger" style={{ width: `${Math.max((item.bad / top) * 100, 1)}%` }} />}
            </span>
          </>
        );
        return onPick
          ? <Button key={item.key} variant="ghost" className="flex h-auto w-full flex-col items-stretch gap-1.5 rounded-none p-0 text-left font-normal hover:bg-transparent" onClick={() => onPick(item)}>{inner}</Button>
          : <div key={item.key} className="flex flex-col gap-1.5">{inner}</div>;
      })}
      {!shown.length && <Empty>No {search} match.</Empty>}
    </div>
  );
}

/** Rows are things, columns are moments: the darker a cell, the busier; red where some of it failed. ``rows`` is ``[{ key, n: [], failed: [] }]``. */
export function Weave({ rows, times, noun = "requests" }) {
  const top = Math.max(...rows.flatMap((row) => row.n), 1);
  const label = (t) => new Date(t).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" });
  return (
    <div className="flex flex-col gap-1">
      {rows.map((row) => (
        <div key={row.key} className="grid grid-cols-[112px_minmax(0,1fr)_56px] items-center gap-3">
          <span className="truncate font-mono text-ui-sm text-muted" title={row.key}>{row.key}</span>
          <div className="grid gap-px" style={{ gridTemplateColumns: `repeat(${times.length}, minmax(0,1fr))` }}>
            {row.n.map((n, i) => {
              const failed = row.failed[i] || 0;
              const ink = failed / (n || 1) > 0.02 ? "var(--color-danger)" : "var(--color-brand)";
              return <span key={times[i]} title={`${label(times[i])}: ${number(n)} ${noun}${failed ? `, ${number(failed)} failed` : ""}`} className="h-6 rounded-hair" style={{ background: n ? `color-mix(in srgb, ${ink} ${Math.round(12 + 88 * Math.sqrt(n / top))}%, transparent)` : "var(--color-sunken)" }} />;
            })}
          </div>
          <span className="text-right text-ui-sm text-muted tabular-nums">{number(row.n.reduce((a, b) => a + b, 0))}</span>
        </div>
      ))}
      <div className="grid grid-cols-[112px_minmax(0,1fr)_56px] gap-3 pt-1 text-2xs text-faint"><span /><span className="flex justify-between"><span>{label(times[0])}</span><span>now</span></span><span /></div>
    </div>
  );
}

/** The 24 hours of a day, where the reader is. */
export function Clock({ hours, noun }) {
  const top = Math.max(...hours, 1), peak = hours.indexOf(Math.max(...hours));
  return (
    <div>
      <div className="flex h-28 items-end gap-1">
        {hours.map((n, hour) => <span key={hour} title={`${String(hour).padStart(2, "0")}:00: ${number(n)} ${noun}`} className="min-w-0 flex-1 rounded-t-hair" style={{ height: `${Math.max((n / top) * 100, 2)}%`, background: !n ? "var(--color-line)" : hour === peak ? "var(--color-brand)" : shade(2) }} />)}
      </div>
      <div className="mt-2 flex justify-between text-2xs text-faint"><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>23:00</span></div>
    </div>
  );
}

/** Each thing as a dot: right is busier, up is slower, size is the time it took in all. ``items`` is ``[{ key, n, ms, bad }]``. */
export function Scatter({ items, noun = "runs", onPick }) {
  const [over, setOver] = useState(null);
  const W = 100, H = 100;
  const log = (v) => Math.log10(Math.max(v, 0.1));
  const xs = items.map((i) => log(i.n)), ys = items.map((i) => log(i.ms)), spent = items.map((i) => i.n * i.ms);
  const place = (v, all, size, from = 8, to = 92) => { const low = Math.min(...all), high = Math.max(...all); return high - low < 1e-6 ? size / 2 : from + ((v - low) / (high - low)) * (to - from); };
  const most = Math.max(...spent, 1);
  return (
    <div className="relative h-64 border-b border-l border-line">
      {[25, 50, 75].map((at) => <span key={at} className="absolute inset-x-0 border-t border-dashed border-line" style={{ top: `${at}%` }} />)}
      {items.map((item, i) => {
        const size = 12 + 40 * Math.sqrt(spent[i] / most), left = place(xs[i], xs, W), bottom = place(ys[i], ys, H, 8, 80);
        const dot = { left: `${left}%`, bottom: `${bottom}%`, width: size, height: size };
        return (
          <Button key={item.key} variant="ghost" aria-label={`${item.key}: ${number(item.n)} ${noun}, ${ms(item.ms)} each`} onMouseEnter={() => setOver(item.key)} onMouseLeave={() => setOver(null)} onFocus={() => setOver(item.key)} onBlur={() => setOver(null)} onClick={() => onPick?.(item)}
            className={`absolute min-h-0 min-w-0 -translate-x-1/2 translate-y-1/2 rounded-full border p-0 transition-opacity ${item.bad ? "border-danger bg-danger/20" : "border-fg/50 bg-brand/15"} ${over && over !== item.key ? "opacity-35" : ""}`} style={dot} />
        );
      })}
      {items.map((item, i) => (over ? over === item.key : i < 3) && (
        <span key={item.key} className="pointer-events-none absolute z-1 -translate-x-1/2 text-center text-2xs whitespace-nowrap text-fg" style={{ left: `clamp(48px, ${place(xs[i], xs, W)}%, calc(100% - 48px))`, bottom: `calc(${place(ys[i], ys, H, 8, 80)}% + ${10 + 20 * Math.sqrt(spent[i] / most)}px)` }}>
          {item.key}{over === item.key && <span className="block text-faint">{number(item.n)} {noun} · {ms(item.ms)}</span>}
        </span>
      ))}
      <span className="absolute right-0 -bottom-6 text-2xs text-faint">busier →</span>
      <span className="absolute top-1 left-2 text-2xs text-faint">↑ slower</span>
    </div>
  );
}

/** What each colour of a chart stands for. */
export function Key({ items }) {
  return <span className="flex flex-wrap items-center gap-x-4 gap-y-1 text-ui-sm text-muted">{items.map((s) => <span key={s.key} className="inline-flex items-center gap-1.5"><i className="size-2 rounded-hair" style={{ background: s.color }} />{s.label}</span>)}</span>;
}

/** A pane of headline numbers beside the chart they come from. */
export function Hero({ facts, legend, children, title }) {
  return (
    <Pane className="md:col-span-6" bodyClass="grid gap-6 p-0 pt-0 pb-0 px-0 md:grid-cols-[232px_minmax(0,1fr)] md:gap-0">
      <div className="flex flex-wrap gap-x-8 gap-y-5 p-5 md:flex-col md:border-r md:border-line">{facts}</div>
      <div className="flex min-w-0 flex-col gap-3 p-5"><div className="flex flex-wrap items-center justify-between gap-2"><h3 className="m-0 text-base font-semibold tracking-[-0.01em]">{title}</h3>{legend && <Key items={legend} />}</div>{children}</div>
    </Pane>
  );
}
