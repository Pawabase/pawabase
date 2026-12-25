import { Link } from "@/app/core/nav";
import AnimatedEmoji, { GREETING_EMOJI } from "@/features/overview/components/AnimatedEmoji";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Chart, { compact } from "@/shared/components/Chart";
import DateRange, { formatDay, rangeParams } from "@/features/overview/components/DateRange";
import Layout, { envHref } from "@/app/shell/Layout";
import { useProjectLabel } from "@/app/shell/TopBar";
import { Icon } from "@/shared/components/icons";
import { Alert, Badge, buttonClass, Card, cn, CountUp, DotGlyph, DotSpinner, EmptyState, Segmented, Skeleton, Sparkline, Table, when } from "@/shared/components/ui";
import { envPath, get, useApi } from "@/app/core/api";
import { hasFlowrun, hasMail, pageGap, useEngine } from "@/app/core/engine";
import { who } from "@/app/cloud/pawabase";
import { byteLabel } from "@/features/observability/shared";
import { PARTS } from "@/features/analytics/shared";
import { tw, useTW } from "@/features/traffic/api";
import { freshKeys, rowKey } from "@/features/overview/lib/liveTail";

const RANGES = [["1h", "1h"], ["24h", "24h"], ["7d", "7d"], ["30d", "30d"]];
const RANGE_NAMES = { "1h": "last hour", "24h": "last 24 hours", "7d": "last 7 days", "30d": "last 30 days" };

const C = {
  requests: "var(--color-brand)",
  errors: "var(--color-danger)",
  client: "var(--color-warn)",
  latency: "var(--color-info)",
  bandwidthOut: "var(--color-brand)",
  bandwidthIn: "var(--color-info)",
  events: "var(--color-brand)",
  runs: "var(--color-brand)",
  failures: "var(--color-danger)",
};

const TABS = [
  { value: "traffic", label: "Traffic" },
  { value: "latency", label: "Latency" },
  { value: "bandwidth", label: "Bandwidth" },
  { value: "automation", label: "Automation" },
];

const statusTone = (status) => (status >= 500 ? "red" : status >= 400 ? "yellow" : "green");
const duration = (value) => {
  const n = Number(value || 0);
  return n >= 1000 ? `${(n / 1000).toFixed(1)} s` : `${Math.round(n)} ms`;
};
/** The change from the previous period of the same length, in whole percent; none when there is nothing to compare. */
const change = (now, before) => (before > 0 && now != null ? Math.round(((now - before) / before) * 100) : null);
const percent = (rate) => `${(rate ?? 0).toFixed(rate >= 10 ? 0 : 1)}%`;

/* ── the welcome ───────────────────────────────────────────────────────────────────────────────────────────────────── */

/** Hello in many languages, each with its language's name. Scripts whose letters join (Arabic, Devanagari) are left out: the greeting
 *  animates letter by letter, which would break their shaping. */
const HELLOS = [
  ["Hello", "English"], ["Hola", "Spanish"], ["Bonjour", "French"], ["Ciao", "Italian"], ["Hallo", "German"], ["Olá", "Portuguese"],
  ["Ndewo", "Igbo"], ["Ẹ n lẹ", "Yoruba"], ["Sannu", "Hausa"], ["How far", "Pidgin"], ["Jambo", "Swahili"], ["Sawubona", "Zulu"],
  ["Akwaaba", "Twi"], ["Salaam", "Arabic"], ["Namaste", "Hindi"], ["Merhaba", "Turkish"], ["Привет", "Russian"], ["Γεια σου", "Greek"],
  ["Hej", "Swedish"], ["Hoi", "Dutch"], ["Cześć", "Polish"], ["こんにちは", "Japanese"], ["안녕하세요", "Korean"], ["你好", "Chinese"],
  ["Xin chào", "Vietnamese"], ["Kumusta", "Filipino"], ["Aloha", "Hawaiian"], ["Kia ora", "Māori"],
];
const LAST_HELLO = "pawabase.hello";

/** A different language from last visit (remembered in this browser only; a private window just starts anywhere). */
function firstHello() {
  let last = -1;
  try { last = Number(localStorage.getItem(LAST_HELLO) ?? -1); } catch { /* storage off */ }
  let next = Math.floor(Math.random() * HELLOS.length);
  if (next === last) next = (next + 1) % HELLOS.length;
  try { localStorage.setItem(LAST_HELLO, String(next)); } catch { /* storage off */ }
  return next;
}

