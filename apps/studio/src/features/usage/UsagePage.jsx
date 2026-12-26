import { cloudOnly, WHY } from "@/shared/components/CloudOnly";
import { useEffect, useState } from "react";
import { Icon } from "@/shared/components/icons";
import Layout from "@/app/shell/Layout";
import { Alert, Badge, Button, Card, cn, CountUp, Loading, PageHead } from "@/shared/components/ui";
import { envPath, useApi } from "@/app/core/api";

/*
 * Usage and plan. At the top, the limits closest to running out, as rings that fill and figures that count up. Then each group
 * (traffic, data, people, automation, the project) as its own titled card: a row per resource with what is used, the plan's limit,
 * a bar, and a plain status. A row opens that resource in full: a large ring beside the facts.
 */

const number = (value) => Number.isFinite(Number(value)) ? Number(value) : 0;
const count = (value) => Math.round(number(value)).toLocaleString();
const size = (value) => {
  const n = number(value);
  if (n < 1024) return `${Math.round(n)} B`;
  const units = ["KB", "MB", "GB", "TB"];
  const index = Math.min(Math.floor(Math.log(n) / Math.log(1024)) - 1, units.length - 1);
  const scaled = n / 1024 ** (index + 1);
  return `${scaled >= 100 ? scaled.toFixed(0) : scaled.toFixed(scaled >= 10 ? 1 : 2).replace(/\.?0+$/, "")} ${units[index]}`;
};
const format = (row, value) => row.unit === "bytes" ? size(value) : count(value);
const GROUPS = ["Traffic", "Data", "People", "Automation", "Project"];
const GROUP_NOTE = {
  Traffic: "Requests, bandwidth and realtime in this project.",
  Data: "What this project stores.",
  People: "Who signs in, and how.",
  Automation: "Work that runs without anyone clicking.",
  Project: "How this project is set up.",
};
const ICONS = { Traffic: "networking", Data: "database", People: "team", Functions: "functions", Project: "settings" };
const LIVE = new Set(["max_active_connections"]);

/** `ok`, `warn` (70%+) or `danger` (90%+) for a measured limit; `none` when the project has no limit to measure against. */
const tone = (row) => row.percent == null ? "none" : row.percent >= 90 ? "danger" : row.percent >= 70 ? "warn" : "ok";
const STROKE = { ok: "var(--color-brand)", warn: "var(--color-warn)", danger: "var(--color-danger)", none: "var(--color-line-hover)" };
const FILL = { ok: "bg-brand", warn: "bg-warn", danger: "bg-danger", none: "bg-line-hover" };
const CHIP = { ok: "bg-hover text-muted", warn: "bg-warn-soft text-warn", danger: "bg-danger-soft text-danger", none: "bg-hover text-faint" };

function when(row) {
  if (LIVE.has(row.limit)) return "Right now";
  if (!row.period) return "In total";
  const [year, month] = row.period.split("-").map(Number);
  const next = new Date(Date.UTC(year, month, 1));
  return `Resets ${next.toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" })}`;
}

const status = (row) => {
  if (row.used == null) return row.allowed ? `${format(row, row.allowed)} each` : "No limit";
  if (!row.allowed) return "No limit";
  return row.percent >= 100 ? "Limit reached" : `${Math.round(row.percent)}% used`;
};

/** A ring that fills to the share used, its percent counting up in the middle. */
function Ring({ row, size: box = 112, stroke = 8 }) {
  const r = (box - stroke) / 2;
  const length = 2 * Math.PI * r;
  const share = row.allowed > 0 && row.used != null ? Math.min(1, Math.max(0, (row.percent ?? 0) / 100)) : 0;
  const [drawn, setDrawn] = useState(0);
  useEffect(() => { const frame = requestAnimationFrame(() => setDrawn(share)); return () => cancelAnimationFrame(frame); }, [share]);
  return (
    <div className="relative grid shrink-0 place-items-center" style={{ width: box, height: box }}>
      <svg width={box} height={box} className="-rotate-90" aria-hidden="true">
        <circle cx={box / 2} cy={box / 2} r={r} fill="none" stroke="var(--color-line)" strokeWidth={stroke} />
        <circle cx={box / 2} cy={box / 2} r={r} fill="none" stroke={STROKE[tone(row)]} strokeWidth={stroke} strokeLinecap="round"
          strokeDasharray={length} strokeDashoffset={length * (1 - drawn)} className="transition-[stroke-dashoffset] duration-[1100ms] ease-smooth" />
      </svg>
      <span className="absolute text-center">
        <b className="block text-display-sm leading-none font-semibold tracking-[-0.03em] tabular-nums">{row.allowed > 0 && row.used != null ? <CountUp value={row.percent ?? 0} format={(v) => `${Math.round(v)}%`} /> : "—"}</b>
        <small className="mt-1 block text-2xs text-faint">used</small>
      </span>
    </div>
  );
}

