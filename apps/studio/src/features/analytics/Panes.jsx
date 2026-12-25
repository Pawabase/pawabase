import { useEffect, useState } from "react";
import Chart from "@/shared/components/Chart";
import { Icon } from "@/shared/components/icons";
import { Button, Modal, Segmented, Select, Table } from "@/shared/components/ui";
import { useEngine } from "@/app/core/engine";
import { TOGETHER, tw, useTW } from "@/features/traffic/api";
import { Pane, SPAN } from "@/features/analytics/Pane";
import { bytes, cpu, Delta, Gauge, Heat, mb, ms, number, PARTS, percent, serviceName, Spark } from "@/features/analytics/shared";

const pc = (v) => `${v.toFixed(v > 0 && v < 1 ? 2 : 1)}%`;
/** What a pane can measure. ``from`` is where the numbers come from; ``sum`` says whether services add up (memory) or not (delay). */
export const METRICS = {
  requests: { label: "Requests", group: "Traffic", from: "traffic", field: "requests", fmt: number, total: "requests", worse: "down" },
  failed: { label: "Failed requests", group: "Traffic", from: "traffic", field: "server_errors", fmt: number, total: "server_errors" },
  failure_rate: { label: "Failure rate", group: "Traffic", from: "traffic", field: "rate", fmt: pc, total: "error_rate", scale: 100 },
  p50: { label: "Typical response time", group: "Traffic", from: "traffic", field: "p50_ms", fmt: ms, total: "p50_ms" },
  p95: { label: "Slowest 5% response time", group: "Traffic", from: "traffic", field: "p95_ms", fmt: ms, total: "p95_ms" },
  p99: { label: "Slowest 1% response time", group: "Traffic", from: "traffic", field: "p99_ms", fmt: ms, total: "p99_ms" },
  ingress: { label: "Ingress", group: "Data", from: "traffic", field: "bytes_in", fmt: bytes, total: "bytes_in", worse: "none" },
  egress: { label: "Egress", group: "Data", from: "traffic", field: "bytes_out", fmt: bytes, total: "bytes_out", worse: "none" },
  cpu: { label: "CPU", group: "Compute", from: "metric", field: "cpu_percent", fmt: cpu, sum: true },
  memory: { label: "Memory", group: "Compute", from: "metric", field: "memory_mb", fmt: mb, sum: true },
  lag: { label: "Event loop delay", group: "Compute", from: "metric", field: "loop_lag_ms", fmt: ms },
  tasks: { label: "Running tasks", group: "Compute", from: "metric", field: "tasks", fmt: number, sum: true },
  threads: { label: "Threads", group: "Compute", from: "metric", field: "threads", fmt: number, sum: true },
  files: { label: "Open files", group: "Compute", from: "metric", field: "open_files", fmt: number, sum: true },
  slow: { label: "Slow statements", group: "Database", from: "slow", field: "slow", fmt: number },
  statements: { label: "Statements run", group: "Database", from: "slow", field: "calls", fmt: number, worse: "none" },
};
export const TYPES = [
  ["stat", "Number", "One figure, how it moved and a trace of it.", "usage"],
  ["chart", "Chart", "A measure over time. Split it by service to compare.", "overview"],
  ["table", "Table", "Ranked rows: slowest statements, busiest routes, countries, keys.", "tables"],
  ["heat", "Heat map", "How busy every service was, moment by moment.", "layers"],
  ["capacity", "Capacity", "What each service holds against what it is allowed.", "database"],
  ["status", "Service status", "Which services are running and which have stopped.", "bolt"],
  ["note", "Note", "Your own words: a runbook line, a contact, a reminder.", "book"],
];
const DEFAULT_WIDTH = { stat: "third", chart: "half", table: "half", heat: "full", capacity: "half", status: "half", note: "half" };
export const SERVICE_CHOICES = [["", "Whole project"], ...PARTS];
const TABLES = [["slow", "Slowest database statements"], ["services", "Services"], ["route", "Busiest routes"], ["country", "Countries"], ["key", "API keys"], ["status", "Status codes"], ["agent", "Clients"]];
const ORDERS = [["requests", "Most requests"], ["errors", "Most failures"], ["bandwidth", "Most data"], ["slowest", "Slowest"]];
const LINES = ["var(--color-brand)", "var(--color-info)", "var(--color-warn)", "var(--color-ok)", "var(--color-danger)", "var(--color-faint)"];