/** Seconds each greeting stays before the next language. */
const HELLO_SECONDS = 6;

/** Move to the next greeting every few seconds, except while it is hovered or focused, the tab is hidden, or less motion is asked for. */
function useRotation(next) {
  const [held, setHeld] = useState(false);
  useEffect(() => {
    if (held || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return undefined;
    const timer = setInterval(() => { if (!document.hidden) next(); }, HELLO_SECONDS * 1000);
    return () => clearInterval(timer);
  }, [held, next]);
  return { onMouseEnter: () => setHeld(true), onMouseLeave: () => setHeld(false), onFocus: () => setHeld(true), onBlur: () => setHeld(false) };
}

/**
 * "Hola, Ada." in a different language each visit, each letter rising into place; click it for the next one. Under it, a line about
 * the environment, then the person's own date and time and how the environment is doing, read from the figures below.
 */
function Greeting({ line }) {
  const me = who();
  const name = me ? String(me.name || "").trim().split(/\s+/)[0] || String(me.email || "").split("@")[0] : "";
  const [index, setIndex] = useState(firstHello);
  const [turns, setTurns] = useState(0);
  const [word, language] = HELLOS[index];
  const hello = name ? `${word}, ${name}.` : `${word}.`;
  const next = useCallback(() => {
    setIndex((i) => (i + 1) % HELLOS.length);
    setTurns((t) => t + 1);
  }, []);
  const hold = useRotation(next);
  return (
    <div className="min-w-0">
      {/* translate="no": a browser's page translator rewrites these letters in place, and React then can no longer remove the previous
          greeting, so every language piled up one after another. The greeting is a name in many languages: it is not for translating. */}
      <h1 translate="no" lang={language === "English" ? "en" : undefined} aria-label={hello} aria-live="off" {...hold} className="text-[clamp(22px,2.2vw,28px)] leading-[1.15] font-semibold tracking-[-0.03em]">
        <button key={index} type="button" onClick={next} title={`${language === "English" ? "Hello" : `“${word}” is hello in ${language}`}. Click for another language.`} className="cursor-pointer border-0 bg-transparent p-0 text-left text-inherit [font:inherit] [letter-spacing:inherit]">
          {[...hello].map((ch, i) => (
            <span key={i} aria-hidden="true" className="inline-block animate-letter" style={{ animationDelay: `${120 + i * 38}ms` }}>{ch === " " ? "\u00a0" : ch}</span>
          ))}
        </button>
        <AnimatedEmoji key={turns} name={GREETING_EMOJI[turns % GREETING_EMOJI.length]} className="ml-2.5 animate-fade [animation-delay:400ms]" />
      </h1>
      <p className="mt-1.5 animate-fade text-ui text-muted [animation-delay:600ms]">{line}</p>
    </div>
  );
}

/* ── the board's parts ─────────────────────────────────────────────────────────────────────────────────────────────── */

/** The head of a region of the board: its title, then what sits on the right. */
function Head({ title, children, actions }) {
  return (
    <div className="flex min-h-12 flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-line px-inset py-2">
      {title ? <h2 className="text-ui font-semibold tracking-[-0.01em]">{title}</h2> : children}
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}

/** A quiet link to the page behind a region. */
function More({ href, children = "View all" }) {
  return (
    <Link className="inline-flex items-center gap-1 text-ui-sm font-medium-plus text-muted transition-colors hover:text-fg" href={href}>
      {children} <Icon name="chevronRight" size={14} />
    </Link>
  );
}

/** One figure: its name, the value with its change on the previous period, a line under it, and its trend. */
function Stat({ label, value, format, delta, goodWhenDown = false, sub, bad, href, values, color = C.requests }) {
  const good = delta != null && (goodWhenDown ? delta <= 0 : delta >= 0);
  return (
    <Link href={href} className="group/stat flex min-w-0 flex-col bg-surface px-inset pt-4 pb-3 text-fg transition-colors duration-200 hover:bg-raised">
      <span className="flex items-center justify-between gap-2">
        <span className="truncate text-ui-sm font-medium text-muted">{label}</span>
        <Icon name="chevronRight" size={13} className="shrink-0 text-faint opacity-0 transition-opacity group-hover/stat:opacity-100" />
      </span>
      <span className="mt-1 flex items-baseline gap-2">
        <b className="text-display-md leading-[1.2] font-semibold tracking-[-0.02em] tabular-nums"><CountUp value={value} format={format} /></b>
        {delta != null && delta !== 0 && (
          <span className={cn("rounded-full px-1.5 text-2xs font-semibold tabular-nums", good ? "bg-ok-soft text-ok" : "bg-danger-soft text-danger")}>
            {delta > 0 ? "↑" : "↓"} {Math.abs(delta)}%
          </span>
        )}
      </span>
      <span className={cn("truncate text-xs", bad ? "font-semibold text-danger" : "text-faint")}>{sub}</span>
      <Sparkline values={values} color={color} height={36} className="mt-3" />
    </Link>
  );
}

const LIVE_KEY = "pawabase.overview.live";

/**
 * The last requests through the gateway; each opens its trace in Activity. Quiet by default (refreshed every 10 seconds); with Live on it
 * is a tail of the API: new requests slide in every two seconds, and it pauses while the pointer is over the list so a row you are
 * reading does not move away.
 */
function RecentRequests({ env }) {
  const [live, setLive] = useState(() => { try { return localStorage.getItem(LIVE_KEY) === "1"; } catch { return false; } });
  const [hover, setHover] = useState(false);
  const paused = live && hover;
  const requests = useApi(`${envPath(env)}/requests`, { params: { limit: live ? 12 : 7 }, interval: live ? (hover ? 0 : 2000) : 10000 });
  const rows = requests.data?.data || [];
  const seen = useRef(null);
  const fresh = useMemo(() => (live ? freshKeys(seen.current, rows) : new Set()), [rows]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { seen.current = new Set(rows.map(rowKey)); }, [rows]);
  const toggle = () => {
    const next = !live;
    setLive(next);
    try { localStorage.setItem(LIVE_KEY, next ? "1" : "0"); } catch { /* storage off: it just won't be remembered */ }
  };
  // Beside the chart the list takes the chart's height and scrolls inside it, so more rows never stretch the board; stacked below it on
  // a narrow screen it has a height of its own.
  return (
    <div className="relative min-h-[460px] min-w-0 max-layout:min-h-0">
      <div className="absolute inset-0 flex min-h-0 flex-col max-layout:static">
      <Head title="Recent requests" actions={
        <>
          <button type="button" aria-pressed={live} onClick={toggle} title={live ? "Stop the live tail" : "Watch requests arrive as they happen"}
            className={cn("inline-flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium transition-colors", live ? "border-ok/30 bg-ok-soft text-ok" : "border-line bg-transparent text-muted hover:bg-hover hover:text-fg")}>
            <i className={cn("size-1.5 rounded-full", !live ? "bg-faint" : paused ? "bg-warn" : "hidden")} />{paused ? "Paused" : "Live"}
          </button>
          <More href={envHref(env, "logs")} />
        </>
      } />
      {requests.loading && !requests.data ? <Skeleton rows={3} /> : rows.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 px-inset py-10 text-center">
          <DotGlyph icon="pulse" size={52} />
          <p className="max-w-[240px] text-ui-sm text-muted">No requests yet. Calls through the gateway appear here as they happen.</p>
        </div>
      ) : (
        <ul className="min-h-0 flex-1 overflow-y-auto max-layout:max-h-[420px]" onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)} onFocus={() => setHover(true)} onBlur={() => setHover(false)}>
          {rows.map((r) => {
            const key = rowKey(r);
            const slow = Number(r.duration_ms) >= 1000;
            return (
              <li key={key} className={cn("border-b border-line last:border-b-0", fresh.has(key) ? "animate-arrive" : "animate-fade")}>
                <Row href={`${envHref(env, "logs")}${r.request_id ? `?request=${encodeURIComponent(r.request_id)}` : ""}`} title={`${r.method} ${r.path}`} className="grid grid-cols-[52px_minmax(0,1fr)_auto] items-center gap-x-2 gap-y-0.5 px-inset py-2.5 text-fg transition-colors hover:bg-hover">
                  <span className="font-mono text-2xs font-semibold text-muted">{r.method}</span>
                  <code className="min-w-0 truncate font-mono text-xs">{r.path}</code>
                  <Badge tone={statusTone(r.status)}>{r.status}</Badge>
                  <span className={cn("col-[2/-1] truncate text-caption", slow ? "font-medium text-warn" : "text-faint")}>{duration(r.duration_ms)}{slow ? " · slow" : ""} · {when(r.started_at)}</span>
                </Row>
              </li>
            );
          })}
        </ul>
      )}
      </div>
    </div>
  );
}

