import { useEffect, useState } from "react";
import Chart from "@/shared/components/Chart";
import Layout from "@/app/shell/Layout";
import { Badge, Button, CodeBlock, Empty, PageHead, Popover, useAction } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import { DataTable, DockedPanel } from "@/shared/components/DockedTable";
import { envPath, get } from "@/app/core/api";
import RequestTrace from "@/features/observability/RequestTrace";
import { needsPostgres, useEngine } from "@/app/core/engine";
import { levelTone, ms, number, SERVICES, serviceName, statusTone, useTW } from "@/features/traffic/api";
import AdvancedFilter from "@/features/traffic/AdvancedFilter";
import FilterBar from "@/features/traffic/FilterBar";
import TimeRange, { loadRange, rangeQuery, saveRange } from "@/features/traffic/TimeRange";
import { inPlan } from "@/app/core/plan";
import { loadTrace, traceFromRow } from "@/features/traffic/trace";
import { useSearch } from "@/features/traffic/useSearch";

const MENUS = [
  ["level", "All levels", [["error", "Errors"], ["warning", "Warnings"], ["info", "Information"]]],
  ["method", "All methods", ["GET", "POST", "PUT", "PATCH", "DELETE"].map((m) => [m, m])],
];
// each service is shown by an icon (its name is in the tooltip and the filter menu)
const SERVICE_ICON = { tablo: "database", idhub: "users", storage_api: "storage", flowrun: "flows", realtime: "realtime", ai: "sparkle", mail: "mail", control: "settings", postgres: "database", pgbouncer: "layers", other: "networking" };
const SHOW_KEY = "pawabase.logs.show";
const loadShow = () => { try { const saved = JSON.parse(localStorage.getItem(SHOW_KEY)); return Array.isArray(saved) ? saved : ["request"]; } catch { return ["request"]; } };
const SHOW_OPTIONS = [["request", "Requests", "networking"], ...SERVICES.map(([key, label]) => [key, label, SERVICE_ICON[key] || "networking"])];

/** What the list shows: requests first, then each service's own lines. Pick any number; none picked shows everything. */
function ShowMenu({ value, onChange }) {
  const noServer = needsPostgres("engine_metrics", useEngine()); // on SQLite no Postgres or PgBouncer writes lines
  const options = SHOW_OPTIONS.filter(([key]) => !(noServer && ["postgres", "pgbouncer"].includes(key)));
  const toggle = (key) => onChange(value.includes(key) ? value.filter((k) => k !== key) : SHOW_OPTIONS.map(([k]) => k).filter((k) => k === key || value.includes(k)));
  const label = !value.length ? "Everything" : value.length === 1 ? SHOW_OPTIONS.find(([k]) => k === value[0])?.[1] : `${value.length} selected`;
  return (
    <Popover label="Show" width={240} align="start" trigger={(props) => <Button {...props}>{label}<Icon name="chevronDown" size={14} /></Button>}>
      {() => (
        <div className="flex flex-col gap-0.5 p-2" role="menu">
          {options.map(([key, name, icon], i) => (
            <div key={key}>
              {i === 1 && <div className="-mx-2 my-1.5 border-t border-line" />}
              <label className="flex cursor-pointer items-center gap-2.5 rounded-control px-2 py-1.5 text-ui-sm hover:bg-hover">
                <input type="checkbox" checked={value.includes(key)} onChange={() => toggle(key)} />
                <span className="grid place-items-center text-muted"><Icon name={icon} size={15} /></span>
                {name}
              </label>
            </div>
          ))}
        </div>
      )}
    </Popover>
  );
}

const VOLUME = [{ key: "info", label: "Information", color: "var(--color-brand)", type: "bar" }, { key: "warning", label: "Warnings", color: "var(--color-warn)", type: "bar" }, { key: "error", label: "Errors", color: "var(--color-danger)", type: "bar" }];
const LEVEL = { error: "Error", critical: "Error", fatal: "Error", warning: "Warning", warn: "Warning", info: "Info", debug: "Debug" };

const asked = (name) => { try { return new URLSearchParams(window.location.search).get(name) || ""; } catch { return ""; } };