export const blank = (type) => ({ id: Math.random().toString(36).slice(2, 9), type, title: "", width: DEFAULT_WIDTH[type], metric: type === "chart" ? "requests" : "requests", service: "", display: "area", split: false, table: "slow", order: "requests", text: "" });
const titleOf = (p) => p.title || (p.type === "note" ? "Note" : p.type === "heat" ? "Activity by service" : p.type === "capacity" ? "Capacity" : p.type === "status" ? "Service status" : p.type === "table" ? TABLES.find(([k]) => k === p.table)?.[1] : METRICS[p.metric]?.label) || "Pane";

/** The numbers behind a stat or a chart: one series (or one per service), the headline value, and how it moved. */
function useMetric(env, minutes, pane) {
  const m = METRICS[pane.metric] || METRICS.requests;
  const traffic = useTW(env, m.from === "traffic" ? "/v1/overview" : null, { minutes, service: pane.service });
  const series = useTW(env, m.from === "metric" ? "/v1/metrics" : null, { minutes, name: m.field, service: pane.service });
  const slow = useTW(env, m.from === "slow" ? "/v1/slow-queries" : null, { minutes, over: 100, limit: 1, service: pane.service });
  const src = m.from === "traffic" ? traffic : m.from === "metric" ? series : slow;
  const d = src.data;
  const out = { loading: src.loading && !d, error: src.error, data: [], lines: [{ key: "v", label: m.label, color: LINES[0] }], total: null, delta: null, step: 60, m };
  if (!d) return out;
  if (m.from === "traffic") {
    out.data = d.series.map((p) => ({ t: p.t, v: m.field === "rate" ? (p.requests ? (p.server_errors / p.requests) * 100 : 0) : p[m.field] }));
    out.step = d.step_seconds; out.total = d.totals[m.total] * (m.scale || 1); out.delta = d.change[m.total];
  } else if (m.from === "metric") {
    out.step = d.step_seconds;
    const times = new Map();
    for (const line of d.lines) for (const p of line.points) { const row = times.get(p.t) || { t: p.t, v: 0 }; row[line.source] = p.avg; row.v = m.sum ? row.v + p.avg : Math.max(row.v, p.avg); times.set(p.t, row); }
    out.data = [...times.values()].sort((a, b) => (a.t < b.t ? -1 : 1));
    if (pane.split && pane.type === "chart") out.lines = d.lines.map((l, i) => ({ key: l.source, label: serviceName(l.source), color: LINES[i % LINES.length] }));
    out.total = out.data.length ? out.data[out.data.length - 1].v : null;
  } else {
    out.data = d.series.map((p) => ({ t: p.t, v: p[m.field] }));
    out.step = d.series.length > 1 ? (new Date(d.series[1].t) - new Date(d.series[0].t)) / 1000 : 60;
    out.total = m.field === "slow" ? d.data.length : d.total_queries;
  }
  return out;
}

function Stat({ env, minutes, pane }) {
  const r = useMetric(env, minutes, pane);
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-end justify-between gap-3">
        <span className="text-display leading-none font-semibold tracking-[-0.03em]">{r.total == null ? "–" : r.m.fmt(r.total)}</span>
        <Delta value={r.delta} worse={r.m.worse || "up"} />
      </div>
      <Spark values={r.data.map((p) => p.v || 0)} height={44} />
    </div>
  );
}