/** The environment's keys, or the way to make the first one: the standard titled card and table. */
function ApiKeys({ env, keys }) {
  const active = (keys.data?.data || []).filter((k) => k.active);
  const manage = <Link className={buttonClass("secondary", "sm")} href={envHref(env, "keys")}><Icon name="keys" size={14} /> {active.length ? "Manage keys" : "Create a key"}</Link>;
  return (
    <Card title="API keys" description="The keys this project accepts." actions={manage} flush>
      {keys.loading ? (
        <Skeleton rows={3} />
      ) : active.length === 0 ? (
        <div className="flex items-center gap-4 px-inset py-5 max-phone:flex-col max-phone:items-start">
          <DotGlyph icon="keys" size={44} />
          <div className="grid flex-1 gap-0.5">
            <b className="text-body font-semibold">No keys yet</b>
            <p className="text-ui-sm text-muted">Create one to call this project from an application.</p>
          </div>
        </div>
      ) : (
        <Table
          rows={active.slice(0, 6)}
          pageSize={6}
          columns={[
            { label: "Name", render: (k) => <b className="font-semibold">{k.name}</b> },
            { label: "Key", render: (k) => <code className="font-mono text-xs text-muted">{k.prefix}…</code> },
            { label: "Role", render: (k) => <Badge tone={k.role === "secret" ? "yellow" : "blue"}>{k.role}</Badge> },
            { label: "Last used", render: (k) => <span className="whitespace-nowrap text-muted">{k.last_used_at ? when(k.last_used_at) : "never"}</span> },
          ]}
        />
      )}
    </Card>
  );
}

