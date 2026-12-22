import { useEffect, useMemo, useRef, useState } from "react";
import { compact } from "@/shared/components/Chart";
import { Alert, Loading, Table } from "@/shared/components/ui";
import { Block } from "@/features/traffic/Block";
import { useTW } from "@/features/traffic/api";
import { ms } from "@/features/observability/shared";

// Country outlines, pre-projected (Equal Earth) from Natural Earth by scripts/world-map.mjs. Loaded only when this view opens.
let mapPromise = null;
const loadMap = () => (mapPromise ??= import("@/features/observability/assets/worldMap.json").then((m) => m.default || m));

let regionNames = null;
try { regionNames = new Intl.DisplayNames(undefined, { type: "region" }); } catch { /* old browser: codes are shown instead */ }

/** A country's name in the reader's language, from its two-letter code. */
export function countryName(code) {
  if (!code) return "Unknown";
  try { return regionNames?.of(code) || code; } catch { return code; }
}

/** The country's flag as an emoji (two regional-indicator letters). */
export function flag(code) {
  return /^[A-Z]{2}$/.test(code || "") ? String.fromCodePoint(...[...code].map((c) => 0x1f1a5 + c.charCodeAt(0))) : "";
}

const EMPTY_LAND = "color-mix(in srgb, var(--color-fg) 9%, transparent)";
/** Shade for a share of the busiest country (0..1). Square root, so a country with a tenth of the traffic still shows. */
function heat(share) {
  if (!share) return EMPTY_LAND;
  const strength = Math.round(22 + 78 * Math.sqrt(Math.min(1, share)));
  return `color-mix(in srgb, var(--color-brand) ${strength}%, ${EMPTY_LAND})`;
}

function Stat({ label, value, sub }) {
  return (
    <div className="flex min-w-0 flex-col gap-1 border-r border-r-line p-[16px_18px] last:border-r-0">
      <span className="text-ui-sm text-muted">{label}</span>
      <b className="truncate text-display-sm font-bold-plus tracking-[-0.03em]">{value}</b>
      {sub && <span className="truncate text-ui-sm text-faint">{sub}</span>}
    </div>
  );
}

function Share({ value, max }) {
  return (
    <div className="flex min-w-[140px] items-center gap-2">
      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-sunken"><div className="h-full rounded-full bg-brand" style={{ width: `${(value / Math.max(1, max)) * 100}%` }} /></div>
    </div>
  );
}

/** The world, each country shaded by how many requests came from it. Hover (or tap) a country for its numbers. */
function WorldMap({ rows, total, onCountry }) {
  const [map, setMap] = useState(null);
  const [failed, setFailed] = useState(false);
  const [hover, setHover] = useState(null); // { code, x, y } in the frame's pixels
  const frame = useRef(null);
  useEffect(() => { loadMap().then(setMap, () => setFailed(true)); }, []);

  const byCode = useMemo(() => Object.fromEntries(rows.map((row) => [row.country, row])), [rows]);
  const max = rows[0]?.requests || 0;

  // A mouse hovers before it clicks, so a click opens the country's requests at once. A finger has no hover: its first tap shows the
  // numbers and a second tap on the same country opens the requests.
  const pick = (event, code) => {
    const shown = hover?.code === code;
    point(event, code);
    if (byCode[code] && (shown || event.pointerType === "mouse")) onCountry?.(code);
  };
  const point = (event, code) => {
    const box = frame.current?.getBoundingClientRect();
    if (!box) return;
    setHover({ code, x: event.clientX - box.left, y: event.clientY - box.top, width: box.width });
  };

  if (failed) return <Alert tone="error">The map could not be loaded. The table below has the same numbers.</Alert>;
  if (!map) return <div className="aspect-[2/1] w-full animate-pulse rounded-lg bg-sunken" />;

  const shapes = map.shapes;
  const hovered = hover && shapes.find((shape) => shape.code === hover.code);
  const row = hover ? byCode[hover.code] : null;
  const label = (shape) => (shape.code ? countryName(shape.code) : shape.name);

  return (
    <div ref={frame} className="relative w-full select-none" onPointerLeave={() => setHover(null)}>
      <svg viewBox={`0 0 ${map.width} ${map.height}`} className="block h-auto w-full" role="img" aria-label="Map of requests by country">
        <g strokeLinejoin="round">
          {shapes.map((shape) => shape.d && (
            <path key={shape.code || shape.name} d={shape.d} fill={heat(byCode[shape.code]?.requests / max)}
              stroke="var(--color-surface)" strokeWidth="0.6" vectorEffect="non-scaling-stroke"
              className={shape.code ? "cursor-pointer transition-[fill] duration-300" : ""}
              onPointerMove={(e) => shape.code && point(e, shape.code)}
              onClick={(e) => shape.code && pick(e, shape.code)} />
          ))}
          {/* Countries too small to see get a dot, but only when requests came from them: an empty dot for every island would be noise. */}
          {shapes.map((shape) => shape.dot && byCode[shape.code] && (
            <circle key={`dot-${shape.code}`} cx={shape.dot[0]} cy={shape.dot[1]} r="3.4" fill={heat(byCode[shape.code].requests / max)}
              stroke="var(--color-surface)" strokeWidth="1" vectorEffect="non-scaling-stroke" className="cursor-pointer"
              onPointerMove={(e) => point(e, shape.code)} onClick={(e) => pick(e, shape.code)} />
          ))}
        </g>
        {/* The hovered country again, on top, so its whole border shows. */}
        {hovered && (hovered.d
          ? <path d={hovered.d} fill="none" stroke="var(--color-fg)" strokeWidth="1.4" vectorEffect="non-scaling-stroke" pointerEvents="none" />
          : <circle cx={hovered.dot[0]} cy={hovered.dot[1]} r="4.4" fill="none" stroke="var(--color-fg)" strokeWidth="1.4" vectorEffect="non-scaling-stroke" pointerEvents="none" />)}
      </svg>

      {hovered && (
        <div className="pointer-events-none absolute z-10 w-max max-w-[240px] rounded-lg border border-line-strong bg-raised px-3 py-2.5 text-ui-sm shadow-lg"
          style={{ left: Math.min(hover.x + 14, hover.width - 250), top: Math.max(0, hover.y - 12), transform: hover.y > 160 ? "translateY(-100%)" : undefined }}>
          <div className="mb-1 flex items-center gap-1.5 font-semibold text-fg"><span aria-hidden="true">{flag(hovered.code)}</span>{label(hovered)}</div>
          {row ? (
            <div className="grid grid-cols-[auto_auto] gap-x-4 gap-y-0.5 tabular-nums">
              <span className="text-muted">Requests</span><b className="text-right">{row.requests.toLocaleString()}</b>
              <span className="text-muted">Share</span><span className="text-right">{((row.requests / Math.max(1, total)) * 100).toFixed(1)}%</span>
              <span className="text-muted">Server errors</span><span className={`text-right ${row.errors ? "text-danger" : ""}`}>{row.errors.toLocaleString()}</span>
              <span className="text-muted">Client errors</span><span className="text-right">{row.client_errors.toLocaleString()}</span>
              <span className="text-muted">Average time</span><span className="text-right">{ms(row.avg_ms)}</span>
            </div>
          ) : <span className="text-muted">No requests in this window</span>}
        </div>
      )}

      <div className="mt-3 flex items-center gap-2 text-ui-sm text-muted">
        <span>Fewer</span>
        <div className="h-2 w-40 rounded-full" style={{ background: `linear-gradient(to right, ${heat(0.001)}, ${heat(0.25)}, ${heat(1)})` }} />
        <span>More</span>
        {max > 0 && <span className="ml-auto tabular-nums text-faint">Busiest: {compact(max)} requests</span>}
      </div>
    </div>
  );
}