/** When something happened: the time, with the day in front once the window is longer than one. */
const at = (ts, long) => new Date(ts).toLocaleString([], { ...(long ? { month: "short", day: "numeric" } : {}), hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });

/** What a request did, from the log service, and the flows, events and jobs it started, from the project. */
async function requestDetail(env, id) {
  const [seen, started] = await Promise.allSettled([inPlan("tracing") ? loadTrace(env, id) : null, get(`${envPath(env)}/requests/${encodeURIComponent(id)}`)]);
  if (seen.status === "rejected" && started.status === "rejected") throw seen.reason;
  const own = started.value || {};
  if (!seen.value) return own;
  return { ...seen.value, flow_runs: own.flow_runs, events: own.events, jobs: own.jobs, summary: { ...seen.value.summary, flows: own.flow_runs?.length || 0, events: own.events?.length || 0, jobs: own.jobs?.length || 0 } };
}

/** Everything that happened, newest first: each request and each line the services wrote, in one list. */
export default function Logs({ env }) {
  const [search, setSearch] = useState(() => asked("q"));
  const [range, setRange] = useState(loadRange);
  const changeRange = (next) => { setRange(next); saveRange(next); };
  const long = range.since ? new Date(range.until) - new Date(range.since) > 86400000 : range.minutes > 1440;
  const [live, setLive] = useState(true);
  const [request, setRequest] = useState(null);
  const [line, setLine] = useState(null);
  const [run] = useAction();
  const [show, setShow] = useState(loadShow);
  const pick = (next) => { setShow(next); try { localStorage.setItem(SHOW_KEY, JSON.stringify(next)); } catch { /* lasts for this page only */ } };
  const query = [show.length ? `show:${show.join(",")}` : "", search].filter(Boolean).join(" ");
  const rows = useSearch(env, "/v1/stream", { q: query, ...rangeQuery(range) }, !live || !!range.since);
  const volume = useTW(env, "/v1/stream/volume", { q: query, ...rangeQuery(range) });

  const open = (row) => {
    // refused before it reached the project: it has no id and no steps, so its row is all there is
    if (row.request_id && (inPlan("tracing") || row.kind !== "request")) run(async () => setRequest(await requestDetail(env, row.request_id)));
    else if (row.kind === "request") setRequest(traceFromRow(row));
    else setLine(row);
  };
  useEffect(() => {
    const id = asked("request");
    if (id) run(async () => setRequest(await requestDetail(env, id)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // the address always names what is being looked at, so it can be shared
  useEffect(() => {
    const url = new URL(window.location.href);
    url.searchParams.delete("request");
    if (search) url.searchParams.set("q", search); else url.searchParams.delete("q");
    window.history.replaceState(null, "", `${url.pathname}${url.search}`);
  }, [search]);

  const [widths, setWidths] = useState({});
  const [selectedId, setSelectedId] = useState(null);
  const shown = rows.data || [];
  const columns = [
    { key: "time", label: "Time", width: 170, render: (r) => <span className="whitespace-nowrap text-muted tabular-nums">{at(r.ts, long)}</span> },
    { key: "status", label: "Status", width: 110, render: (r) => (r.kind === "request" ? <Badge tone={statusTone(r.status)}>{r.status}</Badge> : r.kind === "action" ? <Badge tone={r.level === "info" ? "info" : levelTone(r.level)}>Action</Badge> : <Badge tone={levelTone(r.level)}>{LEVEL[r.level] || r.level}</Badge>) },
    { key: "service", label: "", width: 56, render: (r) => <span className="grid place-items-center text-muted" title={serviceName(r.source)} aria-label={serviceName(r.source)}><Icon name={SERVICE_ICON[r.source] || "networking"} size={16} /></span> },
    { key: "who", label: "Who", width: 130, render: (r) => (r.user_id
      ? <button type="button" className="border-0 bg-transparent p-0 font-mono text-ui-sm text-muted hover:text-fg" title={`Show everything ${r.user_id} did`} onClick={(e) => { e.stopPropagation(); setSearch(`user:${r.user_id}`); }}>{r.user_id.slice(0, 8)}</button>
      : <span className="text-faint">{r.kind === "log" ? "" : "Nobody"}</span>) },
    { key: "method", label: "Method", width: 90, render: (r) => (r.kind === "request" ? <b className="font-mono text-ui-sm">{r.method}</b> : "") },
    { key: "path", label: "Path", width: 300, render: (r) => (r.kind === "request" ? <span className="block truncate font-mono text-ui-sm" title={r.path}>{r.path}</span> : "") },
    { key: "message", label: "Message", width: 420, render: (r) => (r.kind === "request" ? "" : <span className="line-clamp-1 font-mono text-ui-sm break-all">{r.action && <b>{r.action} </b>}{r.message.split("\n")[0]}</span>) },
    { key: "took", label: "Took", width: 90, render: (r) => (r.kind === "request" ? <span className="whitespace-nowrap text-muted tabular-nums">{ms(r.duration_ms)}</span> : "") },
  ];
  const select = (row) => { setSelectedId(row.id); open(row); };
  const closePanel = () => { setSelectedId(null); setRequest(null); setLine(null); };
  const panelOpen = request || line;

  return (
    <Layout title="Logs" full>
      <PageHead title="Logs" description="Every request, and everything your services wrote while they worked." />
      <div className="flex min-h-0 flex-1 flex-col">
        <div className="flex shrink-0 items-center gap-2 px-gutter pt-4 pb-3">
          <div className="min-w-0 flex-1">
            <FilterBar value={search} menus={MENUS} placeholder="Search, or path:… user:… action:…" onChange={setSearch} before={<><ShowMenu value={show} onChange={pick} /><AdvancedFilter onAdd={(add) => setSearch([search, ...add].filter(Boolean).join(" "))} /></>} />
          </div>
          <TimeRange value={range} onChange={changeRange} />
        </div>
        <div className="shrink-0 px-gutter pb-3">
          {volume.data?.total > 0 && <Chart data={volume.data.series} series={VOLUME} stepSeconds={volume.data.step_seconds} height={92} bare timeAxis />}
        </div>
        <section className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden border-y border-line">
          <div className="flex h-9 shrink-0 items-center justify-between border-b border-line px-gutter text-ui-sm text-muted tabular-nums">
            <span>{volume.data?.total > 0 ? `${number(volume.data.total)} ${volume.data.total === 1 ? "entry" : "entries"} in this period` : "No entries in this period"}</span>
            <span className="flex items-center gap-4">
              {rows.next && <span>Newest {number(shown.length)} shown</span>}
              <button type="button" className="border-0 bg-transparent p-0 text-ui-sm text-muted hover:text-fg" title={live ? "New lines appear by themselves" : "The list stands still"} onClick={() => setLive(!live)}>{live ? "Pause" : "Resume"}</button>
            </span>
          </div>
          {rows.error ? <p className="m-0 p-4 text-danger" role="alert">{rows.error.message}</p>
            : !shown.length ? <Empty>{rows.loading ? "Loading." : search ? "Nothing matches these filters in this period." : "Nothing happened in this period."}{!rows.loading && show.length > 0 && <> <button type="button" className="border-0 bg-transparent p-0 text-brand-fg hover:underline" onClick={() => pick([])}>Search everything, not only {show.length === 1 ? SHOW_OPTIONS.find(([k]) => k === show[0])?.[1].toLowerCase() : "what is shown"}</button></>}</Empty>
            : <DataTable rows={shown} columns={columns} widths={widths} onWidth={(key, w) => setWidths((cur) => ({ ...cur, [key]: w }))} selectedId={selectedId} onRowClick={select} />}
          {rows.next && <div className="shrink-0 border-b border-line p-3"><Button onClick={rows.more}>Load older</Button></div>}
          {panelOpen && (
            <div className="absolute inset-y-0 right-0 z-10 flex w-[560px] max-w-[60%]">
              {request && <RequestTrace value={request} onClose={closePanel} />}
              {line && (
                <DockedPanel title={LEVEL[line.level] || "Message"} subtitle={`${serviceName(line.source)}, ${new Date(line.ts).toLocaleString()}`} onClose={closePanel}>
                  <div className="p-5"><CodeBlock code={line.message} label="message" /></div>
                </DockedPanel>
              )}
            </div>
          )}
        </section>
      </div>
    </Layout>
  );
}