function ChartPane({ env, minutes, pane }) {
  const r = useMetric(env, minutes, pane);
  if (r.error && !r.data.length) return <p className="m-0 py-8 text-center text-ui text-muted">Could not load this.</p>;
  const type = pane.display === "bars" ? "bar" : pane.display === "line" ? "line" : "area";
  return <Chart data={r.data} series={r.lines.map((l) => ({ ...l, type }))} stepSeconds={r.step} format={r.m.fmt} height={190} bare />;
}

function TablePane({ env, minutes, pane }) {
  const slow = useTW(env, pane.table === "slow" ? "/v1/slow-queries" : null, { minutes, over: 50, limit: 8, service: pane.service });
  const services = useTW(env, pane.table === "services" ? "/v1/overview" : null, { minutes });
  const dim = useTW(env, !["slow", "services"].includes(pane.table) ? "/v1/breakdown" : null, { minutes, by: pane.table, order: pane.order, limit: 8 });
  if (pane.table === "slow") return <Table rows={slow.data?.data || []} empty="Nothing this slow in this period." columns={[{ label: "Statement", render: (r) => <span className="block max-w-[260px] truncate font-mono text-ui-sm">{r.sql}</span> }, { label: "Slow runs", align: "right", render: (r) => number(r.calls) }, { label: "Average", align: "right", render: (r) => ms(r.avg_ms) }, { label: "Longest", align: "right", render: (r) => ms(r.max_ms) }]} />;
  if (pane.table === "services") return <Table rows={(services.data?.by_service || []).filter((s) => PARTS.some(([k]) => k === s.service) && !off.includes(s.service))} columns={[{ label: "Service", render: (r) => serviceName(r.service) }, { label: "Requests", align: "right", render: (r) => number(r.requests) }, { label: "Failed", align: "right", render: (r) => percent(r.error_rate) }, { label: "Slowest 5%", align: "right", render: (r) => ms(r.p95_ms) }, { label: "Egress", align: "right", render: (r) => bytes(r.bytes_out) }]} />;
  return <Table rows={dim.data?.data || []} columns={[{ label: TABLES.find(([k]) => k === pane.table)?.[1], render: (r) => <span className="block max-w-[240px] truncate">{r.name}</span> }, { label: "Requests", align: "right", render: (r) => number(r.n) }, { label: "Failed", align: "right", render: (r) => percent(r.error_rate) }, { label: "Slowest 5%", align: "right", render: (r) => ms(r.p95_ms) }, { label: "Egress", align: "right", render: (r) => bytes(r.bytes_out) }]} />;
}

export function useServiceSeries(env, minutes) {
  const [rows, setRows] = useState(null);
  useEffect(() => {
    if (!env) return undefined;
    let alive = true;
    const load = async () => {
      const all = await Promise.all(PARTS.map(([key]) => tw(env, "/v1/overview", { params: { minutes, service: key } }).catch(() => null)));
      if (alive) setRows(PARTS.map(([key, label], i) => ({ key, label, total: all[i]?.totals, cells: (all[i]?.series || []).map((p) => ({ n: p.requests, e: p.server_errors })) })));
    };
    load();
    const timer = setInterval(load, 15000);
    return () => { alive = false; clearInterval(timer); };
  }, [env, minutes]);
  return rows;
}

export function useServices(env, minutes) {
  const compute = useTW(env, "/v1/compute", { minutes });
  const { off } = useEngine(); // a part turned off a moment ago has not "stopped": it is not one of the project's services
  const all = compute.data?.services || [];
  const services = all.filter((s) => PARTS.some(([k]) => k === s.service)), together = all.find((s) => s.service === TOGETHER && s.reporting);
  return { ...compute, services, holders: together ? [together] : services }; // holders: what memory and CPU are counted for
}

export function CapacityBody({ services }) {
  if (!services.length) return <p className="m-0 text-ui text-muted">Appears within a minute of the services starting.</p>;
  return (
    <div className="flex flex-col gap-4">
      {services.map((s) => {
        const used = s.latest.memory_container_mb || s.latest.memory_mb || 0;
        return <Gauge key={s.service} label={serviceName(s.service)} used={used} total={s.latest.memory_limit_mb || 0} text={`${mb(used)}${s.latest.memory_limit_mb ? ` of ${mb(s.latest.memory_limit_mb)}` : ""} · CPU ${cpu(s.latest.cpu_percent)}`} />;
      })}
    </div>
  );
}