function Bar({ row }) {
  const limited = row.allowed > 0 && row.used != null;
  const [drawn, setDrawn] = useState(0);
  const fill = limited ? Math.min(100, Math.max(row.used ? 1.5 : 0, row.percent ?? 0)) : 0;
  useEffect(() => { const frame = requestAnimationFrame(() => setDrawn(fill)); return () => cancelAnimationFrame(frame); }, [fill]);
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-sunken shadow-[inset_0_1px_1px_rgb(0_0_0/0.35)]" role="progressbar" aria-label={`${row.label} used`} aria-valuenow={limited ? Math.round(row.percent ?? 0) : undefined}>
      {limited && <div className={cn("h-full rounded-full transition-[width] duration-[1100ms] ease-smooth", FILL[tone(row)])} style={{ width: `${drawn}%` }} />}
    </div>
  );
}

/** The limits closest to running out, as rings. */
function Closest({ rows, onOpen }) {
  const limited = rows.filter((row) => row.allowed > 0 && row.used != null).sort((a, b) => (b.percent ?? 0) - (a.percent ?? 0)).slice(0, 4);
  if (limited.length === 0) return null;
  return (
    <Card title="Closest to a limit" description="The parts of the plan this project uses the most of." flush>
      <div className="grid grid-cols-4 divide-x divide-line max-layout:grid-cols-2 max-layout:divide-x-0 max-phone:grid-cols-1">
        {limited.map((row) => (
          <button key={row.limit} type="button" onClick={() => onOpen(row.limit)} className="group flex min-w-0 items-center gap-4 border-0 bg-transparent px-5 py-5 text-left text-fg transition-colors hover:bg-hover">
            <Ring row={row} size={88} stroke={7} />
            <span className="grid min-w-0 gap-1">
              <span className="truncate text-ui font-semibold">{row.label}</span>
              <span className="text-ui-sm tabular-nums text-muted"><CountUp value={row.used} format={(v) => format(row, v)} /> of {format(row, row.allowed)}</span>
              <span className="text-xs text-faint">{when(row)}</span>
            </span>
          </button>
        ))}
      </div>
    </Card>
  );
}

/** One resource: its name and period, what is used against the limit, a bar under it, and a status chip. */
function Row({ row, onOpen }) {
  const measured = row.used != null;
  return (
    <button type="button" onClick={() => onOpen(row.limit)} className="group grid w-full cursor-pointer gap-2.5 border-0 border-b border-line bg-transparent px-inset py-3.5 text-left text-fg transition-colors last:border-b-0 hover:bg-hover">
      <span className="flex items-baseline justify-between gap-4">
        <span className="min-w-0">
          <b className="block truncate text-ui font-medium">{row.label}</b>
          <small className="text-xs text-faint">{when(row)}</small>
        </span>
        <span className="flex shrink-0 items-center gap-3">
          <span className="text-ui tabular-nums">{measured ? <CountUp value={row.used} format={(v) => format(row, v)} /> : "—"}<span className="text-muted">{row.allowed ? ` / ${format(row, row.allowed)}` : ""}</span></span>
          <span className={cn("rounded-full px-2 py-0.5 text-2xs font-semibold whitespace-nowrap", CHIP[tone(row)])}>{status(row)}</span>
          <Icon name="chevronRight" size={14} className="text-faint transition-transform group-hover:translate-x-0.5" />
        </span>
      </span>
      {measured && row.allowed > 0 && <Bar row={row} />}
    </button>
  );
}

function Groups({ rows, onOpen }) {
  const groups = GROUPS.filter((name) => rows.some((row) => row.group === name));
  return (
    <div className="grid grid-cols-2 items-start gap-4 max-layout:grid-cols-1">
      {groups.map((name) => (
        <Card key={name} icon={ICONS[name]} title={name} description={GROUP_NOTE[name]} flush>
          {rows.filter((row) => row.group === name).map((row) => <Row key={row.limit} row={row} onOpen={onOpen} />)}
        </Card>
      ))}
    </div>
  );
}

