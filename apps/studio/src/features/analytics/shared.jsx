import { bytes, ms, number, percent, serviceName } from "@/features/traffic/api";

const count = (n) => (Number.isInteger(n) ? number(n) : number(Math.round(Number(n) || 0)));
export { bytes, ms, count as number, percent, serviceName };
export const mb = (v) => (v == null ? "–" : v >= 1024 ? `${(v / 1024).toFixed(1)} GB` : `${Math.round(v)} MB`);
export const cpu = (v) => (v == null ? "–" : `${v.toFixed(v < 10 ? 1 : 0)}%`);
export const dash = (v, fn) => (v == null ? "–" : fn(v));

/** A service that has not reported lately, said once in plain words. */
export function Health({ item }) {
  if (!item) return <span className="text-muted">No data</span>;
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <span className={`size-1.5 rounded-full ${item.reporting ? "bg-ok" : "bg-danger"}`} />
      {item.reporting ? "Running" : "Not reporting"}
    </span>
  );
}

const QUIET = { requests: 0, server_errors: 0, client_errors: 0, error_rate: 0, avg_ms: 0, p50_ms: 0, p95_ms: 0, p99_ms: 0, bytes_in: 0, bytes_out: 0 };

/** One service's part of ``/v1/overview?each=1``: its totals and its own chart. One that answered nothing is not in there: it is all zeros. */
export function serviceTraffic(data, service) {
  const mine = data.by_service.find((s) => s.service === service);
  return { totals: mine || QUIET, series: mine?.series || data.series.map((p) => ({ t: p.t, ...QUIET })) };
}

/** One line of a chart per service from ``/v1/compute``: ``name`` picks which number. */
export function merge(services, name, field = "avg") {
  const times = new Map();
  for (const s of services) for (const p of s.series[name] || []) times.set(p.t, { ...(times.get(p.t) || { t: p.t }), [s.service]: p[field] });
  return [...times.values()].sort((a, b) => (a.t < b.t ? -1 : 1));
}

const COLORS = ["var(--color-brand)", "var(--color-faint)", "var(--color-info)", "var(--color-warn)", "var(--color-ok)", "var(--color-danger)", "var(--color-muted)"];
export const linesFor = (services) => services.map((s, i) => ({ key: s.service, label: serviceName(s.service), color: COLORS[i % COLORS.length], type: "line" }));

/** Tiny bars for a service card: ``values`` is the whole bar, ``bad`` the part of it that went wrong. */
export function Spark({ values, bad = [], height = 56 }) {
  const top = Math.max(...values, 1);
  const gap = 2, width = 100 / Math.max(values.length, 1);
  return (
    <svg viewBox="0 0 100 100" preserveAspectRatio="none" style={{ height, width: "100%" }} aria-hidden="true">
      {values.map((v, i) => {
        const h = Math.max((v / top) * 100, v ? 3 : 0.8), e = ((bad[i] || 0) / top) * 100;
        return (
          <g key={i}>
            <rect x={i * width + gap / 4} y={100 - h} width={Math.max(width - gap / 2, 0.5)} height={h} fill={v ? "var(--color-brand)" : "var(--color-line)"} opacity={v ? 0.55 : 1} vectorEffect="non-scaling-stroke" />
            {e > 0 && <rect x={i * width + gap / 4} y={100 - e} width={Math.max(width - gap / 2, 0.5)} height={e} fill="var(--color-danger)" />}
          </g>
        );
      })}
    </svg>
  );
}

/** What each service is called, in the order the sidebar lists them. Control is what Studio talks to. */
export const PARTS = [["tablo", "Data API"], ["idhub", "Sign-in"], ["storage_api", "Storage"], ["realtime", "Realtime"], ["functions", "Functions"], ["mail", "Mail"], ["control", "Control"]];

/** How a number moved against the period before: an arrow and a share. ``worse`` says which way is bad, so only a bad move is coloured. */
export function Delta({ value, worse = "up" }) {
  if (value == null || !Number.isFinite(value)) return null;
  if (Math.abs(value) < 0.005) return <span className="text-ui-sm text-faint">no change</span>;
  const up = value > 0, bad = (worse === "up") === up;
  const text = Math.abs(value) >= 10 ? `${Math.round(Math.abs(value))}×` : `${Math.round(Math.abs(value) * 100)}%`;
  return <span className={`inline-flex items-center gap-1 text-ui-sm ${bad && Math.abs(value) > 0.2 ? "text-danger" : "text-muted"}`}>{up ? "↑" : "↓"} {text}</span>;
}