/** Where this environment's requests come from: a world map shaded by requests, and every country ranked. */
export default function Locations({ env, minutes, onCountry }) {
  const state = useTW(env, "/v1/breakdown", { by: "country", minutes, limit: 300 });
  return (
    <Loading state={state}>
      {(data) => {
        // "-" is a request whose country the edge was not told; XX and T1 are Cloudflare's "unknown" and Tor
        const placed = (row) => /^[A-Z]{2}$/.test(row.name) && row.name !== "XX";
        const rows = data.data.filter(placed).map((row) => ({ ...row, country: row.name, requests: row.n }));
        const top = rows[0];
        const total = data.data.reduce((sum, row) => sum + row.n, 0);
        const located = rows.reduce((sum, row) => sum + row.n, 0);
        return (
          <div className="flex flex-col gap-3">
            {total > 0 && !located && <Alert tone="info">These requests arrived without a country. It is added by Cloudflare when your domain goes through it.</Alert>}

            <Block flush>
              <div className="grid grid-cols-[repeat(auto-fit,_minmax(170px,_1fr))]">
                <Stat label="Requests placed" value={compact(located)} sub={total ? `${Math.round((located / total) * 100)}% of ${compact(total)}` : "none in this window"} />
                <Stat label="Countries" value={rows.length} />
                <Stat label="Most requests from" value={top ? <span className="inline-flex items-center gap-2"><span aria-hidden="true">{flag(top.country)}</span>{countryName(top.country)}</span> : "—"}
                  sub={top ? `${compact(top.requests)} requests` : undefined} />
                <Stat label="Not placed" value={compact(total - located)} sub="private networks and unknown addresses" />
              </div>
            </Block>

            <Block title="Requests by country" description="Point at a country for its numbers. Click it to see its requests.">
              <WorldMap rows={rows} total={total} onCountry={onCountry} />
            </Block>

            <Block flush title="Countries">
              <Table rows={rows} empty="No requests were placed in a country in this window." onRowClick={onCountry ? (row) => onCountry(row.country) : undefined}
                columns={[
                  { label: "Country", render: (r) => <span className="inline-flex items-center gap-2"><span aria-hidden="true">{flag(r.country)}</span>{countryName(r.country)} <code className="text-faint">{r.country}</code></span> },
                  { label: "Requests", render: (r) => r.requests.toLocaleString() },
                  { label: "Share", render: (r) => <span className="inline-flex items-center gap-2"><Share value={r.requests} max={top?.requests} /><span className="w-12 text-right tabular-nums">{((r.requests / Math.max(1, total)) * 100).toFixed(1)}%</span></span> },
                  { label: "Server errors", render: (r) => <span className={r.errors ? "text-danger" : "text-faint"}>{r.errors.toLocaleString()}</span> },
                  { label: "Client errors", render: (r) => r.client_errors.toLocaleString() },
                  { label: "Average time", render: (r) => ms(r.avg_ms) },
                ]} />
            </Block>
          </div>
        );
      }}
    </Loading>
  );
}
