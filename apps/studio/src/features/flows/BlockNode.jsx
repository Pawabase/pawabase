// A flow block on the canvas. Every block has its own face built from what it does and how it is set up: a trigger shows how the
// flow starts (the request, the schedule in words, the event), an If shows its rule and its two roads, a record block shows the
// verb and the table, a reply shows its status, an email who it goes to. A block is the design system's flat tray with its face on a
// raised panel (no gradients, no shadow on the tray). Families share a tone, carried by the icon alone, so a flow reads at a glance:
// triggers and AI in the brand orange, logic in blue, records and files in green, access in amber; list steps are compact pills.
import { Handle, Position } from "@xyflow/react";
import { createContext, useContext } from "react";
import { Icon } from "@/shared/components/icons";
import { cn } from "@/shared/ui";

export const BlocksContext = createContext({ byKey: {}, trace: {} });

// ── identity ────────────────────────────────────────────────────────────

const BLOCK_ICONS = {
  "auth.lookup": "users", "auth.require": "secrets", "auth.user": "users", "policy.check": "policies",
  "cache.delete": "trash", "cache.get": "import", "cache.invalidate": "refresh", "cache.set": "upload",
  "control.delay": "clock", "control.foreach": "refresh", "control.if": "gitBranch", "control.merge": "transformers",
  "control.noop": "flowBlock", "control.retry": "redo", "control.set": "braces", "control.stop": "x",
  "control.switch": "routes", "control.timeout": "status", "control.while": "refresh",
  "crypto.hash": "secrets", "json.parse": "braces", "json.stringify": "code", "math.calculate": "usage", "time.now": "clock",
  "transform.batch": "layers", "transform.filter": "search", "transform.flatten": "layers", "transform.group": "columns",
  "transform.map": "transformers", "transform.pick": "check", "transform.rename": "tag", "transform.slice": "columns",
  "transform.sort": "chevronsUpDown", "transform.summarize": "usage", "transform.template": "braces", "transform.unique": "check",
  "util.id": "keys", "validate.schema": "schemas",
  "event.emit": "events", "http.request": "globe", "secret.get": "keys", "webhook.send": "webhooks",
  "flow.call": "flows", "queue.flow": "jobs", "mail.send": "mail", "log.write": "audit", "metric.increment": "pulse",
  "realtime.publish": "realtime", "db.query": "database", "db.transaction": "schemas",
  "resource.create": "plus", "resource.delete": "trash", "resource.get": "eye", "resource.list": "table", "resource.update": "refresh",
  "error.raise": "x", "response.return": "send",
  "storage.delete": "trash", "storage.put": "upload", "storage.read": "eye", "storage.signed_url": "link",
  "trigger.event": "events", "trigger.http": "globe", "trigger.job": "jobs", "trigger.manual": "play",
  "trigger.realtime": "realtime", "trigger.resource": "resources", "trigger.schedule": "schedules", "trigger.webhook": "webhooks",
};
const CATEGORY_ICONS = {
  triggers: "bolt", control: "routes", resources: "resources", responses: "send", auth: "secrets", data: "transformers",
  code: "code", events: "events", jobs: "jobs", mail: "mail", storage: "storage", realtime: "realtime", cache: "refresh",
  integrations: "networking", observability: "observability", ai: "sparkle",
};
export function blockIcon(block) {
  if (!block) return "flowBlock";
  return BLOCK_ICONS[block.key] || CATEGORY_ICONS[block.category] || "flowBlock";
}

/** Each family's tone, a theme colour, so a flow reads at a glance. */
const FAMILY_TONE = {
  triggers: "var(--color-brand)", ai: "var(--color-brand)",
  control: "var(--color-info)", integrations: "var(--color-info)", events: "var(--color-info)", realtime: "var(--color-info)", jobs: "var(--color-info)", mail: "var(--color-info)",
  resources: "var(--color-ok)", storage: "var(--color-ok)",
  auth: "var(--color-warn)",
  data: "var(--color-muted)", cache: "var(--color-muted)", observability: "var(--color-muted)", code: "var(--color-muted)",
};
export const toneOf = (block) => FAMILY_TONE[block?.category] || "var(--color-muted)";
/** A block's own tone: its family's, except that a reply takes its status's colour and a failure is red. */
export function blockTone(block, config) {
  if (block?.key === "error.raise") return "var(--color-danger)";
  if (block?.key === "response.return") return statusTone(config?.status || 200);
  return toneOf(block);
}