function Legend({ items }) {
  return (
    <span className="ml-auto flex flex-wrap gap-3.5 text-xs text-muted">
      {items.map(([label, color]) => (
        <span key={label} className="inline-flex items-center gap-1.5"><i className="inline-block size-2.5 shrink-0 rounded-xs" style={{ background: color }} />{label}</span>
      ))}
    </span>
  );
}

/** The figure over the chart: the headline numbers of the chosen view. */
function Summary({ children }) {
  return <p className="mb-2 flex flex-wrap items-baseline gap-1.5 text-body text-muted [&_b]:text-fg [&_b:first-child]:text-display-sm [&_b]:font-bold-plus [&_b]:tracking-[-0.03em] [&_b:not(:first-child)]:text-heading">{children}</p>;
}

/* ── the page ──────────────────────────────────────────────────────────────────────────────────────────────────────── */

/** A request row: a link to its trace, or plain when the plan does not open requests. */
function Row({ href, children, ...props }) {
  return href ? <Link href={href} {...props}>{children}</Link> : <div {...props}>{children}</div>;
}


/* ── the services board ────────────────────────────────────────────────────────────────────────────────────────────── */

// What each service looks like on its tile.
const SERVICE_COLOURS = { tablo: "#5b5bd6", idhub: "#0e9fbc", storage_api: "#c98a1b", realtime: "#9b5de5", flowrun: "#d6456f", mail: "var(--color-series-5)", control: "#6b7280" };
const SERVICE_ICONS = { tablo: "database", idhub: "users", storage_api: "buckets", realtime: "realtime", flowrun: "flows", mail: "mail", control: "settings" };
const VIEWS = [["requests", "Requests"], ["latency", "Latency"], ["bandwidth", "Bandwidth"]];