/** A row of figures divided by hairlines, not boxes: label, value, and how it moved. */
export function Strip({ items }) {
  return (
    <div className="grid grid-cols-2 overflow-hidden rounded-card border border-line bg-surface md:grid-cols-[repeat(auto-fit,minmax(0,1fr))]">
      {items.map((it, i) => (
        <div key={it.label} className={`flex min-w-0 flex-col gap-1 px-5 py-4 ${i ? "md:border-l md:border-line" : ""}`}>
          <span className="truncate text-ui-sm text-muted">{it.label}</span>
          <span className="truncate text-display-md leading-none font-semibold tracking-[-0.03em]">{it.value}</span>
          <span className="h-4"><Delta value={it.delta} worse={it.worse} />{it.note && <span className="text-ui-sm text-faint">{it.note}</span>}</span>
        </div>
      ))}
    </div>
  );
}

/** One measure as a line of the page: its name and latest value on the left, its history filling the rest. */
export function Measure({ title, value, note, children }) {
  return (
    <div className="grid gap-x-8 border-b border-line px-5 py-4 last:border-b-0 md:grid-cols-[190px_minmax(0,1fr)]">
      <div className="flex min-w-0 flex-col gap-1 pt-1">
        <span className="text-ui text-muted">{title}</span>
        <span className="text-display leading-none font-semibold tracking-[-0.03em]">{value}</span>
        {note && <span className="text-ui-sm text-faint">{note}</span>}
      </div>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

/** Rows are services, columns are moments: how dark a cell is says how busy, and red how much of it failed. */
export function Heat({ rows }) {
  const cols = Math.max(...rows.map((r) => r.cells.length), 1);
  const top = Math.max(...rows.flatMap((r) => r.cells.map((c) => c.n)), 1);
  return (
    <div className="flex flex-col gap-1.5">
      {rows.map((row) => (
        <div key={row.key} className="grid items-center gap-3" style={{ gridTemplateColumns: "112px minmax(0,1fr)" }}>
          <span className="truncate text-ui-sm text-muted">{row.label}</span>
          <div className="grid gap-px" style={{ gridTemplateColumns: `repeat(${cols}, minmax(0,1fr))` }}>
            {row.cells.map((c, i) => {
              const bad = c.n ? c.e / c.n : 0;
              const tone = bad > 0.02 ? "var(--color-danger)" : "var(--color-brand)";
              return <span key={i} title={`${number(c.n)} requests${c.e ? `, ${number(c.e)} failed` : ""}`} className="h-6 rounded-hair" style={{ background: c.n ? `color-mix(in srgb, ${tone} ${Math.round(14 + 86 * Math.sqrt(c.n / top))}%, transparent)` : "var(--color-sunken)" }} />;
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

/** A bar for a share of a limit, said in words beside it. ``calm`` when nearly full is no reason to worry. */
export function Gauge({ label, used, total, text, calm }) {
  const share = total ? Math.min(used / total, 1) : 0;
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-baseline justify-between gap-3 text-ui-sm"><span className="text-muted">{label}</span><span className="text-fg">{text}</span></div>
      <div className="h-1.5 overflow-hidden rounded-full bg-sunken"><div className="h-full rounded-full" style={{ width: `${Math.max(share * 100, used ? 2 : 0)}%`, background: share > 0.85 && !calm ? "var(--color-danger)" : "var(--color-fg)" }} /></div>
    </div>
  );
}

/** A number's share as a thin bar behind its text: the cheapest way to see which row matters in a list. */
export function ShareBar({ share, tone = "brand", children }) {
  const width = `${Math.max(0, Math.min(100, (share || 0) * 100))}%`;
  return (
    <span className="relative flex h-6 min-w-[88px] items-center">
      <span className={`absolute inset-y-0 left-0 rounded-chip ${tone === "danger" ? "bg-danger/15" : tone === "warn" ? "bg-warn/20" : "bg-brand/10"}`} style={{ width }} />
      <span className="relative px-2 tabular-nums">{children}</span>
    </span>
  );
}

/** When something last happened, in the shortest honest words. */
export function ago(ts) {
  const s = Math.max(0, (Date.now() - new Date(ts).getTime()) / 1000);
  return s < 60 ? "just now" : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`;
}

/** A cell that keeps its number and unit on one line. */
export const nw = (value) => <span className="whitespace-nowrap">{value}</span>;