export const FAMILY_NAME = {
  triggers: "Trigger", control: "Logic", resources: "Records", responses: "Reply", auth: "Access", data: "Data", events: "Events",
  jobs: "Flows", mail: "Mail", storage: "Files", realtime: "Realtime", cache: "Cache", integrations: "Integration",
  observability: "Observability", ai: "AI", code: "Code",
};

/** How an output reads: the road taken when things go right, the other road, a loop, or a failure. */
const PORT_TONE = {
  next: "var(--color-faint)", true: "var(--color-ok)", allowed: "var(--color-ok)", hit: "var(--color-ok)", each: "var(--color-info)",
  body: "var(--color-info)", attempt: "var(--color-info)", done: "var(--color-muted)", default: "var(--color-muted)",
  false: "var(--color-warn)", denied: "var(--color-warn)", miss: "var(--color-warn)", missing: "var(--color-warn)",
  anonymous: "var(--color-warn)", invalid: "var(--color-warn)", timeout: "var(--color-danger)", failed: "var(--color-danger)",
  error: "var(--color-danger)",
};
export const portTone = (handle) => PORT_TONE[handle] || "var(--color-muted)";

const COMPACT = new Set([
  "transform.batch", "transform.filter", "transform.flatten", "transform.group", "transform.map", "transform.pick", "transform.rename",
  "transform.slice", "transform.sort", "transform.summarize", "transform.template", "transform.unique", "json.parse", "json.stringify",
  "util.id", "time.now", "math.calculate", "crypto.hash", "control.noop", "control.set", "control.merge", "secret.get",
  "metric.increment", "cache.delete", "cache.invalidate",
]);
const TERMINAL = new Set(["response.return", "error.raise", "control.stop"]);

// ── reading config ──────────────────────────────────────────────────────

/** A template or reference made readable: `{{ steps.order.output.id }}` and `$input.id` become `steps.order.output.id`, `input.id`. */
function refOf(value) {
  if (typeof value !== "string") return null;
  const t = value.trim();
  const curly = /^\{\{\s*([^}|]+?)\s*(\|[^}]*)?\}\}$/.exec(t);
  if (curly) return curly[1];
  if (/^\$[a-z_]/i.test(t)) return t.slice(1);
  return null;
}
const short = (text, n = 46) => (text.length > n ? `${text.slice(0, n - 1)}…` : text);

/** One value as a chip: a reference in the brand's colour, text in quotes, anything else as compact JSON. */
function Val({ value, max = 40 }) {
  const ref = refOf(value);
  if (ref) return <code className="inline-block max-w-full truncate rounded-chip bg-brand-soft px-1.5 py-px align-middle font-mono text-2xs text-brand-fg">{short(ref, max)}</code>;
  if (typeof value === "string") {
    const mixed = /\{\{.*\}\}/.test(value);
    return <span className={cn("inline-block max-w-full truncate align-middle", mixed ? "font-mono text-2xs text-muted" : "text-fg")}>{mixed ? short(value, max) : `“${short(value, max)}”`}</span>;
  }
  if (value === undefined || value === null || value === "") return <span className="text-faint">—</span>;
  const text = typeof value === "object" ? JSON.stringify(value) : String(value);
  return <code className="inline-block max-w-full truncate align-middle font-mono text-2xs text-muted">{short(text, max)}</code>;
}

