import { useEffect, useRef, useState } from "react";

// Small dependency-free time-series charts drawn in real pixels (so text and
// strokes never stretch), with a hover crosshair and tooltip.
//
// series: [{ key, label, color, type: "area" | "line" | "bar", grouped?: boolean }]
// data:   [{ t: iso, [key]: number }]

function useSize() {
  const ref = useRef(null);
  const [size, setSize] = useState([0, 0]);
  useEffect(() => {
    if (!ref.current) return undefined;
    const observer = new ResizeObserver(([entry]) => setSize([entry.contentRect.width, entry.contentRect.height]));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return [ref, size[0], size[1]];
}

function niceMax(value) {
  if (value <= 0) return 4;
  const power = 10 ** Math.floor(Math.log10(value));
  for (const step of [1, 2, 2.5, 5, 10]) if (step * power >= value) return step * power;
  return 10 * power;
}

export function compact(n) {
  if (n == null) return "–";
  if (Math.abs(n) >= 1e6) return `${(n / 1e6).toFixed(1).replace(/\.0$/, "")}M`;
  if (Math.abs(n) >= 1e4) return `${Math.round(n / 1e3)}k`;
  if (Math.abs(n) >= 1e3) return `${(n / 1e3).toFixed(1).replace(/\.0$/, "")}k`;
  return Number.isInteger(n) ? String(n) : n.toFixed(1);
}

export function timeLabel(iso, stepSeconds, long) {
  const d = new Date(iso);
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const day = d.toLocaleDateString([], { month: "short", day: "numeric" });
  if (stepSeconds < 3600) return time;
  if (stepSeconds < 86400) return long || stepSeconds > 3600 ? `${day} ${time}` : time;
  return day;
}

/** An axis tick: the time, with the day only where it changes (the first tick, and each midnight after). */
function axisLabel(data, i, stepSeconds, every) {
  if (stepSeconds >= 86400) return timeLabel(data[i].t, stepSeconds);
  const d = new Date(data[i].t);
  const first = i < every || new Date(data[i - every].t).toDateString() !== d.toDateString();
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return first && stepSeconds >= 3600 ? `${d.toLocaleDateString([], { month: "short", day: "numeric" })} ${time}` : time;
}

function smoothPath(points) {
  if (points.length < 2) return points.length ? `M${points[0][0]},${points[0][1]}` : "";
  let d = `M${points[0][0]},${points[0][1]}`;
  for (let i = 1; i < points.length; i += 1) {
    const [x0, y0] = points[i - 1];
    const [x1, y1] = points[i];
    const mx = (x0 + x1) / 2;
    d += ` C${mx},${y0} ${mx},${y1} ${x1},${y1}`;
  }
  return d;
}

/** `height` is pixels, or "fill" to take whatever height the container gives the chart (at least 220). */
export default function Chart({ series, data, height: wanted = 220, stepSeconds, format = compact, empty = "No activity in this range yet.", bare = false, timeAxis = false }) {
  const fill = wanted === "fill";
  const [ref, width, measured] = useSize();
  const height = fill ? Math.max(220, Math.floor(measured) || 220) : wanted;
  const [hover, setHover] = useState(null);
  // bare: only the bars, no grid or value labels; timeAxis keeps the times along the bottom
  const pad = bare ? { top: 4, right: 0, bottom: timeAxis ? 22 : 4, left: 0 } : { top: 12, right: 8, bottom: 26, left: 40 };
  const innerW = Math.max(0, width - pad.left - pad.right);
  const innerH = height - pad.top - pad.bottom;
  const bars = series.filter((s) => s.type === "bar");
  const stacked = bars.filter((s) => !s.grouped);
  const grouped = bars.filter((s) => s.grouped);
  const peak = Math.max(
    0,
    ...data.map((row) => Math.max(
      stacked.reduce((sum, s) => sum + (row[s.key] || 0), 0),
      ...grouped.map((s) => row[s.key] || 0),
      ...series.filter((s) => s.type !== "bar").map((s) => row[s.key] || 0),
    )),
  );
  const top = niceMax(peak);
  const n = data.length;
  const slot = n ? innerW / n : 0;
  const x = (i) => pad.left + slot * i + slot / 2;
  const y = (v) => pad.top + innerH - (v / top) * innerH;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => top * f);
  const every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(innerW / 90))));
  const allZero = peak === 0;

  function onMove(e) {
    const box = e.currentTarget.getBoundingClientRect();
    const i = Math.floor((e.clientX - box.left - pad.left) / slot);
    setHover(i >= 0 && i < n ? i : null);
  }

  return (
    <div className={`chart relative w-full [&_svg]:block [&_svg]:overflow-visible ${fill ? "min-h-[220px] flex-1 [&>svg]:absolute [&>svg]:inset-0" : ""}`} ref={ref} style={fill ? undefined : { height }}>
      {width > 0 && (
        <svg width={width} height={height} onMouseMove={onMove} onMouseLeave={() => setHover(null)} role="img">
          {!bare && ticks.map((t) => (
            <g key={t}>
              <line x1={pad.left} x2={width - pad.right} y1={y(t)} y2={y(t)} className="chart-grid stroke-line stroke-1 [stroke-dasharray:3_4]" />
              <text x={pad.left - 8} y={y(t) + 4} textAnchor="end" className="chart-axis fill-faint text-2xs font-sans tabular-nums">{format(t)}</text>
            </g>
          ))}
          {(!bare || timeAxis) && data.map((row, i) => (i % every === 0 ? (
            <text key={row.t} x={Math.min(Math.max(x(i), pad.left + 28), width - pad.right - 28)} y={height - 6} textAnchor="middle" className="chart-axis fill-faint text-2xs font-sans tabular-nums">{axisLabel(data, i, stepSeconds, every)}</text>
          ) : null))}
          {hover != null && <rect x={pad.left + slot * hover} y={pad.top} width={slot} height={innerH} className="chart-hover fill-sunken opacity-70" />}
          {stacked.length > 0 && data.map((row, i) => {
            let base = 0;
            const w = Math.max(2, Math.min(22, slot * 0.62));
            return (
              <g key={`stack-${row.t}`}>
                {stacked.map((s, k) => {
                  const v = row[s.key] || 0;
                  if (!v) return null;
                  const y1 = y(base + v);
                  const h = y(base) - y1;
                  base += v;
                  const last = k === stacked.length - 1 || stacked.slice(k + 1).every((o) => !row[o.key]);
                  return <rect key={s.key} x={x(i) - w / 2} y={y1} width={w} height={Math.max(1, h)} rx={last ? Math.min(5, w / 2) : 0} style={{ fill: s.color }} />;
                })}
              </g>
            );
          })}
          {grouped.length > 0 && data.map((row, i) => {
            const groupW = Math.max(2, Math.min(28, slot * 0.72));
            const gap = grouped.length > 1 ? Math.min(2, groupW * 0.08) : 0;
            const w = Math.max(1, (groupW - gap * (grouped.length - 1)) / grouped.length);
            const start = x(i) - groupW / 2;
            return (
              <g key={`group-${row.t}`}>
                {grouped.map((s, k) => {
                  const v = row[s.key];
                  if (v == null || v === 0) return null;
                  const y1 = y(v);
                  return <rect key={s.key} x={start + k * (w + gap)} y={y1} width={w} height={Math.max(1, y(0) - y1)} rx={Math.min(4, w / 2)} style={{ fill: s.color }} />;
                })}
              </g>
            );
          })}
          {series.filter((s) => s.type !== "bar").map((s, seriesIndex) => {
            // A null value (no data, e.g. latency with no requests) breaks the line.
            const runs = [];
            data.forEach((row, i) => {
              if (row[s.key] == null) runs.push(null);
              else {
                if (!runs.length || runs[runs.length - 1] === null) runs.push([]);
                runs[runs.length - 1].push([x(i), y(row[s.key])]);
              }
            });
            const segments = runs.filter(Boolean);
            const line = segments.map(smoothPath).join(" ");
            const area = segments
              .filter((pts) => pts.length > 1)
              .map((pts) => `${smoothPath(pts)} L${pts[pts.length - 1][0]},${y(0)} L${pts[0][0]},${y(0)} Z`)
              .join(" ");
            const gid = `g-${s.key}`;
            return (
              <g key={s.key}>
                {s.type === "area" && (
                  <>
                    <defs>
                      <pattern id={gid} width="5" height="5" patternUnits="userSpaceOnUse">
                        <circle cx="2.5" cy="2.5" r="1.05" style={{ fill: s.color }} fillOpacity="0.6" />
                      </pattern>
                    </defs>
                    {area && <path d={area} fill={`url(#${gid})`} />}
                  </>
                )}
                <path d={line} fill="none" style={{ stroke: s.color }} strokeWidth={s.type === "area" ? 2.25 : 2} strokeLinecap="round" strokeDasharray={s.dashed ? "4 4" : [undefined, "8 4", "2 4", "10 3 2 3"][seriesIndex % 4]} />
                {segments.map((pts) => pts.length === 1 && <circle key={pts[0][0]} cx={pts[0][0]} cy={pts[0][1]} r={3.5} style={{ fill: s.color }} />)}
                {hover != null && data[hover][s.key] != null && <circle cx={x(hover)} cy={y(data[hover][s.key])} r={4} className="chart-dot fill-surface stroke-[2.5]" style={{ stroke: s.color }} />}
              </g>
            );
          })}
        </svg>
      )}
      {allZero && width > 0 && <div className="chart-empty absolute inset-[0_0_26px_40px] grid place-items-center text-faint text-ui text-center p-[0_16px] pointer-events-none">{empty}</div>}
      {hover != null && data[hover] && (
        <div className="chart-tip absolute transform-[translateX(-50%)] min-w-[170px] rounded-control border border-line-strong bg-raised p-[9px_11px] text-xs text-fg shadow-float flex flex-col gap-1 pointer-events-none z-[3] [&_>_b]:text-caption [&_>_b]:text-muted [&_>_b]:font-semibold" style={{ left: Math.min(Math.max(x(hover), 90), width - 90), top: 4 }}>
          <b>{timeLabel(data[hover].t, stepSeconds, true)}</b>
          {series.map((s) => (
            <div key={s.key} className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 8 }}>
              <span className="swatch w-2.5 h-2.5 rounded-xs inline-block flex-none" style={{ background: s.color }} />
              <span className="flex-1 min-w-0">{s.label}</span>
              <b>{data[hover][s.key] == null ? "–" : format(data[hover][s.key])}</b>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
