import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Icon } from "@/shared/dashboard/icons";
import { Alert, Badge, Button, Card, cn, CopyText, Dialog, DotProgress, Empty, EmptyState, Field, Figure, Figures, Page, PageHead, Segmented, Select, Switch, Table, Tabs, when } from "@/shared/dashboard/ui";
import Chart from "@/shared/components/Chart";
import { fn, prices, who } from "@/app/cloud/pawabase";
import { Q, useDo } from "@/app/core/query";
import { isManager } from "@/shared/lib/format";
import { naira } from "@/shared/lib/money";

// Compute: a dedicated project's database servers. Usage over time, live database details, resizing, read replicas and
// the autoscaling watcher, one project at a time.

const TABS = [
  { value: "overview", label: "Overview" },
  { value: "usage", label: "Usage" },
  { value: "scaling", label: "Scaling" },
  { value: "storage", label: "Storage" },
  { value: "replicas", label: "Read replicas" },
  { value: "database", label: "Database" },
  { value: "activity", label: "Activity" },
];
const C = { cpu: "var(--color-brand)", memory: "var(--color-info)", disk: "var(--color-warn)", out: "var(--color-brand)", in: "var(--color-info)", db: "var(--color-ok)" };

export const bytes = (n) => {
  if (n == null) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = Number(n), i = 0;
  while (Math.abs(v) >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
  return `${v >= 100 || i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
};
const pct = (v) => (v == null ? "—" : `${Number(v).toFixed(v >= 10 ? 0 : 1)}%`);
const rate = (v) => `${bytes(v)}/s`;
const level = (v, warn = 70, bad = 90) => (v == null ? undefined : v >= bad ? "bad" : v >= warn ? "warn" : undefined);
const cap = (t) => (t ? t[0].toUpperCase() + t.slice(1) : t);
const Quiet = ({ children }) => <p className="px-5 py-8 text-center text-ui text-muted">{children}</p>;
const sizeText = (s) => (s ? `${s.name} · ${s.vcpus} vCPU · ${s.memory_gb} GB` : "—");
/** What a size costs an hour and a month (kobo from the overview's price list), as text. */
const priceOf = (d, code) => {
  const hour = d.limits?.prices?.hour?.[code];
  return hour == null ? "" : `${naira(hour)}/hr · ${naira(hour * (d.limits.prices.hours_per_month || 730))}/mo`;
};
/** The difference a change makes to the month: "+₦17,520 a month". */
const delta = (kobo) => (kobo === 0 ? "no change" : `${kobo > 0 ? "+" : "−"}${naira(Math.abs(kobo))} a month`);

/** One chart's rows from several series that share their times: [{ t, a, b }]. */
function rows(series, keys) {
  const at = new Map();
  keys.forEach((key) => (series?.[key] || []).forEach((p) => { const r = at.get(p.at) || { t: p.at }; r[key] = p.value; at.set(p.at, r); }));
  return [...at.values()].sort((a, b) => (a.t < b.t ? -1 : 1));
}

function Running({ op }) {
  if (!op || op.state === "done" || op.state === "failed") return null;
  const what = op.kind === "resize" ? `Resizing: ${op.from} → ${op.to}` : `Adding ${op.size_gb} GB of storage`;
  const step = { requested: "Asking Nobus", resizing: "Moving to the new size", confirming: "Confirming", starting: "Starting services again",
    creating: "Making the volume", attaching: "Attaching it to the server", pooling: "The server is taking it into its data pool" }[op.state] || op.state;
  return (
    <Alert tone="info">
      <div className="flex flex-col gap-2">
        <span><b>{what}</b> · {step}{op.by === "autoscaling" ? " · started by autoscaling" : ""}{op.reason ? ` (${op.reason})` : ""}</span>
        <DotProgress active className="w-full" />
      </div>
    </Alert>
  );
}

function StateBadge({ server }) {
  if (server.status === "ready") return <Badge tone="ok" dot>Running</Badge>;
  if (server.status === "failed") return <Badge tone="danger" dot>Failed</Badge>;
  if (server.status === "deleting") return <Badge dot>Removing</Badge>;
  if (server.status === "suspended") return <Badge tone="warn" dot>Suspended: unpaid</Badge>;
  return <Badge tone="info" dot pulse>{server.stage}</Badge>;
}

/** One dedicated project's compute, in tabs: Studio's Compute page. */
export function ProjectCompute({ project, initialTab = "overview" }) {
  const org = "studio";
  const [tab, onTab] = useState(TABS.some((t) => t.value === initialTab) ? initialTab : "overview");
  const [adding, setAdding] = useState(false);
  useEffect(() => {  // the tab is in the address, so a reload or a shared link opens it
    try { const url = new URL(window.location.href); url.searchParams.set("tab", tab); window.history.replaceState(window.history.state, "", url); } catch { /* no address to keep */ }
  }, [tab]);
  const view = useQuery({
    queryKey: [org, "compute", project],
    queryFn: () => fn("compute.overview", { project }),
    refetchInterval: (q) => {
      const d = q.state.data;
      const busy = d && [d.primary, ...(d.replicas || [])].some((s) => (s.operation && !["done", "failed"].includes(s.operation.state)) || s.status === "provisioning" || s.status === "deleting");
      return busy ? 4000 : 20000;
    },
  });
  if (view.error?.code === "not_dedicated") {
    return <EmptyState title="No server to manage here" docs={false}>This project runs on your own computer. Size, scaling and read replicas appear once it runs on a Pawabase server.</EmptyState>;
  }
  return (
    <Q query={view}>
      {(d) => (
        <div className="flex flex-col gap-section">
          <Header d={d} onResize={() => onTab("scaling")} onAdd={() => setAdding(true)} />
          <Running op={d.primary.operation} />
          {d.replicas.map((r) => <Running key={r.id} op={r.operation} />)}
          <Tabs tabs={TABS.map((t) => (t.value === "replicas" ? { ...t, count: d.replicas.length } : t))} value={tab} onChange={onTab} />
          {tab === "overview" && <Overview org={org} project={project} d={d} onAdd={() => setAdding(true)} />}
          {tab === "usage" && <Usage project={project} d={d} />}
          {tab === "scaling" && <Scaling org={org} project={project} d={d} onTab={onTab} />}
          {tab === "storage" && <Storage org={org} project={project} d={d} />}
          {tab === "replicas" && <Replicas org={org} project={project} d={d} onAdd={() => setAdding(true)} />}
          {tab === "database" && <Database project={project} />}
          {tab === "activity" && <History d={d} />}
          {adding && <AddReplica org={org} project={project} d={d} onClose={() => setAdding(false)} />}
        </div>
      )}
    </Q>
  );
}

function Header({ d, onResize, onAdd }) {
  const p = d.primary;
  const manager = isManager(who()?.role);
  const full = d.replicas.length >= d.limits.max_replicas;
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-4">
        <div className="flex min-w-0 flex-1 items-center gap-3.5">
          <span className="grid size-10 shrink-0 place-items-center rounded-card bg-sunken text-muted"><Icon name="database" size={18} /></span>
          <div className="min-w-0">
            <div className="flex items-center gap-2"><b className="text-title font-semibold tracking-[-0.01em]">{p.size.name} server</b><StateBadge server={p} /></div>
            <span className="text-ui-sm text-muted tabular-nums">{p.size.vcpus} vCPU · {p.size.memory_gb} GB memory · {p.disk_gb} GB disk · {d.region.name} · {d.replicas.length} read replica{d.replicas.length === 1 ? "" : "s"}{d.policy.enabled ? " · Autoscaling on" : ""}</span>
          </div>
        </div>
        {manager && (
          <div className="flex shrink-0 items-center gap-2">
            <Button onClick={onResize}>Resize</Button>
            <Button variant="primary" disabled={full || p.status !== "ready"} onClick={onAdd}><Icon name="plus" />Add read replica</Button>
          </div>
        )}
      </div>
    </Card>
  );
}

/**
 * The project's servers as a map: the primary, the read replicas it streams to (each with how far behind it is), and a dashed place
 * for the next replica. A shared project shows the same map with the replica place locked behind a dedicated server.
 */
function ServerMap({ primary, replicas = [], lag = {}, add }) {
  const Node = ({ title, badge, lines }) => (
    <div className="flex min-w-[200px] flex-1 flex-col gap-1 rounded-lg border border-line bg-surface px-4 py-3.5">
      <span className="flex items-center justify-between gap-2"><b className="text-ui font-medium-plus">{title}</b>{badge}</span>
      {lines.filter(Boolean).map((l, i) => <span key={i} className={cn("text-ui-sm tabular-nums", i ? "text-faint" : "text-muted")}>{l}</span>)}
    </div>
  );
  const Link = ({ label, live }) => (
    <span className="flex w-[110px] shrink-0 flex-col items-center gap-1 max-tablet:hidden">
      <span className="text-caption text-faint tabular-nums">{label}</span>
      <span className={cn("h-px w-full bg-[linear-gradient(90deg,var(--color-line-strong)_50%,transparent_50%)] bg-size-[8px_1px]", live && "animate-scan")} />
    </span>
  );
  return (
    <div className="flex items-stretch gap-3 max-tablet:flex-col">
      <div className="flex w-[240px] shrink-0 max-tablet:w-full"><Node {...primary} /></div>
      <div className="flex min-w-0 flex-1 flex-col gap-3">
        {replicas.map((r, i) => (
          <div key={r.id} className="flex items-center gap-3">
            <Link label={lag[r.id] ? `${lag[r.id].lag_seconds}s behind` : r.status === "ready" ? "streaming" : "copying"} live={r.status === "ready"} />
            <Node title={`Read replica ${i + 1}`} badge={<StateBadge server={r} />} lines={[sizeText(r.size), r.health?.cpu_percent != null ? `CPU ${pct(r.health.cpu_percent)} · memory ${pct(r.health.memory_percent)}` : "reads only"]} />
          </div>
        ))}
        {add && (
          <div className="flex items-center gap-3">
            <Link label={add.locked ? "" : "reads only"} />
            <button type="button" onClick={add.onClick} disabled={add.disabled}
              className="flex min-w-[200px] flex-1 cursor-pointer items-center gap-3 rounded-lg border border-dashed border-line-strong px-4 py-3.5 text-left transition-colors hover:border-brand hover:bg-brand/5 disabled:cursor-not-allowed disabled:opacity-60">
              <span className="grid size-8 shrink-0 place-items-center rounded-full bg-sunken text-muted"><Icon name={add.locked ? "secrets" : "plus"} size={15} /></span>
              <span className="flex min-w-0 flex-col"><b className="text-ui font-medium-plus">{add.title}</b><span className="text-ui-sm text-muted">{add.hint}</span></span>
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

function AddReplica({ org, project, d, onClose }) {
  const [size, setSize] = useState(d.primary.size.code);
  const add = useDo(() => fn("compute.replicas.add", { project, size }), { success: "Adding a read replica: it copies the database in a few minutes", invalidate: [[org, "compute", project]], then: onClose });
  return (
    <Dialog title="Add a read replica" subtitle={`A read-only copy of the database in ${d.region.name}`} icon="layers" width="lg" onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={add.isPending} onClick={() => add.mutate()}>Add replica</Button></>}>
      <div className="flex flex-col gap-4">
        <p className="text-ui text-muted">The new server copies the database, then follows the primary as it changes. Point reporting, analytics and other reads at it. The primary keeps running.</p>
        <SizeGrid sizes={d.sizes} value={size} onChange={setSize} price={(code) => priceOf(d, code)} />
        <p className="text-ui"><b>{priceOf(d, size)}</b> <span className="text-muted">while it runs, by the hour.{d.primary.storage.added_gb ? ` Same added storage as the primary (${d.primary.storage.added_gb} GB).` : ""}</span></p>
      </div>
    </Dialog>
  );
}

/** Sizes as selectable tiles, the way a provider's console shows instance types. */
function SizeGrid({ sizes, value, onChange, price }) {
  return (
    <div role="radiogroup" className="grid grid-cols-3 gap-2 max-tablet:grid-cols-2">
      {sizes.map((z) => (
        <button key={z.code} type="button" role="radio" aria-checked={z.code === value} onClick={() => onChange(z.code)}
          className={cn("flex cursor-pointer flex-col gap-0.5 rounded-card border px-3 py-2.5 text-left transition-colors",
            z.code === value ? "border-brand bg-brand/5 ring-1 ring-brand" : "border-line hover:border-line-strong")}>
          <b className="text-ui font-medium-plus">{z.name ?? z.label}</b>
          <span className="text-ui-sm text-muted tabular-nums">{z.vcpus ?? z.cpu} vCPU · {z.memory_gb} GB</span>
          {price && <span className="text-caption text-faint tabular-nums">{price(z.code)}</span>}
        </button>
      ))}
    </div>
  );
}

// ── overview ───────────────────────────────────────────────────────────

function Overview({ org, project, d, onAdd }) {
  const h = d.primary.health || {};
  const manager = isManager(who()?.role);
  const repl = useQuery({ queryKey: [org, "compute", project, "database"], queryFn: () => fn("compute.database", { project }), enabled: d.replicas.length > 0 && d.primary.status === "ready", refetchInterval: 30000 });
  const lag = Object.fromEntries((repl.data?.replication || []).map((r) => [r.replica, r]));
  const full = d.replicas.length >= d.limits.max_replicas;
  const usage = useQuery({ queryKey: [org, "compute", project, "usage", d.primary.id, "1h"], queryFn: () => fn("compute.usage", { project, range: "1h" }), refetchInterval: 60000 });
  return (
    <>
      <Card flush>
        <Figures>
          <Figure label="CPU" value={pct(h.cpu_percent)} tone={level(h.cpu_percent, 70, 90)} sub={`${d.primary.size.vcpus} vCPU`} />
          <Figure label="Memory" value={pct(h.memory_percent)} tone={level(h.memory_percent, 80, 92)} sub={`${d.primary.size.memory_gb} GB`} />
          <Figure label="Disk" value={pct(h.data_disk_percent)} tone={level(h.data_disk_percent, 75, 90)} sub={`of ${d.primary.disk_gb} GB`} />
          <Figure label="Database" value={bytes(h.database_bytes)} sub={h.database_connections != null ? `${h.database_connections} connections` : "connections —"} />
        </Figures>
      </Card>
      <div className="grid grid-cols-2 gap-section max-tablet:grid-cols-1">
        <Card icon="usage" title="CPU and memory" description="The last hour">
          <div style={{ height: 220 }}>
            <Q query={usage}>{(u) => <Chart height="fill" stepSeconds={u.step_seconds} data={rows(u.series, ["cpu_percent", "memory_percent"])} format={pct}
              series={[{ key: "cpu_percent", label: "CPU", color: C.cpu, type: "area" }, { key: "memory_percent", label: "Memory", color: C.memory, type: "line" }]} empty="No readings yet: the first arrive a minute after the server is ready." />}</Q>
          </div>
        </Card>
        <Card icon="networking" title="Network" description="The last hour">
          <div style={{ height: 220 }}>
            <Q query={usage}>{(u) => <Chart height="fill" stepSeconds={u.step_seconds} data={rows(u.series, ["network_out", "network_in"])} format={rate}
              series={[{ key: "network_out", label: "Out", color: C.out, type: "area" }, { key: "network_in", label: "In", color: C.in, type: "line" }]} empty="No readings yet." />}</Q>
          </div>
        </Card>
      </div>
      <Card icon="layers" title="Servers" description="The primary takes reads and writes. Read replicas follow it and take reads only.">
        <ServerMap
          primary={{ title: "Primary", badge: <StateBadge server={d.primary} />, lines: [sizeText(d.primary.size), `CPU ${pct(h.cpu_percent)} · memory ${pct(h.memory_percent)}`] }}
          replicas={d.replicas} lag={lag}
          add={manager && !full ? { title: "Add read replica", hint: "Take reporting and other reads off the primary", onClick: onAdd, disabled: d.primary.status !== "ready" } : null} />
      </Card>
    </>
  );
}

// ── usage ──────────────────────────────────────────────────────────────

function Usage({ project, d }) {
  const [range, setRange] = useState("24h");
  const [server, setServer] = useState(d.primary.id);
  const org = "studio";
  const usage = useQuery({ queryKey: [org, "compute", project, "usage", server, range], queryFn: () => fn("compute.usage", { project, server, range }), refetchInterval: 60000 });
  const all = [d.primary, ...d.replicas];
  const charts = [
    ["CPU and memory", "usage", ["cpu_percent", "memory_percent"], pct, [["cpu_percent", "CPU", C.cpu, "area"], ["memory_percent", "Memory", C.memory, "line"]]],
    ["Disk used", "storage", ["disk_percent"], pct, [["disk_percent", "Disk", C.disk, "area"]]],
    ["Load (1 minute)", "pulse", ["load"], (v) => (v == null ? "—" : Number(v).toFixed(2)), [["load", "Load", C.cpu, "line"]]],
    ["Network", "networking", ["network_out", "network_in"], rate, [["network_out", "Out", C.out, "area"], ["network_in", "In", C.in, "line"]]],
    ["Disk reads and writes", "storage", ["disk_write", "disk_read"], rate, [["disk_write", "Written", C.out, "area"], ["disk_read", "Read", C.in, "line"]]],
    ["Database size", "database", ["database_bytes"], bytes, [["database_bytes", "Database", C.db, "area"]]],
    ["Database connections", "database", ["connections"], (v) => (v == null ? "—" : Number.isInteger(v) ? String(v) : v.toFixed(1)), [["connections", "Connections", C.memory, "line"]]],
  ];
  return (
    <>
      <div className="flex flex-wrap items-center gap-2.5">
        <Segmented options={[["1h", "1 hour"], ["24h", "24 hours"], ["7d", "7 days"]]} value={range} onChange={setRange} />
        {all.length > 1 && (
          <Select value={server} onChange={(e) => setServer(e.target.value)} aria-label="Server" className="w-[220px]">
            {all.map((s, i) => <option key={s.id} value={s.id}>{s.role === "primary" ? "Primary" : `Read replica ${i}`}</option>)}
          </Select>
        )}
        <span className="text-ui-sm text-faint">Read from the server every minute; kept for 7 days.</span>
      </div>
      <Q query={usage}>
        {(u) => (
          <div className="grid grid-cols-2 gap-section max-tablet:grid-cols-1">
            {charts.map(([title, icon, keys, format, series]) => (
              <Card key={title} icon={icon} title={title}
                actions={<span className="flex items-baseline gap-3">{series.map(([key, label, color]) => {
                  const last = (u.series[key] || []).at(-1);
                  return <span key={key} className="flex items-baseline gap-1.5 text-ui-sm text-muted">{series.length > 1 && <i className="inline-block size-2 rounded-full" style={{ background: color }} />}{series.length > 1 && label}<b className="text-ui font-semibold text-fg tabular-nums">{last ? format(last.value) : "—"}</b></span>;
                })}</span>}>
                <div style={{ height: 200 }}>
                  <Chart height="fill" stepSeconds={u.step_seconds} data={rows(u.series, keys)} format={format}
                    series={series.map(([key, label, color, type]) => ({ key, label, color, type }))} empty="No readings in this range." />
                </div>
              </Card>
            ))}
          </div>
        )}
      </Q>
    </>
  );
}

// ── scaling ────────────────────────────────────────────────────────────

function NumberField({ label, value, onChange, suffix, min, max, hint }) {
  return (
    <Field label={label} hint={hint}>
      <span className="flex items-center gap-2">
        <input type="number" min={min} max={max} value={value ?? ""} onChange={(e) => onChange(e.target.value === "" ? "" : Number(e.target.value))}
          className="h-9 w-24 rounded-control border border-line bg-surface px-2.5 text-ui tabular-nums outline-none focus:border-fg/50" />
        {suffix && <span className="text-ui-sm text-muted">{suffix}</span>}
      </span>
    </Field>
  );
}

/** Every size, smallest to largest: where the server is, and the range autoscaling may move it within. */
function SizeLadder({ sizes, current, min, max, on }) {
  const at = (code) => sizes.findIndex((z) => z.code === code);
  const low = at(min), high = at(max);
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-end gap-1 overflow-x-auto pb-1">
        {sizes.map((z, i) => {
          const inside = on && i >= low && i <= high;
          const now = z.code === current;
          return (
            <div key={z.code} className="flex min-w-[68px] flex-1 flex-col items-center gap-1.5">
              <span className={cn("text-caption", now ? "font-semibold text-fg" : "text-faint")}>{now ? "now" : "\u00a0"}</span>
              <span className={cn("w-full rounded-chip border transition-colors", now ? "border-fg bg-fg/10" : inside ? "border-brand-line bg-brand-soft" : "border-line bg-sunken/60")}
                style={{ height: 14 + Math.round(Math.log2(z.memory_gb) * 9) }} />
              <span className={cn("text-caption font-medium-plus", inside || now ? "text-fg" : "text-faint")}>{z.name}</span>
              <span className="text-2xs leading-none text-faint tabular-nums">{z.vcpus}·{z.memory_gb}G</span>
            </div>
          );
        })}
      </div>
      <span className="text-ui-sm text-muted">{on ? <>Autoscaling may move the server between <b className="text-fg">{sizes[low]?.name}</b> and <b className="text-fg">{sizes[high]?.name}</b>.</> : "Autoscaling is off: the server stays at its size."}</span>
    </div>
  );
}

function Scaling({ org, project, d, onTab }) {
  const manager = isManager(who()?.role);
  const p = d.primary;
  const busy = p.operation && !["done", "failed"].includes(p.operation.state);
  const [size, setSize] = useState(p.size.code);
  const [confirm, setConfirm] = useState(null);
  const [policy, setPolicy] = useState(d.policy);
  useEffect(() => setPolicy(d.policy), [d.policy]);
  const refresh = [[org, "compute", project]];
  const resize = useDo(() => fn("compute.resize", { project, size }), { success: "Resizing: the server restarts on its new size in a minute or two", invalidate: refresh, then: () => setConfirm(null) });
  const save = useDo(() => fn("compute.policy", { project, policy }), { success: "Autoscaling saved", invalidate: refresh });
  const set = (key) => (value) => setPolicy((was) => ({ ...was, [key]: value }));
  const changed = JSON.stringify(policy) !== JSON.stringify(d.policy);
  const chosen = d.sizes.find((z) => z.code === size);
  const sizes = d.sizes;
  return (
    <>
      <div className="grid grid-cols-2 gap-section max-tablet:grid-cols-1">
        <Card icon="bolt" title="Server size" description="Move the server to more (or fewer) CPUs and memory. It restarts on the new size: a minute or two without the database. Its address, disk and data stay.">
          <div className="flex flex-col gap-3">
            <Field label="Size">
              <Select value={size} onChange={(e) => setSize(e.target.value)} aria-label="Size" disabled={!manager || busy}>
                {sizes.map((z) => <option key={z.code} value={z.code}>{`${z.name} · ${z.vcpus} vCPU · ${z.memory_gb} GB · ${priceOf(d, z.code)}`}{z.code === p.size.code ? " (now)" : ""}</option>)}
              </Select>
            </Field>
            {chosen && chosen.code !== p.size.code && (
              <div className="grid grid-cols-2 gap-2 text-ui">
                {[["CPUs", p.size.vcpus, chosen.vcpus, ""], ["Memory", p.size.memory_gb, chosen.memory_gb, " GB"], ["Cost", null, null, ""]].map(([label, from, to, unit]) => label === "Cost" ? (
                  <span key={label} className="col-span-2 flex flex-col rounded-card bg-sunken px-3 py-2"><span className="text-ui-sm text-muted">Cost</span>
                    <span className="tabular-nums">{priceOf(d, p.size.code)} → <b>{priceOf(d, chosen.code)}</b> <span className="text-muted">({delta(((d.limits.prices.hour[chosen.code] || 0) - (d.limits.prices.hour[p.size.code] || 0)) * (d.limits.prices.hours_per_month || 730))})</span></span></span>
                ) : (
                  <span key={label} className="flex flex-col rounded-card bg-sunken px-3 py-2"><span className="text-ui-sm text-muted">{label}</span>
                    <span className="tabular-nums">{from}{unit} → <b className={to > from ? "text-ok" : to < from ? "text-warn" : ""}>{to}{unit}</b></span></span>
                ))}
              </div>
            )}
            <div><Button variant="primary" disabled={!manager || busy || size === p.size.code} onClick={() => setConfirm("resize")}>Resize</Button></div>
          </div>
        </Card>
        <Card icon="storage" title="Storage" description="Space for the database: the server's own disk plus any volumes you add.">
          <div className="flex flex-col gap-3">
            <span className="flex items-baseline gap-2"><b className="text-display-sm tabular-nums">{p.disk_gb} GB</b><span className="text-ui text-muted">{pct(p.health?.data_disk_percent)} used</span></span>
            <span className="block h-2 w-full overflow-hidden rounded-full bg-sunken"><span className="block h-full rounded-full bg-fg/50" style={{ width: `${Math.min(100, p.health?.data_disk_percent || 0)}%` }} /></span>
            <div><Button onClick={() => onTab("storage")}><Icon name="plus" />Add storage</Button></div>
          </div>
        </Card>
      </div>

      <Card icon="pulse" title="Autoscaling" description="Pawabase watches the server every minute. When it stays above your limits it moves it one size up (with more of what is short), warns you before the disk fills, and, if you allow it, moves a quiet server down. Never outside the sizes you set, and never twice inside the cool-down.">
        <div className="flex flex-col gap-6">
          <Switch checked={policy.enabled} onChange={set("enabled")} label="Scale this server automatically" hint="A resize restarts the server: a minute or two without the database." disabled={!manager} />
          <SizeLadder sizes={sizes} current={p.size.code} min={policy.min_size} max={policy.max_size} on={policy.enabled} />
          <fieldset disabled={!manager || !policy.enabled} className={cn("flex flex-col gap-6 transition-opacity", !policy.enabled && "opacity-55")}>
            <div className="grid grid-cols-2 gap-5 max-tablet:grid-cols-1">
              <Field label="Smallest size">
                <Select value={policy.min_size} onChange={(e) => set("min_size")(e.target.value)}>{sizes.map((z) => <option key={z.code} value={z.code}>{sizeText(z)}</option>)}</Select>
              </Field>
              <Field label="Largest size" hint="The watcher never goes above this: your spending limit.">
                <Select value={policy.max_size} onChange={(e) => set("max_size")(e.target.value)}>{sizes.map((z) => <option key={z.code} value={z.code}>{sizeText(z)}</option>)}</Select>
              </Field>
            </div>
            <div>
              <h4 className="mb-3 text-ui font-medium-plus">Scale up when</h4>
              <div className="flex flex-wrap gap-6">
                <NumberField label="CPU above" value={policy.cpu_percent} onChange={set("cpu_percent")} suffix="%" min={30} max={99} />
                <NumberField label="or memory above" value={policy.memory_percent} onChange={set("memory_percent")} suffix="%" min={30} max={99} />
                <NumberField label="for" value={policy.for_minutes} onChange={set("for_minutes")} suffix="minutes" min={2} max={120} />
              </div>
            </div>
            <div>
              <h4 className="mb-3 text-ui font-medium-plus">Warn me when</h4>
              <div className="flex flex-wrap gap-6">
                <NumberField label="The disk is fuller than" value={policy.disk_percent} onChange={set("disk_percent")} suffix="%" min={50} max={98} />
              </div>
            </div>
            <div className="flex flex-col gap-3">
              <Switch checked={policy.scale_down} onChange={set("scale_down")} label="Scale down when quiet" hint="One size down at a time, never below the smallest size." />
              {policy.scale_down && (
                <div className="flex flex-wrap gap-6">
                  <NumberField label="CPU below" value={policy.down_cpu_percent} onChange={set("down_cpu_percent")} suffix="%" min={1} max={70} />
                  <NumberField label="and memory below" value={policy.down_memory_percent} onChange={set("down_memory_percent")} suffix="%" min={1} max={80} />
                  <NumberField label="for" value={policy.down_for_minutes} onChange={set("down_for_minutes")} suffix="minutes" min={10} max={1440} />
                </div>
              )}
            </div>
            <NumberField label="Cool-down after any change" value={policy.cooldown_minutes} onChange={set("cooldown_minutes")} suffix="minutes" min={5} max={1440} />
          </fieldset>
          {manager && (
            <div className="flex items-center justify-end gap-3 border-t border-line pt-4">
              {changed && <span className="text-ui-sm text-muted">Unsaved changes</span>}
              {changed && <Button onClick={() => setPolicy(d.policy)}>Discard</Button>}
              <Button variant="primary" disabled={!changed} busy={save.isPending} onClick={() => save.mutate()}>Save</Button>
            </div>
          )}
        </div>
      </Card>

      {confirm === "resize" && (
        <Dialog title={`Resize to ${chosen?.name}?`} onClose={() => setConfirm(null)} footer={<><Button onClick={() => setConfirm(null)}>Cancel</Button><Button variant="primary" busy={resize.isPending} onClick={() => resize.mutate()}>Resize now</Button></>}>
          <p className="text-ui text-muted">{sizeText(p.size)} → <b className="text-fg">{sizeText(chosen)}</b>. The server restarts on the new size: the database is unavailable for a minute or two. The address, disk and data stay.</p>
          <p className="mt-3 text-ui"><b>{priceOf(d, chosen?.code)}</b> from now <span className="text-muted">({delta(((d.limits.prices.hour[chosen?.code] || 0) - (d.limits.prices.hour[p.size.code] || 0)) * (d.limits.prices.hours_per_month || 730))}), billed by the hour.</span></p>
        </Dialog>
      )}
    </>
  );
}

// ── storage ────────────────────────────────────────────────────────────

const SEG = ["var(--color-fg)", "var(--color-brand)", "var(--color-info)", "var(--color-ok)", "var(--color-warn)"];

/** The database's space as one bar (the server's own disk, or once there are volumes, each volume), with how much is used drawn over it. */
function Capacity({ server }) {
  const st = server.storage;
  const parts = st.on_volumes ? st.volumes.map((v, i) => ({ name: `Volume ${i + 1}`, size_gb: v.size_gb })) : [{ name: "Server disk", size_gb: st.root_gb }];
  const used = server.health?.data_disk_percent;
  return (
    <div className="flex flex-col gap-3">
      <span className="flex items-baseline gap-2"><b className="text-display-sm tabular-nums">{st.total_gb} GB</b>
        <span className="text-ui text-muted">{used != null ? `${pct(used)} used · about ${Math.round((st.total_gb * used) / 100)} GB` : "no reading yet"}</span></span>
      <span className="relative flex h-3 w-full overflow-hidden rounded-full bg-sunken">
        {parts.map((part, i) => <span key={part.name} className="h-full border-r-2 border-surface last:border-r-0" style={{ width: `${(part.size_gb / st.total_gb) * 100}%`, background: SEG[i % SEG.length], opacity: 0.16 }} />)}
        {used != null && <span className="absolute inset-y-0 left-0 rounded-full bg-fg/60" style={{ width: `${Math.min(100, used)}%` }} />}
      </span>
      <span className="flex flex-wrap gap-x-4 gap-y-1">
        {parts.map((part, i) => <span key={part.name} className="flex items-center gap-1.5 text-ui-sm text-muted"><i className="inline-block size-2 rounded-full" style={{ background: SEG[i % SEG.length] }} />{part.name} · {part.size_gb} GB</span>)}
      </span>
      {st.on_volumes && <span className="text-ui-sm text-faint">The database is on its volumes; the server's own {st.root_gb} GB disk holds the system.</span>}
    </div>
  );
}

function Storage({ org, project, d }) {
  const manager = isManager(who()?.role);
  const p = d.primary;
  const steps = d.limits.storage_steps || [50, 100, 250, 500];
  const [adding, setAdding] = useState(false);
  const [size, setSize] = useState(steps.find((g) => d.primary.storage.volumes.length || g > d.primary.storage.root_gb) || steps[0]);
  const [policy, setPolicy] = useState(d.policy);
  useEffect(() => setPolicy(d.policy), [d.policy]);
  const refresh = [[org, "compute", project]];
  const add = useDo(() => fn("compute.storage.add", { project, size_gb: size }), { success: `Adding ${size} GB: the database keeps running`, invalidate: refresh, then: () => setAdding(false) });
  const save = useDo(() => fn("compute.policy", { project, policy: { storage_auto: policy.storage_auto, storage_step_gb: policy.storage_step_gb, storage_max_gb: policy.storage_max_gb, disk_percent: policy.disk_percent } }),
    { success: "Storage growth saved", invalidate: refresh });
  const set = (key) => (value) => setPolicy((was) => ({ ...was, [key]: value }));
  const keys = ["storage_auto", "storage_step_gb", "storage_max_gb", "disk_percent"];
  const changed = keys.some((k) => policy[k] !== d.policy[k]);
  const busy = p.operation && !["done", "failed"].includes(p.operation.state);
  const room = d.limits.max_storage_gb - p.storage.added_gb;
  const full = p.storage.volumes.length >= d.limits.max_volumes || room < 10;
  const first = p.storage.volumes.length === 0;
  const offered = steps.filter((g) => g <= room && (!first || g > p.storage.root_gb));
  const after = (first ? 0 : p.storage.total_gb) + size;
  const all = [p, ...d.replicas];
  return (
    <>
      <div className="grid grid-cols-[minmax(0,3fr)_minmax(0,2fr)] items-start gap-section max-tablet:grid-cols-1">
        <Card icon="storage" title="Database storage" description="The database starts on the server's own disk. Volumes you add are pooled into one space for it. It only grows: added space stays while the project lives."
          actions={manager && <Button variant="primary" disabled={busy || full || p.status !== "ready"} onClick={() => setAdding(true)}><Icon name="plus" />Add storage</Button>}>
          <Capacity server={p} />
        </Card>
        <Card icon="book" title="How it grows">
          <ul className="flex list-disc flex-col gap-2 pl-4 text-ui-sm text-muted">
            <li>Each step is a new volume attached to the server. The database keeps running while it grows.</li>
            <li>The first volume takes over from the server's disk, so it is bigger than {p.storage.root_gb} GB. The database moves onto it: PostgreSQL pauses while its files are copied (seconds for a small database).</li>
            <li>Read replicas get the same space, so they never fill before the primary.</li>
            <li>Up to {d.limits.max_storage_gb.toLocaleString()} GB added, in {d.limits.max_volumes} volumes.</li>
          </ul>
        </Card>
      </div>

      <Card flush icon="layers" title="Volumes">
        <Table rows={all.flatMap((s, i) => [{ key: `${s.id}-root`, server: s, i, name: "Server disk", size_gb: s.storage.root_gb, root: true },
          ...s.storage.volumes.map((v, j) => ({ key: v.id, server: s, i, name: `Volume ${j + 1}`, size_gb: v.size_gb }))])}
          columns={[
            { label: "Server", render: (r) => (r.server.role === "primary" ? "Primary" : `Read replica ${r.i}`) },
            { label: "Space", render: (r) => <b className="font-medium-plus">{r.name}</b> },
            { label: "Size", render: (r) => `${r.size_gb} GB` },
            { label: "State", render: (r) => {
              const op = r.server.operation;
              if (!r.root && op?.kind === "storage" && !["done", "failed"].includes(op.state) && r.key === op.volume_id) return <Badge tone="info" dot pulse>Adding</Badge>;
              return <Badge tone="ok" dot>In use</Badge>;
            } },
          ]} />
      </Card>

      <Card icon="pulse" title="Grow automatically" description="Each minute Pawabase looks at how full the storage is. Above your limit it adds a step, never past your largest amount. Off, it only warns you.">
        <div className="flex flex-col gap-6">
          <Switch checked={!!policy.storage_auto} onChange={set("storage_auto")} label="Add storage when it fills" disabled={!manager} />
          <div className="flex flex-wrap gap-6">
            <NumberField label="When fuller than" value={policy.disk_percent} onChange={set("disk_percent")} suffix="%" min={50} max={98} />
            <fieldset disabled={!manager || !policy.storage_auto} className={cn("flex flex-wrap gap-6", !policy.storage_auto && "opacity-55")}>
              <NumberField label="add" value={policy.storage_step_gb} onChange={set("storage_step_gb")} suffix="GB" min={10} max={1000} />
              <NumberField label="up to" value={policy.storage_max_gb} onChange={set("storage_max_gb")} suffix="GB added in all" min={10} max={d.limits.max_storage_gb} hint="Your spending limit for storage." />
            </fieldset>
          </div>
          {manager && (
            <div className="flex items-center justify-end gap-3 border-t border-line pt-4">
              {changed && <span className="text-ui-sm text-muted">Unsaved changes</span>}
              {changed && <Button onClick={() => setPolicy(d.policy)}>Discard</Button>}
              <Button variant="primary" disabled={!changed} busy={save.isPending} onClick={() => save.mutate()}>Save</Button>
            </div>
          )}
        </div>
      </Card>

      {adding && (
        <Dialog title="Add storage" onClose={() => setAdding(false)} footer={<><Button onClick={() => setAdding(false)}>Cancel</Button><Button variant="primary" busy={add.isPending} onClick={() => add.mutate()}>Add {size} GB</Button></>}>
          <div className="flex flex-col gap-4">
            <Field label="How much">
              <Segmented options={offered.map((g) => [g, `${g} GB`])} value={size} onChange={setSize} />
            </Field>
            <span className="flex items-baseline gap-2 text-ui"><span className="text-muted">{p.storage.total_gb} GB</span>→<b className="tabular-nums">{after} GB</b><span className="text-ui-sm text-muted">for the database</span></span>
            <p className="text-ui"><b>{naira(size * d.limits.prices.volume_gb_month)} a month</b> <span className="text-muted">({naira(d.limits.prices.volume_gb_month)} per GB, billed by the hour){d.replicas.length ? `, and the same for each read replica` : ""}.</span></p>
            <p className="text-ui-sm text-muted">
              {first ? "This is the first volume: the database moves onto the new space, so PostgreSQL pauses while its files are copied. After that, adding more never pauses it." : "The database keeps running while the space is added."}
              {d.replicas.length > 0 && ` ${d.replicas.length === 1 ? "The read replica gets" : `Each of the ${d.replicas.length} read replicas gets`} ${size} GB too.`}
            </p>
          </div>
        </Dialog>
      )}
    </>
  );
}

// ── read replicas ──────────────────────────────────────────────────────

function Replicas({ org, project, d, onAdd }) {
  const manager = isManager(who()?.role);
  const [removing, setRemoving] = useState(null);
  const refresh = [[org, "compute", project]];
  const remove = useDo((server) => fn("compute.replicas.remove", { project, server }), { success: "Removing the read replica", invalidate: refresh, then: () => setRemoving(null) });
  const db = useQuery({ queryKey: [org, "compute", project, "database"], queryFn: () => fn("compute.database", { project }), enabled: d.replicas.length > 0 && d.primary.status === "ready", refetchInterval: 30000 });
  const lag = Object.fromEntries((db.data?.replication || []).map((r) => [r.replica, r]));
  const full = d.replicas.length >= d.limits.max_replicas;
  return (
    <>
      <Card icon="layers" title="Read replicas" description="Servers with a read-only copy of the database, streamed from the primary as it changes. Point reporting, analytics and other read-heavy work at a replica to keep it off the primary."
        actions={manager && <Button variant="primary" disabled={full || d.primary.status !== "ready"} onClick={onAdd}><Icon name="plus" />Add replica</Button>}>
        {d.replicas.length === 0 ? <Quiet>No read replicas yet. Add one to take reporting and other reads off the primary.</Quiet> : (
          <div className="flex flex-col gap-5">
          <Table rows={d.replicas}
            columns={[
              { label: "Replica", render: (r) => <b className="font-medium-plus">Read replica {d.replicas.indexOf(r) + 1}</b> },
              { label: "Status", render: (r) => <StateBadge server={r} /> },
              { label: "Size", render: (r) => sizeText(r.size) },
              { label: "Address", render: (r) => (r.address ? <CopyText text={`${r.address}:5432`} label="replica address" /> : "—") },
              { label: "Behind the primary", render: (r) => (lag[r.id] ? `${lag[r.id].lag_seconds}s · ${bytes(lag[r.id].behind_bytes)}` : r.status === "ready" ? "—" : "") },
              { label: "", key: "actions", render: (r) => manager && <span className="flex justify-end"><Button size="sm" variant="danger" onClick={() => setRemoving(r)}>Remove</Button></span> },
            ]} />
          </div>
        )}
      </Card>
      <Alert tone="info">A replica uses the project's own database login and accepts reads only. Its address is reachable from the same places as the primary's database.</Alert>
      {removing && (
        <Dialog title="Remove this read replica?" onClose={() => setRemoving(null)} footer={<><Button onClick={() => setRemoving(null)}>Cancel</Button><Button variant="danger" busy={remove.isPending} onClick={() => remove.mutate(removing.id)}>Remove</Button></>}>
          <p className="text-ui text-muted">Its server and everything made for it are deleted. The primary and its data are not touched.</p>
        </Dialog>
      )}
    </>
  );
}

// ── database ───────────────────────────────────────────────────────────

function Bar({ value, total }) {
  const width = total ? Math.max(2, Math.min(100, (value / total) * 100)) : 0;
  return <span className="block h-1.5 w-full min-w-16 overflow-hidden rounded-full bg-sunken"><span className="block h-full rounded-full bg-fg/50" style={{ width: `${width}%` }} /></span>;
}

function Database({ project }) {
  const org = "studio";
  const db = useQuery({ queryKey: [org, "compute", project, "database"], queryFn: () => fn("compute.database", { project }), refetchInterval: 30000 });
  return (
    <Q query={db}>
      {(x) => {
        const active = x.connections.find((c) => c.state === "active")?.count || 0;
        const total = x.connections.reduce((n, c) => n + c.count, 0);
        const biggest = x.tables[0]?.bytes || 0;
        return (
          <>
            <Card flush>
              <Figures>
                <Figure label="Database size" value={bytes(x.bytes)} sub={`of a ${x.disk_gb} GB disk`} />
                <Figure label="Connections" value={total} sub={`${active} active · limit ${x.max_connections}`} tone={level((total / x.max_connections) * 100, 70, 90)} />
                <Figure label="Cache hit rate" value={pct(x.cache_hit_percent)} sub="reads served from memory" tone={x.cache_hit_percent != null && x.cache_hit_percent < 90 ? "warn" : undefined} />
                <Figure label="Rollbacks" value={pct(x.rollback_percent)} sub={`${x.commits.toLocaleString()} commits`} />
                <Figure label="Deadlocks" value={x.deadlocks} tone={x.deadlocks ? "warn" : undefined} sub={`PostgreSQL ${x.version}`} />
              </Figures>
            </Card>
            <div className="grid grid-cols-[minmax(0,2fr)_minmax(0,1fr)] items-start gap-section max-tablet:grid-cols-1">
              <Card flush icon="table" title="Largest tables">
                {x.tables.length === 0 ? <Quiet>No tables yet. They show up here, largest first, as the project's data grows.</Quiet> : <Table rows={x.tables}
                  columns={[
                    { label: "Table", render: (t) => <span className="font-mono text-ui-sm">{t.schema === "public" ? t.name : `${t.schema}.${t.name}`}</span> },
                    { label: "Rows", render: (t) => t.rows.toLocaleString() },
                    { label: "Size", render: (t) => bytes(t.bytes) },
                    { label: "Indexes", render: (t) => bytes(t.index_bytes) },
                    { label: "", key: "bar", render: (t) => <Bar value={t.bytes} total={biggest} /> },
                  ]} />}
              </Card>
              <div className="flex flex-col gap-section">
                <Card flush icon="schemas" title="Schemas">
                  <Table rows={x.schemas} empty="No schemas." columns={[{ label: "Schema", render: (s) => <span className="font-mono text-ui-sm">{s.name}</span> }, { label: "Tables", render: (s) => s.tables }, { label: "Size", render: (s) => bytes(s.bytes) }]} />
                </Card>
                <Card icon="pulse" title="Connections now">
                  <div className="flex flex-col gap-3">
                    <span className="flex h-2 w-full overflow-hidden rounded-full bg-sunken">
                      {x.connections.map((c, i) => <span key={c.state} className="h-full" style={{ width: `${(c.count / x.max_connections) * 100}%`, background: [C.cpu, C.memory, C.db, C.disk][i % 4] }} />)}
                    </span>
                    {x.connections.map((c, i) => (
                      <span key={c.state} className="flex items-center justify-between text-ui">
                        <span className="flex items-center gap-2 text-muted"><i className="inline-block size-2 rounded-full" style={{ background: [C.cpu, C.memory, C.db, C.disk][i % 4] }} />{cap(c.state)}</span><b className="tabular-nums">{c.count}</b>
                      </span>
                    ))}
                    <span className="text-ui-sm text-faint">{total} of {x.max_connections} allowed</span>
                  </div>
                </Card>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-section max-tablet:grid-cols-1">
              <Card icon="activity" title="Rows since the server started">
                <div className="grid grid-cols-2 gap-3">
                  {Object.entries(x.rows).map(([k, v]) => <span key={k} className="flex flex-col"><span className="text-ui-sm text-muted">{cap(k)}</span><b className="tabular-nums">{v.toLocaleString()}</b></span>)}
                </div>
              </Card>
              <Card icon="code" title="Extensions">
                <div className="flex flex-wrap gap-1.5">{x.extensions.map((e) => <Badge key={e}>{e}</Badge>)}</div>
              </Card>
            </div>
            {x.replication.length > 0 && (
              <Card flush icon="layers" title="Replication">
                <Table rows={x.replication} columns={[{ label: "Replica", render: (r) => <span className="font-mono text-ui-sm">{r.address}</span> }, { label: "State", render: (r) => r.state },
                  { label: "Lag", render: (r) => `${r.lag_seconds}s` }, { label: "Behind", render: (r) => bytes(r.behind_bytes) }]} />
              </Card>
            )}
          </>
        );
      }}
    </Q>
  );
}

// ── activity ───────────────────────────────────────────────────────────

const WHAT = {
  resize_started: "Resize started", resize_done: "Resized", resize_failed: "Resize failed", storage_started: "Adding storage", storage_done: "Storage added",
  storage_failed: "Adding storage failed", replica_added: "Read replica added", replica_removed: "Read replica removed", policy_changed: "Autoscaling changed", disk_warning: "Disk almost full",
  suspended: "Suspended (balance below zero)", resumed: "Resumed (money added)",
};

function History({ d }) {
  const items = useMemo(() => [...d.history].sort((a, b) => (a.at < b.at ? 1 : -1)), [d.history]);
  return (
    <Card flush icon="activity" title="What happened">
      {items.length === 0 ? <Quiet>Nothing yet: resizes, storage, replicas, disk warnings and autoscaling changes show up here.</Quiet> : <Table rows={items}
        columns={[
          { label: "When", render: (h) => when(h.at) },
          { label: "What", render: (h) => <span className={cn("font-medium-plus", h.what.endsWith("failed") && "text-danger")}>{WHAT[h.what] || h.what}</span> },
          { label: "Details", render: (h) => <span className="text-muted">{h.detail}</span> },
          { label: "By", render: (h) => (h.by === "autoscaling" ? <Badge tone="info">Autoscaling</Badge> : <span className="text-ui-sm text-muted">{h.by === "you" ? "a person" : h.by}</span>) },
          { label: "Server", render: (h) => (h.role === "replica" ? "Read replica" : "Primary") },
        ]} />}
    </Card>
  );
}


const TIME_KEYS = ["at", "t", "time", "timestamp", "bucket", "date"];
const label = (k) => k.replace(/([A-Z])/g, " $1").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

/**
 * The one Compute page, for either kind of project: a dedicated project's servers (ProjectCompute), or a shared project's own database with
 * the way up to a dedicated server (SharedDatabase). The kind is read from the project itself, so the page turns into the dedicated one
 * as soon as an upgrade finishes, without a reload.
 */
export function Compute({ project, initialTab }) {
  const view = useQuery({
    queryKey: ["studio", "project", project], queryFn: () => fn("projects.get", { project }),
    refetchInterval: (q) => (q.state.data?.upgrade && !q.state.data.upgrade.failed ? 4000 : false),
  });
  return <Q query={view}>{(p) => (p.type === "dedicated" ? <ProjectCompute project={project} initialTab={initialTab} /> : <SharedDatabase project={project} p={p} />)}</Q>;
}

/**
 * A shared project's database: what it runs at now with its two actions (Resize, Upgrade to a dedicated server, each in a dialog), an
 * upgrade under way, what it is doing (six figures, a chart once Pxxl has a timeline), and its servers, where read replicas sit locked
 * behind a dedicated server.
 */
export function SharedDatabase({ project, p }) {
  const org = "studio";
  const db = p.database;
  const manager = isManager(who()?.role);
  const metrics = useQuery({ queryKey: [org, "db-metrics", project], queryFn: () => fn("projects.database_metrics", { project }), refetchInterval: 30_000, enabled: Boolean(db) });
  const catalog = useQuery({ queryKey: [org, "dedicated-catalog"], queryFn: () => fn("dedicated.catalog"), staleTime: 60_000 });
  const [open, setOpen] = useState(null); // "resize" | "upgrade"
  const canUpgrade = manager && !p.upgrade && catalog.data?.dedicated && (catalog.data.regions || []).some((r) => r.available);
  const m = metrics.data;
  const timeKey = m?.timeline?.length ? TIME_KEYS.find((k) => k in m.timeline[0]) : null;
  const numeric = timeKey ? Object.keys(m.timeline[0]).filter((k) => k !== timeKey && typeof m.timeline[0][k] === "number").slice(0, 3) : [];
  const tone = !m ? "bg-brand" : m.storage.percent >= 95 ? "bg-danger" : m.storage.percent >= 80 ? "bg-warn" : "bg-brand";
  return (
    <div className="flex flex-col gap-section">
      <Card>
        <div className="flex flex-col gap-5">
          <div className="flex flex-wrap items-center gap-x-6 gap-y-4">
            <div className="flex min-w-0 flex-1 items-center gap-3.5">
              <span className="grid size-10 shrink-0 place-items-center rounded-card bg-sunken text-muted"><Icon name="database" size={18} /></span>
              <div className="min-w-0">
                <div className="flex items-center gap-2"><b className="text-title font-semibold tracking-[-0.01em]">{db ? `${db.label} database` : "Shared database"}</b>
                  {db && <Badge tone={!m || m.status === "running" ? "green" : "yellow"}>{!m ? "Checking" : m.status === "running" ? "Running" : m.status}</Badge>}</div>
                <span className="text-ui-sm text-muted tabular-nums">{db ? `${db.cpu} vCPU · ${db.memory_gb} GB memory · shared server` : "Runs on the shared database server with other projects"}</span>
              </div>
            </div>
            {manager && (
              <div className="flex shrink-0 items-center gap-2">
                {db && !p.upgrade && <Button onClick={() => setOpen("resize")}>Resize</Button>}
                {canUpgrade && <Button variant="primary" onClick={() => setOpen("upgrade")}><Icon name="bolt" />Upgrade to dedicated</Button>}
              </div>
            )}
          </div>
          {db && (
            <div className="flex flex-col gap-2 border-t border-line pt-4">
              <div className="flex items-baseline justify-between gap-3 text-ui-sm">
                <span className="text-muted">Storage</span>
                <span className="tabular-nums">{m ? <><b className="font-medium-plus">{bytes(m.storage.used_bytes)}</b><span className="text-muted"> of {bytes(m.storage.limit_bytes)}</span></> : "—"}</span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-sunken"><div className={cn("h-full rounded-full", tone)} style={{ width: `${m ? Math.max(1, Math.min(100, m.storage.percent)) : 0}%` }} /></div>
            </div>
          )}
        </div>
      </Card>

      {p.upgrade && <UpgradeProgress project={project} upgrade={p.upgrade} />}

      {db && (
        <Card icon="pulse" title="Monitoring" description="What the database is doing now. Updates every 30 seconds.">
          {m ? (
            <div className="flex flex-col gap-section">
              <Figures>
                <Figure label="Connections" value={m.connections.active.toLocaleString()} sub={`${m.connections.total.toLocaleString()} opened in all`} />
                <Figure label="Operations" value={m.operations.toLocaleString()} />
                <Figure label="Errors" value={m.errors.toLocaleString()} sub={m.connections.failed ? `${m.connections.failed} failed connections` : undefined} tone={m.errors ? "warn" : undefined} />
                <Figure label="Data in" value={bytes(m.traffic.in_bytes)} />
                <Figure label="Data out" value={bytes(m.traffic.out_bytes)} />
                <Figure label="Latency" value={`${m.latency_ms} ms`} />
              </Figures>
              {timeKey && numeric.length > 0 && (
                <div className="h-[220px]">
                  <Chart height="fill" data={m.timeline.map((pt) => ({ t: pt[timeKey], ...Object.fromEntries(numeric.map((k) => [k, pt[k]])) }))}
                    series={numeric.map((k, i) => ({ key: k, label: label(k), color: [C.cpu, C.memory, C.db][i], type: i === 0 ? "area" : "line" }))} />
                </div>
              )}
            </div>
          ) : metrics.isError ? <Empty>Monitoring is not available right now.</Empty> : <Empty>Reading the database…</Empty>}
        </Card>
      )}

      <Card icon="layers" title="Servers" description="Read replicas are read-only copies that take reporting and other reads off the primary. They run on a dedicated server.">
        <ServerMap
          primary={{ title: "Primary", badge: db ? <Badge tone="green">Running</Badge> : null, lines: [db ? `${db.label} · ${db.cpu} vCPU · ${db.memory_gb} GB` : "Shared database", "reads and writes"] }}
          add={{ locked: true, title: "Read replicas", hint: canUpgrade ? "Upgrade to a dedicated server to add them" : "Come with a dedicated server", onClick: () => setOpen("upgrade"), disabled: !canUpgrade }} />
      </Card>

      {open === "resize" && <ResizeDatabase project={project} p={p} onClose={() => setOpen(null)} />}
      {open === "upgrade" && <UpgradeDialog project={project} catalog={catalog.data} onClose={() => setOpen(null)} />}
    </div>
  );
}

/** The shared database's sizes as tiles: at once, without a restart; above the plan's own size by the hour. */
function ResizeDatabase({ project, p, onClose }) {
  const org = "studio";
  const db = p.database;
  const list = useQuery({ queryKey: ["prices"], queryFn: prices, staleTime: 600_000 });
  const [size, setSize] = useState(db.size);
  const sizes = list.data?.database_sizes || [];
  const rate = list.data?.database_prices;
  const plan = (list.data?.plans || []).find((x) => x.key === p.plan?.key);
  const included = plan?.database_size || sizes[0];
  const month = (d) => (rate && included && d ? Math.max(0, d.cpu - included.cpu) * rate.cpu_hour + Math.max(0, d.memory_gb - included.memory_gb) * rate.memory_gb_hour : 0) * (list.data?.hours_per_month || 730);
  const pick = sizes.find((d) => d.code === size);
  const resize = useDo(() => fn("projects.resize_database", { project, size }), {
    success: `The database runs at ${pick?.label ?? size} now`, invalidate: [[org, "project", project], [org, "db-metrics", project]], then: onClose,
  });
  return (
    <Dialog title="Resize the database" subtitle="Takes effect at once, without a restart" icon="layers" width="lg" onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={size === db.size} busy={resize.isPending} onClick={() => resize.mutate()}>Resize</Button></>}>
      <div className="flex flex-col gap-4">
        <SizeGrid sizes={sizes} value={size} onChange={setSize} price={(code) => { const v = month(sizes.find((d) => d.code === code)); return v ? `+${naira(v)} a month` : "Included"; }} />
        <p className="text-ui text-muted">{plan ? `${plan.label} includes ${included.label}. ` : ""}{month(pick) ? `${pick.label} costs ${naira(month(pick))} a month above that, by the hour, only while it runs bigger.` : "No extra charge at this size."}</p>
      </div>
    </Dialog>
  );
}

/** Upgrade to a server of its own: region, size, price, and what happens. */
function UpgradeDialog({ project, catalog, onClose }) {
  const org = "studio";
  const list = useQuery({ queryKey: ["prices"], queryFn: prices, staleTime: 600_000 });
  const hourly = Object.fromEntries((list.data?.servers || []).map((z) => [z.code, z.hour]));
  const places = (catalog?.regions || []).filter((r) => r.available);
  const [region, setRegion] = useState(places[0]?.code || "");
  const place = places.find((r) => r.code === region) || places[0];
  const sizes = place?.sizes || [];
  const [size, setSize] = useState((sizes.find((z) => z.default) || sizes[0])?.code || "");
  const pick = sizes.find((z) => z.code === size);
  const start = useDo(() => fn("projects.upgrade", { project, region: place.code, size }), {
    success: "Making your server. The project keeps running meanwhile.", invalidate: [[org, "project", project]], then: onClose,
  });
  return (
    <Dialog title="Upgrade to a dedicated server" subtitle="A database server of its own, with read replicas and autoscaling" icon="bolt" width="lg" onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!pick} busy={start.isPending} onClick={() => start.mutate()}>Upgrade</Button></>}>
      <div className="flex flex-col gap-4">
        <Field label="Region">
          <Select value={place?.code || ""} onChange={(e) => { setRegion(e.target.value); const next = places.find((r) => r.code === e.target.value); setSize((next?.sizes.find((z) => z.default) || next?.sizes[0])?.code || ""); }} aria-label="Region">
            {places.map((r) => <option key={r.code} value={r.code}>{r.name}</option>)}
          </Select>
        </Field>
        <Field label="Size"><SizeGrid sizes={sizes} value={size} onChange={setSize} price={(code) => (hourly[code] ? `${naira(hourly[code] * 730)} a month` : "")} /></Field>
        <div className="flex flex-col gap-2 rounded-card bg-sunken px-3.5 py-3 text-ui-sm">
          <span className="flex justify-between gap-3"><span className="text-muted">{pick ? `${pick.name} · ${pick.vcpus} vCPU · ${pick.memory_gb} GB · ${catalog?.disk_gb || 30} GB disk` : "—"}</span>
            {pick && hourly[pick.code] && <b className="tabular-nums">{naira(hourly[pick.code])}/hour</b>}</span>
          <span className="text-muted">Your project keeps running while the server is made. Then its data is copied over and checked, with a few minutes of maintenance. Same address and keys after; the shared database is removed.</span>
        </div>
      </div>
    </Dialog>
  );
}

const PHASES = [["Making the server", (s) => s < 12], ["Moving your data", (s) => s === 12], ["Done", (s) => s >= 13]];

/** An upgrade under way (or stopped): how far along, and what can be done about it. */
function UpgradeProgress({ project, upgrade: u }) {
  const org = "studio";
  const again = useDo(() => fn("projects.upgrade_retry", { project }), { success: "Trying again", invalidate: [[org, "project", project]] });
  const stop = useDo(() => fn("projects.upgrade_cancel", { project }), { success: "Upgrade cancelled. The server is being removed.", invalidate: [[org, "project", project]] });
  const moving = u.stage === "Moving your data";
  const percent = Math.round(100 * (u.step || 0) / (u.steps || 1));
  return (
    <Card icon="bolt" title="Upgrading to a dedicated server" description={`${cap(u.size)} in ${u.region}. ${moving ? "The project is in maintenance while its data is copied." : "The project keeps running meanwhile."}`}
      actions={!moving && <Button size="sm" disabled={stop.isPending} onClick={() => stop.mutate()}>Cancel upgrade</Button>}>
      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          <div className="flex items-baseline justify-between gap-3 text-ui-sm">
            <span className="flex items-center gap-2 font-medium-plus">{!u.failed && <DotProgress active />}{u.failed ? "Stopped" : u.stage}</span>
            <span className="tabular-nums text-muted">{percent}%</span>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-sunken"><div className={cn("h-full rounded-full transition-[width] duration-500", u.failed ? "bg-danger" : "bg-brand")} style={{ width: `${Math.max(3, percent)}%` }} /></div>
        </div>
        <div className="grid grid-cols-3 gap-3 text-ui-sm max-tablet:grid-cols-1">
          {PHASES.map(([name, on], i) => {
            const active = on(u.step || 0);
            const done = PHASES.slice(i + 1).some(([, later]) => later(u.step || 0));
            return (
              <span key={name} className={cn("flex items-center gap-2", active ? "text-fg" : "text-muted")}>
                <span className={cn("grid size-5 place-items-center rounded-full text-2xs", done ? "bg-brand text-on-brand" : active ? "border border-brand text-brand" : "border border-line")}>{done ? <Icon name="check" size={12} /> : i + 1}</span>
                {name}
              </span>
            );
          })}
        </div>
        {u.failed && (
          <Alert tone="error">
            <div className="flex flex-wrap items-center gap-3">
              <span className="min-w-0 flex-1">{u.failure || "The upgrade stopped."} The project still runs on its shared database: nothing was lost.</span>
              <Button size="sm" variant="primary" busy={again.isPending} onClick={() => again.mutate()}>Try again</Button>
            </div>
          </Alert>
        )}
      </div>
    </Card>
  );
}