const OPS = { eq: "=", ne: "≠", neq: "≠", gt: ">", gte: "≥", lt: "<", lte: "≤", in: "is one of", contains: "contains", startswith: "starts with", endswith: "ends with", matches: "matches" };
/** A condition as a sentence of chips: {"eq": [a, b]} → a = b; {"truthy": a} → a is set; and/or join the parts. */
function Rule({ condition, depth = 0 }) {
  if (!condition || typeof condition !== "object" || depth > 2) return <Val value={condition} />;
  const [[op, arg] = []] = Object.entries(condition);
  if (op === "and" || op === "or") {
    const parts = Array.isArray(arg) ? arg : [];
    return (
      <span className="flex flex-col gap-1">
        {parts.slice(0, 3).map((part, i) => (
          <span key={i} className="flex min-w-0 items-center gap-1.5">
            {i > 0 && <b className="text-3xs font-semibold tracking-[0.06em] text-faint uppercase">{op}</b>}
            <Rule condition={part} depth={depth + 1} />
          </span>
        ))}
        {parts.length > 3 && <span className="text-2xs text-faint">+{parts.length - 3} more</span>}
      </span>
    );
  }
  if (op === "not") return <span className="flex min-w-0 items-center gap-1.5"><b className="text-3xs tracking-[0.06em] text-faint uppercase">not</b><Rule condition={arg} depth={depth + 1} /></span>;
  if (op === "truthy" || op === "exists") return <span className="flex min-w-0 items-center gap-1.5"><Val value={arg} /><span className="shrink-0 text-muted">is set</span></span>;
  if (op === "falsy" || op === "missing") return <span className="flex min-w-0 items-center gap-1.5"><Val value={arg} /><span className="shrink-0 text-muted">is empty</span></span>;
  if (OPS[op] && Array.isArray(arg)) {
    return (
      <span className="flex min-w-0 items-center gap-1.5">
        <Val value={arg[0]} max={24} />
        <b className="shrink-0 font-mono text-xs font-semibold text-info">{OPS[op]}</b>
        <Val value={arg[1]} max={20} />
      </span>
    );
  }
  return <Val value={condition} />;
}

const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
/** A schedule in words where it is a common one; otherwise the cron itself. */
function scheduleText({ cron, every } = {}) {
  if (every) {
    const s = Number(every);
    if (s % 86400 === 0) return s === 86400 ? "Every day" : `Every ${s / 86400} days`;
    if (s % 3600 === 0) return s === 3600 ? "Every hour" : `Every ${s / 3600} hours`;
    if (s % 60 === 0) return s === 60 ? "Every minute" : `Every ${s / 60} minutes`;
    return `Every ${s} seconds`;
  }
  if (!cron) return "Not set";
  const [m, h, dom, mon, dow] = String(cron).trim().split(/\s+/);
  const at = /^\d+$/.test(m) && /^\d+$/.test(h) ? `${h.padStart(2, "0")}:${m.padStart(2, "0")}` : null;
  if (/^\*\/\d+$/.test(m) && h === "*") return `Every ${m.slice(2)} minutes`;
  if (m === "0" && /^\*\/\d+$/.test(h)) return `Every ${h.slice(2)} hours`;
  if (/^\d+$/.test(m) && h === "*" && dom === "*" && dow === "*") return m === "0" ? "Every hour" : `Every hour at :${m.padStart(2, "0")}`;
  if (at && dom === "*" && mon === "*" && dow === "*") return `Every day at ${at}`;
  if (at && dom === "*" && mon === "*" && /^\d$/.test(dow)) return `${DAYS[Number(dow) % 7]}s at ${at}`;
  if (at && dom === "*" && mon === "*" && dow === "1-5") return `Weekdays at ${at}`;
  if (at && /^\d+$/.test(dom) && mon === "*" && dow === "*") return `Monthly on day ${dom} at ${at}`;
  return cron;
}

const METHOD_TONE = { GET: "var(--color-info)", POST: "var(--color-ok)", PUT: "var(--color-warn)", PATCH: "var(--color-warn)", DELETE: "var(--color-danger)" };
function Method({ method = "GET" }) {
  const m = String(method).toUpperCase();
  return <b className="shrink-0 rounded-chip px-1.5 py-px font-mono text-3xs font-bold tracking-[0.04em]" style={{ color: METHOD_TONE[m] || "var(--color-muted)", background: `color-mix(in srgb, ${METHOD_TONE[m] || "var(--color-muted)"} 15%, transparent)` }}>{m}</b>;
}

/** A row of the face: a quiet label and its value. */
function Row({ label, children }) {
  return (
    <div className="flex min-w-0 items-center gap-2 text-caption">
      <span className="w-[54px] shrink-0 text-2xs text-faint">{label}</span>
      <span className="flex min-w-0 flex-1 items-center gap-1.5 overflow-hidden">{children}</span>
    </div>
  );
}