function StatusBody({ services, loading }) {
  return (
    <ul className="m-0 flex list-none flex-col p-0">
      {PARTS.map(([key, label]) => {
        const s = services.find((x) => x.service === key);
        return (
          <li key={key} className="flex items-center justify-between gap-3 border-b border-line py-2.5 text-ui last:border-b-0">
            <span className="flex items-center gap-2.5"><span className={`size-2 rounded-full ${loading ? "bg-faint" : s?.reporting ? "bg-ok" : "bg-danger"}`} />{label}</span>
            <span className="text-ui-sm text-muted">{loading ? "" : s?.reporting ? "Running" : "Not reporting"}</span>
          </li>
        );
      })}
    </ul>
  );
}

/** One pane of a dashboard, in its frame. While arranging, the header carries move, edit and remove. */
export function PaneView({ env, minutes, pane, arranging, first, last, onMove, onEdit, onRemove }) {
  const compute = useServices(env, minutes);
  const heat = useServiceSeries(pane.type === "heat" ? env : null, minutes);
  const actions = arranging && (
    <>
      <button type="button" aria-label="Move earlier" disabled={first} onClick={() => onMove(-1)} className="grid size-7 cursor-pointer place-items-center rounded-control border-0 bg-transparent text-muted hover:bg-sunken hover:text-fg disabled:opacity-30"><Icon name="chevronLeft" size={14} /></button>
      <button type="button" aria-label="Move later" disabled={last} onClick={() => onMove(1)} className="grid size-7 cursor-pointer place-items-center rounded-control border-0 bg-transparent text-muted hover:bg-sunken hover:text-fg disabled:opacity-30"><Icon name="chevronRight" size={14} /></button>
      <button type="button" aria-label="Edit pane" onClick={onEdit} className="grid size-7 cursor-pointer place-items-center rounded-control border-0 bg-transparent text-muted hover:bg-sunken hover:text-fg"><Icon name="settings" size={14} /></button>
      <button type="button" aria-label="Remove pane" onClick={onRemove} className="grid size-7 cursor-pointer place-items-center rounded-control border-0 bg-transparent text-muted hover:bg-sunken hover:text-danger"><Icon name="trash" size={14} /></button>
    </>
  );
  const note = pane.service ? serviceName(pane.service) : undefined;
  const flush = pane.type === "table";
  return (
    <Pane className={SPAN[pane.width] || SPAN.half} title={titleOf(pane)} description={pane.type === "note" ? undefined : note} actions={actions} flush={flush}>
      {pane.type === "stat" && <Stat env={env} minutes={minutes} pane={pane} />}
      {pane.type === "chart" && <ChartPane env={env} minutes={minutes} pane={pane} />}
      {pane.type === "table" && <TablePane env={env} minutes={minutes} pane={pane} />}
      {pane.type === "heat" && (heat ? <Heat rows={heat} /> : <p className="m-0 text-ui text-muted">Loading…</p>)}
      {pane.type === "capacity" && <CapacityBody services={compute.holders} />}
      {pane.type === "status" && <StatusBody services={compute.services} loading={compute.loading} />}
      {pane.type === "note" && <p className="m-0 text-ui whitespace-pre-wrap">{pane.text || "Empty note. Edit it to add text."}</p>}
    </Pane>
  );
}

const input = "h-control w-full rounded-control border border-field-line bg-field px-3 text-ui";
function Row({ label, children }) {
  return <label className="flex min-w-0 flex-col gap-1.5 text-ui-sm font-medium-plus text-fg"><span>{label}</span>{children}</label>;
}
const optionsOf = (rows) => rows.map(([v, l]) => <option key={v} value={v}>{l}</option>);
const groups = () => [...new Set(Object.values(METRICS).map((m) => m.group))];