/** A single resource, in full: a large ring beside the facts. */
function Detail({ row }) {
  const measured = row.used != null;
  const limited = row.allowed > 0;
  const left = measured && limited ? Math.max(0, row.allowed - row.used) : null;
  const facts = [
    ["Used", measured ? format(row, row.used) : "Not counted: this limit applies to each item"],
    ["Plan limit", limited ? format(row, row.allowed) : "No limit"],
    ...(left != null ? [["Remaining", format(row, left)]] : []),
    ["Period", when(row)],
    ["Group", row.group],
  ];
  return (
    <Card icon={ICONS[row.group]} title={row.label} description={GROUP_NOTE[row.group]}>
      <div className="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-10 py-2 max-tablet:grid-cols-1">
        <div className="flex flex-col items-center gap-3">
          <Ring row={row} size={168} stroke={11} />
          <span className={cn("rounded-full px-2.5 py-0.5 text-xs font-semibold", CHIP[tone(row)])}>{status(row)}</span>
        </div>
        <div>
          <div className="flex items-baseline gap-3">
            <b className="text-hero leading-none font-semibold tracking-[-0.04em] tabular-nums">{measured ? <CountUp value={row.used} format={(v) => format(row, v)} /> : limited ? format(row, row.allowed) : "No limit"}</b>
            {measured && limited && <span className="text-title text-muted">of {format(row, row.allowed)}</span>}
          </div>
          <dl className="m-0 mt-6 border-t border-line">
            {facts.map(([label, value]) => (
              <div key={label} className="flex justify-between gap-6 border-b border-line py-3">
                <dt className="text-ui text-muted">{label}</dt><dd className="m-0 text-right text-ui font-medium tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
          {!limited && <p className="m-0 mt-4 text-ui text-muted">This project has no plan limit for {row.label.toLowerCase()}. It is counted so you can see how it is used, and never capped.</p>}
        </div>
      </div>
    </Card>
  );
}

function Usage({ env }) {
  const plan = useApi(env ? envPath(env, "/plan-usage") : null, { interval: 60000 });
  const rows = plan.data?.data || [];
  const fromHash = () => { try { return window.location.hash.replace("#", "") || "overview"; } catch { return "overview"; } };
  const [section, setSection] = useState(fromHash);
  const open = (key) => { setSection(key); try { window.history.replaceState(null, "", `#${key}`); } catch { /* the page still works */ } };
  useEffect(() => { window.scrollTo?.(0, 0); }, [section]);
  const limited = rows.some((row) => row.allowed > 0);
  const near = rows.filter((row) => row.percent != null && row.percent >= 90);
  const current = rows.find((row) => row.limit === section);

  return (
    <Layout title="Usage">
      <PageHead
        title={current ? current.label : "Usage and plan"}
        description={current ? `${current.group} · ${when(current)}` : "What this project has used, against what its plan allows."}
        actions={<>
          {current && <Button size="sm" onClick={() => open("overview")}><Icon name="chevronLeft" size={13} />All usage</Button>}
          <Badge tone={limited ? "brand" : ""}>{limited ? "Plan limits on" : "No plan limits"}</Badge>
          <Button size="sm" onClick={plan.reload}><Icon name="refresh" size={13} />Refresh</Button>
        </>}
      />
      <Loading state={{ loading: plan.loading, error: plan.error, data: true }}>{() => (
        <div className="grid gap-4">
          {near.length > 0 && !current && (
            <Alert tone="error" role="alert">
              <b>{near.some((row) => row.percent >= 100) ? "A limit has been reached. " : "Close to a limit. "}</b>
              {near.map((row) => row.label).join(", ")}. Move to a larger plan to keep going.
            </Alert>
          )}
          {!limited && !current && <Alert tone="info">This project was created without a plan, so nothing here is capped. Usage is still counted so you can see how it is used.</Alert>}
          {current ? <Detail row={current} /> : <><Closest rows={rows} onOpen={open} /><Groups rows={rows} onOpen={open} /></>}
        </div>
      )}</Loading>
    </Layout>
  );
}

export default cloudOnly(Usage, { title: "Usage and plan", why: WHY.usage });