const VERBS = {
  "resource.create": ["Create", "var(--color-ok)"], "resource.get": ["Get", "var(--color-info)"], "resource.list": ["List", "var(--color-info)"],
  "resource.update": ["Update", "var(--color-warn)"], "resource.delete": ["Delete", "var(--color-danger)"],
  "storage.put": ["Store", "var(--color-ok)"], "storage.read": ["Read", "var(--color-info)"], "storage.delete": ["Delete", "var(--color-danger)"],
  "storage.signed_url": ["Link", "var(--color-info)"],
};
/** A record or file block's headline: the verb as a coloured tag and the table or bucket it works on. */
function Target({ verb, tone, name, icon }) {
  return (
    <div className="flex min-w-0 items-center gap-2">
      <b className="shrink-0 rounded-chip px-1.5 py-px text-3xs font-bold tracking-[0.04em] uppercase" style={{ color: tone, background: `color-mix(in srgb, ${tone} 15%, transparent)` }}>{verb}</b>
      <Icon name={icon} size={13} className="shrink-0 text-faint" />
      <span className="truncate font-mono text-xs text-fg">{name || "—"}</span>
    </div>
  );
}

/** Fields of an object as small keys: what a record is written with, what a reply sends back. */
function Keys({ value, empty = "nothing" }) {
  const keys = value && typeof value === "object" && !Array.isArray(value) ? Object.keys(value) : [];
  if (!keys.length) return <Val value={value ?? empty} />;
  return (
    <span className="flex min-w-0 flex-wrap gap-1">
      {keys.slice(0, 4).map((k) => <span key={k} className="rounded-chip border border-line-strong px-1.5 font-mono text-3xs leading-[16px] text-muted">{k}</span>)}
      {keys.length > 4 && <span className="text-3xs leading-[16px] text-faint">+{keys.length - 4}</span>}
    </span>
  );
}

function statusTone(status) {
  const s = Number(status);
  if (s >= 500) return "var(--color-danger)";
  if (s >= 400) return "var(--color-warn)";
  if (s >= 300) return "var(--color-info)";
  return "var(--color-ok)";
}