/** Add a pane: first choose its kind, then say what goes in it. Editing skips the first step. */
export function PaneEditor({ initial, onSave, onClose }) {
  const [pane, setPane] = useState(initial);
  const [step, setStep] = useState(initial ? 2 : 1);
  const set = (patch) => setPane((p) => ({ ...p, ...patch }));
  if (step === 1) {
    return (
      <Modal title="Add a pane" size="large" onClose={onClose}>
        <p className="m-0 mb-4 text-ui text-muted">What should it show?</p>
        <div className="grid gap-3 md:grid-cols-2">
          {TYPES.map(([key, name, about, icon]) => (
            <button key={key} type="button" onClick={() => { setPane(blank(key)); setStep(2); }} className="flex cursor-pointer items-start gap-3 rounded-card border border-line bg-surface p-4 text-left hover:border-fg/40 hover:bg-sunken">
              <span className="grid size-9 shrink-0 place-items-center rounded-control border border-line bg-canvas text-muted"><Icon name={icon} size={18} /></span>
              <span className="flex flex-col gap-0.5"><span className="text-ui font-semibold">{name}</span><span className="text-ui-sm text-muted">{about}</span></span>
            </button>
          ))}
        </div>
      </Modal>
    );
  }
  const type = pane.type;
  const typeName = TYPES.find(([k]) => k === type)?.[1];
  const metricTypes = type === "stat" || type === "chart";
  return (
    <Modal title={`${initial ? "Edit" : "New"} ${typeName.toLowerCase()}`} onClose={onClose} footer={<>{!initial && <Button onClick={() => setStep(1)}>Back</Button>}<Button variant="primary" onClick={() => onSave(pane)}>{initial ? "Save" : "Add pane"}</Button></>}>
      <div className="flex flex-col gap-4">
        <Row label="Title"><input className={input} value={pane.title} placeholder={titleOf({ ...pane, title: "" })} onChange={(e) => set({ title: e.target.value })} /></Row>
        {metricTypes && (
          <Row label="Measure">
            <Select value={pane.metric} onChange={(e) => set({ metric: e.target.value })}>
              {groups().map((g) => <optgroup key={g} label={g}>{Object.entries(METRICS).filter(([, m]) => m.group === g).map(([k, m]) => <option key={k} value={k}>{m.label}</option>)}</optgroup>)}
            </Select>
          </Row>
        )}
        {type === "table" && (
          <>
            <Row label="Rows"><Select value={pane.table} onChange={(e) => set({ table: e.target.value })}>{optionsOf(TABLES)}</Select></Row>
            {!["slow", "services"].includes(pane.table) && <Row label="Ranked by"><Select value={pane.order} onChange={(e) => set({ order: e.target.value })}>{optionsOf(ORDERS)}</Select></Row>}
          </>
        )}
        {(metricTypes || (type === "table" && pane.table === "slow")) && <Row label="Service"><Select value={pane.service} onChange={(e) => set({ service: e.target.value })}>{optionsOf(SERVICE_CHOICES)}</Select></Row>}
        {type === "chart" && (
          <>
            <Row label="Drawn as"><Segmented options={[["area", "Area"], ["line", "Line"], ["bars", "Bars"]]} value={pane.display} onChange={(display) => set({ display })} /></Row>
            {METRICS[pane.metric].from === "metric" && !pane.service && (
              <label className="flex cursor-pointer items-center gap-2 text-ui"><input type="checkbox" checked={pane.split} onChange={(e) => set({ split: e.target.checked })} />One line per service</label>
            )}
          </>
        )}
        {type === "note" && <Row label="Text"><textarea className={`${input} h-28 py-2`} value={pane.text} onChange={(e) => set({ text: e.target.value })} /></Row>}
        <Row label="Width"><Segmented options={[["third", "Third"], ["half", "Half"], ["wide", "Two thirds"], ["full", "Full"]]} value={pane.width} onChange={(width) => set({ width })} /></Row>
      </div>
    </Modal>
  );
}