/** Every service's last 24 hours, whether each is running, and the whole project's own series for the graph. */
function useBoard(env) {
  const [rows, setRows] = useState(null);
  const total = useTW(env, "/v1/overview", { minutes: 1440 });
  const compute = useTW(env, "/v1/compute", { minutes: 1440 });
  useEffect(() => {
    let alive = true;
    const load = async () => {
      const all = await Promise.all(PARTS.map(([key]) => tw(env, "/v1/overview", { params: { minutes: 1440, service: key } }).catch(() => null)));
      if (alive) setRows(PARTS.map(([key, name], i) => ({ key, name, data: all[i] })));
    };
    load();
    const timer = setInterval(load, 30000);
    return () => { alive = false; clearInterval(timer); };
  }, [env]);
  const running = (key) => (compute.data ? compute.data.services.find((x) => x.service === key)?.reporting : undefined);
  return { rows, running, total: total.data };
}

/** A service: an icon and its health, what it handled, how much failed, and its own trace. */
function ServiceTile({ row, up }) {
  const t = row.data?.totals;
  const dot = up === undefined ? "bg-faint" : up ? "bg-ok" : "bg-danger";
  return (
    <div className="flex min-w-0 flex-col gap-1 bg-surface px-inset pt-4 pb-3">
      <span className="flex items-center gap-2 text-ui-sm font-medium text-muted">
        <span className="relative grid size-7 shrink-0 place-items-center rounded-control border border-line text-fg"><Icon name={SERVICE_ICONS[row.key]} size={15} /><i className={cn("absolute -right-0.5 -bottom-0.5 size-2.5 rounded-full border-2 border-surface", dot)} /></span>
        <span className="truncate">{row.name}</span>
      </span>
      <b className="mt-1 text-display-sm leading-[1.2] font-semibold tracking-[-0.02em] tabular-nums">{t ? compact(t.requests) : "–"}</b>
      <span className={cn("truncate text-xs", t?.error_rate > 0.05 ? "font-semibold text-danger" : "text-faint")}>{t ? (t.requests ? `${percent(t.error_rate * 100)} failed · ${Math.round(t.p95_ms)} ms` : "no requests") : ""}</span>
      <Sparkline values={(row.data?.series || []).map((p) => p.requests)} color={SERVICE_COLOURS[row.key]} height={34} className="mt-2" />
    </div>
  );
}

/** The services as tiles, then one graph of the whole project (requests, latency or bandwidth), and the latest requests beside it. */
function ServiceBoard({ env }) {
  const engine = useEngine();
  const { rows, running, total } = useBoard(env);
  const [view, setView] = useState("requests");
  const series = (total?.series || []).map((p) => ({ ...p, ok: p.requests - p.client_errors - p.server_errors }));
  const step = total?.step_seconds || 3600;
  const t = total?.totals || {};
  return (
    <div className="overflow-hidden rounded-lg border border-line bg-surface">
      <div className={cn("grid gap-px border-b border-line bg-line max-wide:grid-cols-3 max-tablet:grid-cols-2", ["grid-cols-5", "grid-cols-6", "grid-cols-7"][hasFlowrun(engine) + hasMail(engine)])}>
        {(rows || PARTS.map(([key, name]) => ({ key, name }))).filter((r) => !engine.off.includes(r.key)).map((r) => <ServiceTile key={r.key} row={r} up={running(r.key)} />)}
      </div>
      <section className="grid grid-cols-[minmax(0,1fr)_380px] max-layout:grid-cols-1">
        <div className="flex min-w-0 flex-col border-r border-line max-layout:border-r-0 max-layout:border-b">
          <Head><Segmented options={VIEWS} value={view} onChange={setView} /></Head>
          <div className="flex min-h-[300px] flex-1 flex-col px-inset pt-4 pb-5">
            {view === "requests" && (
              <>
                <Summary><b>{compact(t.requests)}</b> requests · <b>{percent((t.error_rate || 0) * 100)}</b> server errors<Legend items={[["Requests", C.requests], ["4xx", C.client], ["5xx", C.errors]]} /></Summary>
                <Chart height="fill" stepSeconds={step} data={series} series={[
                  { key: "requests", label: "Requests", color: C.requests, type: "area" },
                  { key: "client_errors", label: "Refused (4xx)", color: C.client, type: "line", dashed: true },
                  { key: "server_errors", label: "Failed (5xx)", color: C.errors, type: "line" },
                ]} empty="No traffic in the last 24 hours. Requests appear here as they arrive." />
              </>
            )}
            {view === "latency" && (
              <>
                <Summary><b>{Math.round(t.p50_ms || 0)} ms</b> typical · <b>{Math.round(t.p95_ms || 0)} ms</b> slowest 5%<Legend items={[["Typical", "var(--color-faint)"], ["Slowest 5%", C.latency], ["Slowest 1%", C.client]]} /></Summary>
                <Chart height="fill" stepSeconds={step} data={series} format={(v) => `${compact(Math.round(v))} ms`} series={[
                  { key: "p50_ms", label: "Typical", color: "var(--color-faint)", type: "line" },
                  { key: "p95_ms", label: "Slowest 5%", color: C.latency, type: "line" },
                  { key: "p99_ms", label: "Slowest 1%", color: C.client, type: "line", dashed: true },
                ]} empty="No requests in the last 24 hours." />
              </>
            )}
            {view === "bandwidth" && (
              <>
                <Summary><b>{byteLabel((t.bytes_in || 0) + (t.bytes_out || 0))}</b> moved · {byteLabel(t.bytes_out || 0)} sent, {byteLabel(t.bytes_in || 0)} received<Legend items={[["Sent", C.bandwidthOut], ["Received", C.bandwidthIn]]} /></Summary>
                <Chart height="fill" stepSeconds={step} data={series} format={byteLabel} series={[
                  { key: "bytes_out", label: "Sent to clients", color: C.bandwidthOut, type: "area" },
                  { key: "bytes_in", label: "Received", color: C.bandwidthIn, type: "line" },
                ]} empty="No data moved in the last 24 hours." />
              </>
            )}
          </div>
        </div>
        <RecentRequests env={env} />
      </section>
    </div>
  );
}