/** The face: the part of the block that says what it does, built from its config. */
function Face({ block, config: c = {} }) {
  const key = block.key;
  switch (key) {
    // triggers
    case "trigger.http":
      return c.path
        ? <div className="flex min-w-0 items-center gap-2"><Method method={c.method || "POST"} /><span className="truncate font-mono text-xs text-fg">{c.path}</span></div>
        : <div className="flex min-w-0 items-center gap-2"><Method method={c.method || "POST"} /><span className="truncate text-caption text-muted">at /flows/v1/…</span></div>;
    case "trigger.schedule":
      return (
        <div className="flex items-center gap-2.5">
          <svg viewBox="0 0 24 24" className="size-7 shrink-0" aria-hidden="true">
            <circle cx="12" cy="12" r="10" fill="none" stroke="var(--color-line-hover)" strokeWidth="1.5" />
            {Array.from({ length: 12 }, (_, i) => <circle key={i} cx={12 + 7.8 * Math.cos((i / 12) * Math.PI * 2)} cy={12 + 7.8 * Math.sin((i / 12) * Math.PI * 2)} r=".7" fill="var(--color-faint)" />)}
            <path d="M12 12V6.8M12 12l3.6 2.2" stroke="var(--color-brand)" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
          <div className="min-w-0"><b className="block truncate text-ui font-semibold text-fg">{scheduleText(c)}</b>{c.cron && scheduleText(c) !== c.cron && <code className="font-mono text-3xs text-faint">{c.cron}</code>}</div>
        </div>
      );
    case "trigger.event":
      return <div className="flex min-w-0 items-center gap-2"><span className="text-2xs text-faint">when</span><code className="truncate rounded-chip border border-line-strong px-1.5 font-mono text-caption leading-5 text-fg">{c.event || "—"}</code></div>;
    case "trigger.resource":
      return (
        <div className="flex min-w-0 flex-col gap-1.5">
          <div className="flex min-w-0 items-center gap-1.5"><Icon name="table" size={13} className="text-faint" /><span className="truncate font-mono text-xs text-fg">{c.resource || "—"}</span></div>
          <div className="flex gap-1">{(c.operations?.length ? c.operations : ["created", "updated", "deleted"]).map((op) => <span key={op} className="rounded-full bg-hover px-2 text-3xs leading-[18px] text-muted">{op}</span>)}</div>
        </div>
      );
    case "trigger.webhook":
      return <Row label="hook"><code className="truncate font-mono text-caption text-fg">/{c.hook || "…"}</code></Row>;
    case "trigger.realtime":
      return <Row label="channel"><code className="truncate font-mono text-caption text-fg">{c.channel || "—"}</code></Row>;
    case "trigger.job":
      return <Row label="queue"><span className="truncate text-fg">{c.queue || "default"}</span></Row>;
    case "trigger.manual":
      return <div className="flex items-center gap-2 text-caption text-muted"><span className="grid size-5 place-items-center rounded-full bg-brand-soft text-brand"><Icon name="play" size={10} /></span>Run from Studio, the API or another flow</div>;

    // logic
    case "control.if":
    case "control.while":
      return <div className="rounded-control border border-line bg-sunken px-2 py-1.5 text-caption">{key === "control.while" && <span className="mr-1 text-3xs text-faint">while</span>}<Rule condition={c.condition} /></div>;
    case "control.switch":
      return <Row label="on"><Val value={c.value} /></Row>;
    case "control.foreach":
      return <Row label="each of"><Val value={c.items} /></Row>;
    case "control.delay":
      return <div className="flex items-baseline gap-1.5"><b className="font-mono text-lead font-semibold tracking-[-0.02em] text-fg tabular-nums">{c.seconds ?? "—"}</b><span className="text-2xs text-muted">seconds, then carry on</span></div>;
    case "control.timeout":
      return <div className="flex items-baseline gap-1.5"><span className="text-2xs text-muted">give up after</span><b className="font-mono text-heading font-semibold text-fg tabular-nums">{c.seconds ?? "—"}s</b></div>;
    case "control.retry":
      return <div className="flex items-center gap-1.5">{Array.from({ length: Math.min(Number(c.attempts || 3), 10) }, (_, i) => <i key={i} className="size-2 rounded-full" style={{ background: i === 0 ? "var(--color-info)" : "color-mix(in srgb, var(--color-info) 35%, transparent)" }} />)}<span className="ml-1 text-2xs text-muted">up to {c.attempts || 3} tries</span></div>;

    // records and SQL
    case "resource.create": case "resource.get": case "resource.list": case "resource.update": case "resource.delete": {
      const [verb, tone] = VERBS[key];
      return (
        <div className="flex min-w-0 flex-col gap-1.5">
          <Target verb={verb} tone={tone} name={c.resource} icon="table" />
          {(key === "resource.get" || key === "resource.update" || key === "resource.delete") && <Row label="id"><Val value={c.id} /></Row>}
          {(key === "resource.create" || key === "resource.update") && <Row label="with"><Keys value={c.data} /></Row>}
          {key === "resource.list" && (c.filters || c.sort) && <Row label={c.filters ? "where" : "sort"}>{c.filters ? <Keys value={c.filters} /> : <code className="font-mono text-2xs text-muted">{c.sort}</code>}</Row>}
        </div>
      );
    }
    case "db.query":
      return <div className="rounded-control border border-line bg-sunken px-2 py-1.5"><code className="line-clamp-3 font-mono text-2xs leading-[1.5] break-words text-muted">{sqlLine(c.sql)}</code></div>;
    case "db.transaction":
      return <Row label="steps"><span className="text-fg">{Array.isArray(c.operations) ? `${c.operations.length} operations, all or none` : "all or none"}</span></Row>;

    // files
    case "storage.put": case "storage.read": case "storage.delete": case "storage.signed_url": {
      const [verb, tone] = VERBS[key];
      return <div className="flex min-w-0 flex-col gap-1.5"><Target verb={verb} tone={tone} name={c.bucket} icon="buckets" /><Row label="file"><Val value={c.key} /></Row></div>;
    }

    // replies
    case "response.return":
      return (
        <div className="flex min-w-0 items-center gap-2.5">
          <b className="shrink-0 rounded-control px-2 py-0.5 font-mono text-heading font-bold tabular-nums" style={{ color: statusTone(c.status || 200), background: `color-mix(in srgb, ${statusTone(c.status || 200)} 14%, transparent)` }}>{c.status || 200}</b>
          <Keys value={c.body} empty="empty body" />
        </div>
      );
    case "error.raise":
      return (
        <div className="flex min-w-0 flex-col gap-1">
          <div className="flex min-w-0 items-center gap-2"><b className="shrink-0 rounded-control bg-danger-soft px-2 py-0.5 font-mono text-ui font-bold text-danger tabular-nums">{c.status || 400}</b><code className="truncate font-mono text-2xs text-muted">{c.code || "error"}</code></div>
          {c.message && <span className="line-clamp-2 text-caption leading-snug text-fg">{c.message}</span>}
        </div>
      );

    // access
    case "auth.require":
      return <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-caption"><span className="text-muted">signed in</span>{c.role && <><span className="text-faint">as</span><span className="rounded-full bg-warn-soft px-2 text-2xs leading-[18px] text-warn">{c.role}</span></>}{c.permission && <span className="rounded-full border border-line-strong px-2 text-2xs leading-[18px] text-muted">{c.permission}</span>}</div>;
    case "auth.user":
      return <span className="text-caption text-muted">The person calling, or <span className="text-warn">anonymous</span></span>;
    case "auth.lookup":
      return <Row label="user"><Val value={c.user_id} /></Row>;
    case "policy.check":
      return <Row label="policy">{typeof c.policy === "string" ? <span className="truncate rounded-full bg-warn-soft px-2 text-2xs leading-[18px] text-warn">{c.policy}</span> : <Rule condition={c.policy} />}</Row>;
    case "validate.schema": {
      const fields = Array.isArray(c.fields) ? c.fields : [];
      return (
        <div className="flex min-w-0 flex-col gap-1">
          {fields.slice(0, 3).map((f) => <div key={f.name} className="flex min-w-0 items-center gap-1.5 text-2xs"><code className="truncate font-mono text-fg">{f.name}</code><span className="text-faint">{f.type}</span>{f.required && <i className="size-1 rounded-full bg-warn" title="required" />}</div>)}
          {fields.length > 3 && <span className="text-2xs text-faint">+{fields.length - 3} more fields</span>}
        </div>
      );
    }

    // messages out
    case "mail.send":
      return (
        <div className="flex min-w-0 flex-col gap-1.5">
          <Row label="to"><Val value={c.to} /></Row>
          {c.template ? <Row label="template"><span className="truncate rounded-chip bg-info-soft px-1.5 text-2xs leading-[18px] text-info">{c.template}</span></Row> : <Row label="subject"><Val value={c.subject} /></Row>}
        </div>
      );
    case "http.request": {
      let host = c.url || "";
      try { host = new URL(c.url).host + new URL(c.url).pathname; } catch { /* a template */ }
      return <div className="flex min-w-0 items-center gap-2"><Method method={c.method || "GET"} /><span className="truncate font-mono text-caption text-fg">{refOf(c.url) ? <Val value={c.url} /> : host || "—"}</span></div>;
    }
    case "webhook.send": case "event.emit":
      return <div className="flex min-w-0 items-center gap-2"><span className="text-2xs text-faint">{key === "event.emit" ? "emit" : "send"}</span><code className="truncate rounded-chip border border-line-strong px-1.5 font-mono text-caption leading-5 text-fg">{c.event || "—"}</code></div>;
    case "realtime.publish":
      return <div className="flex min-w-0 flex-col gap-1.5"><Row label="channel"><code className="truncate font-mono text-caption text-fg">{c.channel || "—"}</code></Row>{c.event && c.event !== "message" && <Row label="event"><span className="text-fg">{c.event}</span></Row>}</div>;
    case "flow.call": case "queue.flow":
      return (
        <div className="flex min-w-0 items-center gap-2">
          <span className="grid size-6 shrink-0 place-items-center rounded-control border border-line-strong text-info"><Icon name="flows" size={12} /></span>
          <span className="truncate font-mono text-xs text-fg">{c.flow || "—"}</span>
          {key === "queue.flow" && <span className="shrink-0 text-2xs text-faint">{c.delay ? `in ${c.delay}s` : "in the background"}</span>}
        </div>
      );
    case "log.write":
      return <div className="flex min-w-0 items-center gap-2"><span className="shrink-0 rounded-chip px-1.5 font-mono text-3xs leading-[18px] font-bold uppercase" style={{ color: c.level === "error" ? "var(--color-danger)" : c.level === "warning" ? "var(--color-warn)" : "var(--color-muted)", background: "var(--color-hover)" }}>{c.level || "info"}</span><span className="truncate text-caption text-fg">{c.message || "—"}</span></div>;

    // cache
    case "cache.get": case "cache.set":
      return <div className="flex min-w-0 flex-col gap-1.5"><Row label="key"><Val value={c.key} /></Row>{key === "cache.set" && <Row label="keep">{c.ttl ?? 300}s</Row>}</div>;

    default:
      return null;
  }
}
function sqlLine(sql) {
  if (!sql) return "—";
  return String(sql).replace(/\s+/g, " ").trim();
}

/** A compact block's one line: what it does to the list or value, in a few words. */
function compactText(block, c = {}) {
  switch (block.key) {
    case "transform.sort": return `by ${c.field || "…"} ${c.descending ? "↓" : "↑"}`;
    case "transform.filter": return "where the rule holds";
    case "transform.pick": return Array.isArray(c.fields) ? c.fields.slice(0, 3).join(", ") + (c.fields.length > 3 ? "…" : "") : "fields";
    case "transform.group": return `by ${c.field || "…"}`;
    case "transform.slice": return c.limit ? `${c.offset || 0}–${(c.offset || 0) + c.limit}` : `from ${c.offset || 0}`;
    case "transform.batch": return `in ${c.size || "…"}s`;
    case "transform.summarize": return [c.operation, c.field && `of ${c.field}`, c.group_by && `by ${c.group_by}`].filter(Boolean).join(" ");
    case "transform.unique": return c.field ? `by ${c.field}` : "";
    case "math.calculate": return c.operation || "";
    case "time.now": return c.offset_seconds ? `${c.offset_seconds > 0 ? "+" : ""}${humanSeconds(c.offset_seconds)}` : "now";
    case "util.id": return c.kind || "uuid";
    case "crypto.hash": return c.algorithm || "sha256";
    case "secret.get": return c.name ? `${c.name} ••••` : "";
    case "metric.increment": return c.name ? `${c.name} +${c.value ?? 1}` : "";
    case "cache.invalidate": return Array.isArray(c.tags) ? c.tags.join(", ") : "";
    case "cache.delete": return refOf(c.key) || c.key || "";
    case "control.set": return c.values && typeof c.values === "object" ? Object.keys(c.values).slice(0, 3).join(", ") : "";
    default: return "";
  }
}
function humanSeconds(s) {
  const a = Math.abs(s);
  if (a % 86400 === 0) return `${a / 86400}d`;
  if (a % 3600 === 0) return `${a / 3600}h`;
  if (a % 60 === 0) return `${a / 60}m`;
  return `${a}s`;
}