export default function Overview({ runtime, envs, env, overview }) {
  const label = useProjectLabel(runtime, envs, env);
  const range = "24h";
  const custom = null;
  const [tab, setTab] = useState("traffic");
  const [stats, setStats] = useState(overview.analytics);
  const [loading, setLoading] = useState(false);
  const first = useRef(true);
  const keys = useApi(envPath(env, "/keys"));
  const gap = pageGap("traffic", useEngine()); // the board is made of the log service's figures

  useEffect(() => {
    let alive = true;
    async function load() {
      setLoading(true);
      try {
        const params = custom ? rangeParams(custom) : { range };
        const data = await get(`/analytics`, { params });
        if (alive) setStats(data);
      } catch {
        /* keep what's on screen */
      } finally {
        if (alive) setLoading(false);
      }
    }
    if (first.current) first.current = false;
    else load();
    const timer = custom ? null : setInterval(load, range === "1h" ? 30000 : 60000);
    return () => {
      alive = false;
      if (timer) clearInterval(timer);
    };
  }, [range, custom, env]);

  const s = stats?.summary || {};
  const p = stats?.previous || {};
  const series = stats?.series || [];
  const step = stats?.step_seconds || 3600;
  const stepName = step < 3600 ? `${Math.round(step / 60)} min` : step < 86400 ? `${step / 3600} h` : "day";
  const short = custom ? "range" : range;
  const span = custom ? (custom[0].getTime() === custom[1].getTime() ? formatDay(custom[0]) : `${formatDay(custom[0])} – ${formatDay(custom[1])}`) : RANGE_NAMES[range];
  const bytes = (x) => (x.bytes_in || 0) + (x.bytes_out || 0);
  const activity = envHref(env, "traffic");

  return (
    <Layout title={`${label.project} · ${label.env}`}>
      {/* The welcome: a greeting by name and what this page shows. Everything else lives on the device below. */}
      <div data-bleed className="flex flex-wrap items-end justify-between gap-x-10 gap-y-6 border-b border-line px-gutter pt-8 pb-7">
        <Greeting line={<>Here is how <b className="font-medium text-fg">{label.project}</b> is doing over the {span}.</>} />
      </div>

      {overview.problems?.length > 0 && (
        <Alert tone="warn">
          <b>Definitions with problems</b>
          <ul className="mt-1.5 list-disc pl-[18px]">{overview.problems.map((x, i) => <li key={i}>{typeof x === "string" ? x : JSON.stringify(x)}</li>)}</ul>
        </Alert>
      )}

      {gap ? <EmptyState title={gap.title}>{gap.why}</EmptyState> : <ServiceBoard env={env} />}

      <ApiKeys env={env} keys={keys} />
    </Layout>
  );
}