// ── outputs ─────────────────────────────────────────────────────────────

export function blockHandles(block, config) {
  let handles = [...(block.handles || ["next"])];
  if (handles.includes("*")) {
    // Switch-like blocks follow a handle per case, named by the config.
    const cases = config?.cases;
    const names = Array.isArray(cases) ? cases.map(String) : Object.keys(cases || {});
    handles = [...names, "default"];
  }
  return handles;
}

/** The roads out of a block, along its bottom: one quiet dot for "next", labelled tabs when there is a choice. */
function Ports({ handles }) {
  if (!handles.length) return null;
  if (handles.length === 1 && handles[0] === "next") {
    return <Handle id="next" type="source" position={Position.Bottom} className="fb-port" style={{ "--port": portTone("next") }} />;
  }
  return (
    <div className="pointer-events-none absolute inset-x-3 -bottom-[11px] flex justify-around">
      {handles.map((h) => (
        <span key={h} className="pointer-events-auto relative flex flex-col items-center">
          <span className="rounded-full border bg-canvas px-2 font-mono text-3xs leading-[18px]" style={{ color: portTone(h), borderColor: `color-mix(in srgb, ${portTone(h)} 40%, transparent)` }}>{h}</span>
          <Handle id={h} type="source" position={Position.Bottom} className="fb-port" style={{ "--port": portTone(h) }} />
        </span>
      ))}
    </div>
  );
}

// ── the block ───────────────────────────────────────────────────────────

export function BlockNode({ id, data, selected }) {
  const { byKey, trace } = useContext(BlocksContext);
  const block = byKey[data.block] || { key: data.block, title: data.block, handles: ["next"], trigger: false, category: "" };
  const handles = blockHandles(block, data.config).filter((h) => h !== "error");
  const state = trace[id];
  const tone = blockTone(block, data.config);
  const title = data.label || block.title;
  const terminal = TERMINAL.has(block.key);
  const status = state && (
    <span className={cn("absolute -top-2 -right-2 z-[2] grid size-5 place-items-center rounded-full border-2 border-canvas", state === "failed" ? "bg-danger text-canvas" : "bg-ok text-canvas")} title={state === "failed" ? "Failed in the last run" : "Ran in the last run"}>
      <Icon name={state === "failed" ? "x" : "check"} size={10} />
    </span>
  );
  const ring = cn(selected ? "ring-2 ring-brand ring-offset-2 ring-offset-canvas" : state === "failed" ? "ring-1 ring-danger" : state === "ran" ? "ring-1 ring-ok/60" : "");
  const errorPort = !block.trigger && !terminal && (
    <Handle id="error" type="source" position={Position.Right} className="fb-port fb-error" style={{ "--port": portTone("error"), top: 22 }} title="error: where this goes when it fails" />
  );

  // Stop: a small closed end, nothing after it.
  if (block.key === "control.stop") {
    return (
      <div className={cn("relative flex items-center gap-2 rounded-full border border-edge bg-surface py-1.5 pr-4 pl-1.5", ring)}>
        <Handle type="target" position={Position.Top} className="fb-port fb-in" />
        <span className="grid size-6 place-items-center rounded-full bg-panel text-muted shadow-panel"><Icon name="x" size={12} /></span>
        <b className="text-ui-sm font-semibold text-fg">{title}</b>
        {status}
      </div>
    );
  }

  // List and value steps: a compact pill, so the blocks that matter stand out.
  if (COMPACT.has(block.key)) {
    const line = compactText(block, data.config);
    return (
      <div className={cn("relative flex w-[212px] items-center gap-2 rounded-lg border border-edge bg-surface p-1.5", ring)}>
        <Handle type="target" position={Position.Top} className="fb-port fb-in" />
        <span className="grid size-7 shrink-0 place-items-center rounded-control bg-panel text-muted shadow-panel"><Icon name={blockIcon(block)} size={14} /></span>
        <span className="flex min-w-0 flex-col leading-tight">
          <b className="truncate text-ui-sm font-semibold text-fg">{title}</b>
          {line && <span className="truncate font-mono text-2xs text-faint">{line}</span>}
        </span>
        <span className="ml-auto shrink-0 self-start font-mono text-3xs text-faint">{id}</span>
        <Ports handles={handles} />
        {errorPort}
        {status}
      </div>
    );
  }

  const branching = handles.length > 1 || (handles.length === 1 && handles[0] !== "next");
  return (
    <div className={cn("relative w-[256px]", block.trigger && "pt-[18px]", branching && "pb-[14px]")} style={{ "--tone": tone }}>
      {block.trigger && (
        <span className="absolute top-0 left-3 z-[1] inline-flex items-center gap-1 rounded-t-[8px] bg-brand px-2 py-[3px] text-3xs font-bold tracking-[0.06em] text-on-brand uppercase">
          <Icon name="bolt" size={10} />Starts the flow
        </span>
      )}
      <div className={cn("relative border border-edge bg-surface p-1", block.trigger ? "rounded-lg rounded-tl-[4px]" : "rounded-lg", ring)}>
        <div className="flex items-center gap-2.5 px-2 pt-1.5 pb-2.5">
          <span className="grid size-8 shrink-0 place-items-center rounded-control bg-panel shadow-panel" style={{ color: "var(--tone)" }}>
            <Icon name={blockIcon(block)} size={16} />
          </span>
          <span className="flex min-w-0 flex-1 flex-col leading-tight">
            <b className="truncate text-body font-semibold tracking-[-0.01em] text-fg">{title}</b>
            <span className="truncate text-2xs text-faint">{FAMILY_NAME[block.category] || "Block"}{data.label && data.label !== block.title ? ` · ${block.title}` : ""}</span>
          </span>
          <span className="shrink-0 self-start rounded-chip bg-hover px-1.5 font-mono text-3xs leading-4 text-faint" title="Refer to its output as steps.{id}">{id}</span>
        </div>
        <FaceFrame block={block} config={data.config} />
      </div>
      {!block.trigger && <Handle type="target" position={Position.Top} className="fb-port fb-in" style={{ top: 0 }} />}
      <Ports handles={handles} />
      {errorPort}
      {status}
    </div>
  );
}

function FaceFrame({ block, config }) {
  const face = Face({ block, config: config || {} });
  if (!face) {
    return <div className="relative rounded-card bg-panel px-3 py-2 text-2xs text-faint shadow-panel">{block.description ? block.description.replace(/``/g, "") : block.key}</div>;
  }
  return <div className="relative rounded-card bg-panel px-3 py-2.5 shadow-panel">{face}</div>;
}
