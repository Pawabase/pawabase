import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button, DotSpinner, Segmented, cn, useToast } from "@/shared/ui";
import { Icon } from "@/shared/components/icons";
import { fn } from "@/app/cloud/pawabase";
import { envPath, useApi } from "@/app/core/api";
import { Sheet } from "@/shared/components/ui";
import { Link, orgSlug, router, usePage } from "@/app/core/nav";
import { envHref } from "@/app/shell/Layout";
import { BuilderAvatar, useBuilderMood, useGreeting } from "@/features/pawa/components/BuilderAvatar";
import { Reply } from "@/features/pawa/components/Reply";

/**
 * The builder: Pawabase's own AI, docked on the right of Studio. People describe what they want; it builds tables, policies,
 * flows and routes in this environment. In Ask mode each batch of changes waits for a yes; in Auto it goes ahead; in Plan it only
 * proposes. Every change it made is listed with what it did, and can be undone. The conversation lives on the server, so this panel
 * only polls it.
 */

/** Ask for Pawa from anywhere: Studio opens its page. */
export const toggleBuilder = () => window.dispatchEvent(new Event("pawabase:builder"));

const MODES = [
  ["ask", "Ask"],
  ["auto", "Auto"],
  ["plan", "Plan"],
];
const MODE_HINT = {
  ask: "Each set of changes waits for your yes.",
  auto: "Changes are made as it goes. You can undo each one.",
  plan: "It only looks and proposes. Nothing changes.",
};
const KIND = {
  resources: ["table", "table"],
  policies: ["policies", "policy"],
  flows: ["flows", "flow"],
  routes: ["routes", "route"],
  buckets: ["buckets", "bucket"],
  "mail-templates": ["mail", "email template"],
  schedules: ["schedules", "schedule"],
  subscriptions: ["subscriptions", "subscription"],
  webhooks: ["webhooks", "webhook"],
  schemas: ["schemas", "schema"],
};
const VERB = { create: "Add", update: "Change", delete: "Remove" };
const DONE = { create: "Added", update: "Changed", delete: "Removed" };
const STARTERS = [
  ["check", "Todo app", "A todo app: tasks people sign in to keep, only seeing their own."],
  ["book", "Blog", "A blog: posts with comments, anyone reads, authors edit their own."],
  ["schedules", "Event bookings", "Bookings for events, refusing when an event is full, with an email on booking."],
  ["clock", "A weekly job", "Every Monday at 9:00, sum up last week's new signups and orders in a short note."],
];
/** What the header says under the title, by mood. */
const STATUS = { working: "Working…", asking: "Waiting for your yes", happy: "Done", idle: "Ready", hello: "Ready" };
const POLL_MS = 1500;

/** Where the floating panel was left, kept per browser. ``null``: its home on the right. */
const PLACE_KEY = "pawabase.builder.place";
const MARGIN = 12;
const readPlace = () => {
  try { const v = JSON.parse(localStorage.getItem(PLACE_KEY) || "null"); return v && Number.isFinite(v.x) && Number.isFinite(v.y) ? v : null; } catch { return null; }
};
const keepPlace = (place) => {
  try { place ? localStorage.setItem(PLACE_KEY, JSON.stringify(place)) : localStorage.removeItem(PLACE_KEY); } catch { /* fine without */ }
};
/** *place* moved back inside the window, so a panel dragged to an edge (or a window made smaller) never ends up out of reach. */
const inside = (place, box) => {
  if (!place || !box) return place;
  const maxX = Math.max(MARGIN, window.innerWidth - box.width - MARGIN);
  const maxY = Math.max(MARGIN, window.innerHeight - box.height - MARGIN);
  return { x: Math.min(Math.max(MARGIN, place.x), maxX), y: Math.min(Math.max(MARGIN, place.y), maxY) };
};

/**
 * Dragging the panel by its header. Returns the panel's ref, its position style, and the header's pointer handlers. Buttons in the
 * header still click; a double click on the header sends the panel home.
 */
function useFloating() {
  const panel = useRef(null);
  const [place, setPlace] = useState(readPlace);
  const drag = useRef(null);
  useEffect(() => {
    const fit = () => setPlace((p) => inside(p, panel.current?.getBoundingClientRect()));
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, []);
  const onPointerDown = (e) => {
    if (e.button !== 0 || e.target.closest("button, a, input, textarea, select")) return;
    const box = panel.current?.getBoundingClientRect();
    if (!box) return;
    drag.current = { dx: e.clientX - box.left, dy: e.clientY - box.top };
    e.currentTarget.setPointerCapture(e.pointerId);
    e.preventDefault();
  };
  const onPointerMove = (e) => {
    if (!drag.current) return;
    setPlace(inside({ x: e.clientX - drag.current.dx, y: e.clientY - drag.current.dy }, panel.current?.getBoundingClientRect()));
  };
  const onPointerUp = (e) => {
    if (!drag.current) return;
    drag.current = null;
    e.currentTarget.releasePointerCapture?.(e.pointerId);
    setPlace((p) => { keepPlace(p); return p; });
  };
  const onDoubleClick = (e) => {
    if (e.target.closest("button, a")) return;
    keepPlace(null);
    setPlace(null);
  };
  const style = place ? { left: place.x, top: place.y } : { right: 16, top: 64 };
  return { panel, style, dragging: !!drag.current, handlers: { onPointerDown, onPointerMove, onPointerUp, onPointerCancel: onPointerUp, onDoubleClick } };
}

const remembered = (env) => {
  try { return localStorage.getItem(`pawabase.builder.${env}`) || null; } catch { return null; }
};
export const remember = (env, id) => {
  try { id ? localStorage.setItem(`pawabase.builder.${env}`, id) : localStorage.removeItem(`pawabase.builder.${env}`); } catch { /* fine without */ }
};

/** One described line of a change, sorted into what it is: a column, an operation of the API, a warning, or a plain note. */
export function readLine(line) {
  const column = line.match(/^([+~-]) ([A-Za-z0-9_]+)(?: \((.*)\))?(.*)$/);
  if (column) {
    const [type = "", ...rest] = (column[3] || "").split(", ");
    return { kind: "column", sign: column[1], name: column[2], type, extra: [rest.join(", "), column[4].trim().replace(/^\((.*)\)$/, "$1")].filter(Boolean).join(" · ") };
  }
  const api = line.match(/^api ([a-z_]+): (on, (.*)|off)$/);
  if (api) return { kind: "api", op: api[1], who: api[2] === "off" ? "off" : api[3] };
  if (line.startsWith("warning:")) return { kind: "warning", text: line.slice(8).trim() };
  return { kind: "note", text: line };
}

const group = "px-3 py-2";
const label = "mb-1 block text-xs text-faint";

/** What a change contains, on a raised panel: its columns, then who may use its API, then anything else. */
function ChangeLines({ lines, failed }) {
  if (!lines?.length) return null;
  const read = failed ? lines.map((text) => ({ kind: "note", text })) : lines.map(readLine);
  const columns = read.filter((l) => l.kind === "column");
  const api = read.filter((l) => l.kind === "api");
  const rest = read.filter((l) => l.kind === "note" || l.kind === "warning");
  return (
    <div className="mt-1.5 divide-y divide-line rounded-control bg-panel shadow-panel">
      {columns.length > 0 && (
        <div className={group}>
          <span className={label}>Columns</span>
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {columns.map((c, i) => (
              <li key={i} className="flex items-baseline gap-2 text-ui-sm">
                <span className={cn("min-w-0 font-mono text-xs break-words", c.sign === "-" ? "text-faint line-through" : "text-fg")}>{c.name}</span>
                {c.sign === "~" && <span className="text-xs text-faint">changed</span>}
                <span className="ml-auto shrink-0 text-right text-xs text-muted">{c.sign === "-" ? "removed" : c.type}</span>
                {c.extra && c.sign !== "-" && <span className="max-w-[45%] text-right text-xs break-words text-faint">{c.extra}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
      {api.length > 0 && (
        <div className={group}>
          <span className={label}>API access</span>
          <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-ui-sm">
            {api.map((a, i) => (
              <div key={i} className="contents">
                <dt className="capitalize text-muted">{a.op}</dt>
                <dd className={cn("m-0 text-right break-words", a.who === "off" ? "text-faint" : "text-fg")}>{a.who}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
      {rest.length > 0 && (
        <ul className={cn(group, "m-0 flex list-none flex-col gap-1 text-ui-sm")}>
          {rest.map((l, i) => <li key={i} className={cn("break-words", failed ? "text-danger" : l.kind === "warning" ? "text-warn" : "text-muted")}>{l.text}</li>)}
        </ul>
      )}
    </div>
  );
}

function KindIcon({ kind }) {
  return (
    <span className="grid size-6 shrink-0 place-items-center rounded-chip bg-control text-muted">
      <Icon name={(KIND[kind] || ["layers"])[0]} size={13} />
    </span>
  );
}

/** One change it made: what, the lines that describe it, and Undo. */
/** Shown until the server switches the builder on (PAWABASE_BUILDER_ENABLED). */
export function InDevelopment() {
  const greeting = useGreeting("idle", 3000);
  return (
    <div className="flex flex-col gap-2.5 pt-6">
      <BuilderAvatar size={96} mood={greeting} />
      <p className="m-0 text-body font-semibold text-fg">Still in development</p>
      <p className="m-0 text-ui-sm leading-[1.55] text-muted">The builder will make tables, access rules, flows and routes for you from a description in plain words. We are still finishing it, and it opens here as soon as it is ready.</p>
    </div>
  );
}

/** On a plan without the builder (Free): what it does, and where to get it. */
export function NotOnPlan() {
  const greeting = useGreeting("idle", 3000);
  const org = orgSlug();
  return (
    <div className="flex flex-col gap-2.5 pt-6">
      <BuilderAvatar size={96} mood={greeting} />
      <p className="m-0 text-body font-semibold text-fg">Not on the Free plan</p>
      <p className="m-0 text-ui-sm leading-[1.55] text-muted">The builder makes tables, access rules, flows and routes for you from a description in plain words. It comes with every paid plan.</p>
      {org && <a className="text-ui-sm text-brand-fg hover:underline" href={`/${org}/billing/plans`}>Choose a plan</a>}
    </div>
  );
}

/** "38 of 80 left this month" (and the extra messages, when they are on), or, once the month is used up, what to do. */
export function Allowance({ plan, env }) {
  if (!plan || plan.allowed == null || !plan.included) return null;
  const settings = env ? `${envHref(env, "settings")}?section=ai` : null;
  const extra = plan.extra?.on ? plan.extra : null;
  if (plan.left === 0 && !(extra && extra.left > 0)) {
    return (
      <div className="rounded-card bg-control px-3 py-2.5 text-ui-sm text-muted">
        This project has used its {plan.allowed.toLocaleString()} builder messages for this month.
        {extra ? " Its extra messages are used up too, or the balance is empty." : " They start again on the 1st."}
        {settings && <> <Link className="text-brand-fg hover:underline" href={settings}>{extra ? "See AI builder settings" : "Turn on extra messages"}</Link></>}
      </div>
    );
  }
  if (plan.left === 0 && extra) {
    return <UsageRing left={extra.left} total={extra.allowed} href={settings} title={`${extra.left.toLocaleString()} extra messages left, paid from the balance`} />;
  }
  return <UsageRing left={plan.left} total={plan.allowed} href={settings} title={`${plan.left.toLocaleString()} of ${plan.allowed.toLocaleString()} builder messages left this month`} />;
}

/** Messages left, as a ring that empties as they are used, with the number inside. Amber under a fifth; the full sentence on hover. */
export function UsageRing({ left, total, href, title }) {
  const share = total > 0 ? Math.max(0, Math.min(1, left / total)) : 0;
  const low = share < 0.2;
  const radius = 11;
  const length = 2 * Math.PI * radius;
  const shown = left > 999 ? `${Math.floor(left / 1000)}k` : String(left);
  return (
    <Link href={href || ""} title={title} aria-label={title} className="group/usage relative inline-grid size-7 shrink-0 place-items-center rounded-full no-underline">
      <svg viewBox="0 0 28 28" aria-hidden="true" className="absolute inset-0 size-full -rotate-90">
        <circle cx="14" cy="14" r={radius} fill="none" className="stroke-line-strong" strokeWidth="2.5" />
        <circle cx="14" cy="14" r={radius} fill="none" strokeWidth="2.5" strokeLinecap="round"
          className={cn("transition-[stroke-dashoffset] duration-500 ease-out", low ? "stroke-warn" : "stroke-brand")}
          strokeDasharray={length} strokeDashoffset={length * (1 - share)} />
      </svg>
      <span className={cn("relative font-mono text-3xs font-semibold tabular-nums", low ? "text-warn" : "text-muted group-hover/usage:text-fg")}>{shown}</span>
    </Link>
  );
}

export function Made({ change, onUndo, busy }) {
  const [, noun] = KIND[change.kind] || [null, change.kind];
  const failed = !change.ok;
  return (
    <div className={cn("shrink-0 overflow-hidden rounded-card border bg-surface p-[3px]", failed ? "border-danger/30" : "border-edge")}>
      <div className="flex items-center gap-2 py-1 pr-1 pl-2">
        <KindIcon kind={change.kind} />
        <span className="min-w-0 flex-1 truncate text-ui-sm">
          <span className="text-muted">{failed ? `Couldn't ${(VERB[change.action] || "change").toLowerCase()} ${noun}` : `${DONE[change.action]} ${noun}`} </span>
          <b className="font-medium-plus text-fg">{change.name}</b>
        </span>
        {change.undone
          ? <span className="text-xs text-faint">Undone</span>
          : !failed && onUndo && <Button size="sm" variant="ghost" busy={busy} onClick={onUndo} title="Put it back as it was"><Icon name="undo" size={13} />Undo</Button>}
      </div>
      <ChangeLines lines={change.lines} failed={failed} />
    </div>
  );
}

/** Changes waiting for a yes (Ask mode). */
export function Proposal({ batch, onDecide, busy }) {
  return (
    <div className="rounded-lg border border-brand/35 bg-brand/[0.04] p-3">
      <p className="m-0 text-ui font-medium-plus text-fg">{batch.summary || "Proposed changes"}</p>
      <div className="mt-2.5 flex flex-col gap-2">
        {batch.changes.map((c, i) => (
          <div key={i} className="shrink-0 rounded-card border border-edge bg-surface p-[3px]">
            <div className="flex items-center gap-2 py-1 pr-1 pl-2">
              <KindIcon kind={c.kind} />
              <span className="min-w-0 truncate text-ui-sm"><span className="text-muted">{VERB[c.action]} {(KIND[c.kind] || [null, c.kind])[1]} </span><b className="font-medium-plus">{c.name}</b></span>
            </div>
            <ChangeLines lines={c.lines} />
          </div>
        ))}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-1.5">
        <Button size="sm" variant="primary" busy={busy === "yes"} disabled={!!busy} onClick={() => onDecide(true)}><Icon name="check" size={13} />{batch.changes.length ? "Make these changes" : "Go ahead"}</Button>
        <Button size="sm" busy={busy === "auto"} disabled={!!busy} onClick={() => onDecide(true, "auto")} title="Make these and stop asking for this conversation">Yes, and don't ask again</Button>
        <Button size="sm" variant="ghost" busy={busy === "no"} disabled={!!busy} onClick={() => onDecide(false)}>Decline</Button>
      </div>
    </div>
  );
}

export function Entry({ event, last, running, changes, onUndo, undoing }) {
  if (event.type === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[min(80%,520px)] rounded-lg rounded-br-[4px] bg-control px-3 py-2 text-ui leading-[1.55] break-words whitespace-pre-wrap text-fg">{event.text}</div>
      </div>
    );
  }
  if (event.type === "assistant") return <Reply text={event.text} />;
  if (event.type === "step") {
    return (
      <div className="flex items-center gap-2 text-ui-sm text-muted">
        {last && running ? <DotSpinner label={null} /> : <Icon name="check" size={12} className="text-faint" />}
        <span className="truncate">{event.text}</span>
      </div>
    );
  }
  if (event.type === "change") {
    const change = changes.find((c) => c.id === event.change) || { ...event, id: event.change };
    return <Made change={change} busy={undoing === change.id} onUndo={() => onUndo(change.id)} />;
  }
  if (event.type === "decision") {
    return <div className="text-ui-sm text-muted">{event.approved ? "You approved" : "You declined"}: {event.summary || "the changes"}</div>;
  }
  if (event.type === "undone") {
    return <div className="flex items-center gap-1.5 text-ui-sm text-muted"><Icon name="undo" size={12} />Undid {(KIND[event.kind] || [null, event.kind])[1]} {event.name}</div>;
  }
  if (event.type === "error") {
    return <div className="rounded-card bg-danger-soft px-3 py-2 text-ui-sm text-danger">{event.text}</div>;
  }
  return null;
}

export default function Builder({ env, onClose, page = false }) {
  const { studioProject: project } = usePage().props;
  const toast = useToast();
  const [info, setInfo] = useState(null);
  const [sessionId, setSessionId] = useState(() => remembered(env));
  const [session, setSession] = useState(null);
  const [mode, setMode] = useState("ask");
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [deciding, setDeciding] = useState(null);
  const [undoing, setUndoing] = useState(null);
  const [history, setHistory] = useState(false);
  const list = useRef(null);
  const madeCount = useRef(0);

  const loadInfo = useCallback(() => fn("pawa.overview", { project }).then(setInfo).catch(() => setInfo({ available: false, data: [] })), [env]);
  // What the project's plan allows: Free has no builder; paid plans have messages a month.
  const notOnPlan = info?.plan?.included === false;
  const usedUp = !notOnPlan && info?.plan?.left === 0 && !(info?.plan?.extra?.on && info.plan.extra.left > 0);
  const blocked = info?.available === false || notOnPlan || usedUp;
  useEffect(() => { loadInfo(); }, [loadInfo]);
  useEffect(() => { setSessionId(remembered(env)); setSession(null); }, [env]);

  const load = useCallback(async () => {
    if (!sessionId) return null;
    try {
      const found = await fn("pawa.show", { project, session: sessionId });
      setSession(found);
      return found;
    } catch (error) {
      if (error.status === 404) { remember(env, null); setSessionId(null); setSession(null); }
      return null;
    }
  }, [env, sessionId]);

  useEffect(() => { load().then((s) => { if (s) { setMode(s.mode); madeCount.current = s.changes.filter((c) => c.ok).length; } }); }, [load]);

  // While it works, keep reading the conversation; when it has made something new, the page underneath shows it.
  const running = session?.status === "running";
  // When a run ends, read the allowance again: a failed run gives its message back, so the ring goes up again.
  useEffect(() => { if (session?.status === "failed" || session?.status === "idle") loadInfo(); }, [session?.status, loadInfo]);
  useEffect(() => {
    if (!running) return undefined;
    const timer = window.setInterval(load, POLL_MS);
    return () => window.clearInterval(timer);
  }, [running, load]);
  useEffect(() => {
    const made = (session?.changes || []).filter((c) => c.ok && !c.undone).length;
    if (made !== madeCount.current) { madeCount.current = made; router.reload(); }
  }, [session]);
  useEffect(() => { list.current?.scrollTo?.({ top: list.current.scrollHeight, behavior: "smooth" }); }, [session?.events?.length, session?.status]);

  const send = async (message = text) => {
    const words = message.trim();
    if (!words || sending || running) return;
    setSending(true);
    try {
      const body = { message: words, mode };
      const made = session && sessionId
        ? await fn("pawa.send", { project, session: sessionId, ...body })
        : await fn("pawa.start", { project, ...body });
      setSession(made);
      if (made.id !== sessionId) { setSessionId(made.id); remember(env, made.id); }
      setText("");
      loadInfo();
    } catch (error) {
      toast(error.message || "It couldn't send that.", "error");
      loadInfo();  // a refusal may be the plan (used up, or not included): show it
    } finally {
      setSending(false);
    }
  };

  const decide = async (yes, nextMode) => {
    setDeciding(nextMode === "auto" ? "auto" : yes ? "yes" : "no");
    try {
      const decisions = Object.fromEntries((session.pending || []).map((b) => [b.id, yes]));
      const made = await fn("pawa.decide", { project, session: sessionId, decisions, ...(nextMode ? { mode: nextMode } : {}) });
      setSession(made);
      if (nextMode) setMode(nextMode);
    } catch (error) {
      toast(error.message || "That didn't go through.", "error");
    } finally {
      setDeciding(null);
    }
  };

  const undo = async (changeId) => {
    setUndoing(changeId);
    try {
      setSession(await fn("pawa.undo", { project, session: sessionId, change: changeId }));
      router.reload();
    } catch (error) {
      toast(error.message || "It couldn't be undone.", "error");
    } finally {
      setUndoing(null);
    }
  };

  const fresh = () => { remember(env, null); setSessionId(null); setSession(null); setHistory(false); };
  const open = (id) => { remember(env, id); setSessionId(id); setHistory(false); };
  const changeMode = async (next) => {
    setMode(next);
    // Switching to Auto while changes wait means "go ahead": approve them.
    if (next === "auto" && session?.status === "waiting") await decide(true, "auto");
  };

  const events = session?.events || [];
  const waiting = session?.status === "waiting" ? session.pending || [] : [];
  const madeOk = useMemo(() => (session?.changes || []).filter((c) => c.ok && !c.undone).length, [session]);
  const mood = useBuilderMood({ working: running || sending, waiting: session?.status === "waiting", failed: session?.status === "failed" });
  const floating = useFloating();
  // Docked: the full-height column beside the page, as the builder used to be. Floating: a window to drag anywhere.
  const [docked, setDocked] = useState(() => { try { return localStorage.getItem("pawabase.builder.docked") === "1"; } catch { return false; } });
  const toggleDock = () => setDocked((was) => {
    try { localStorage.setItem("pawabase.builder.docked", was ? "0" : "1"); } catch { /* fine without */ }
    return !was;
  });

  return (
    <aside ref={page ? undefined : floating.panel} aria-label="Pawa" style={docked || page ? undefined : floating.style}
      className={cn(
        page
          // Its own page: the whole content area, the conversation in a readable column.
          ? "flex h-full min-h-0 w-full flex-col bg-canvas"
          : docked
          // Docked beside the page, full height, taking its own column.
          ? "flex h-full w-[420px] shrink-0 flex-col border-l border-line bg-chrome animate-fade"
          // A window that floats over the page, dragged by its header.
          : "fixed z-50 flex h-[min(680px,calc(100vh-80px))] w-[400px] flex-col overflow-hidden rounded-lg border border-line-strong bg-chrome shadow-float animate-fade",
        // On a phone it is always a full-height sheet.
        "max-tablet:fixed max-tablet:!inset-y-0 max-tablet:!right-0 max-tablet:!left-auto max-tablet:z-50 max-tablet:h-full max-tablet:w-full max-tablet:max-w-[440px] max-tablet:rounded-none max-tablet:shadow-[0_0_60px_rgb(0_0_0/0.5)]",
      )}>
      <div {...(docked || page ? {} : floating.handlers)} title={docked || page ? undefined : "Drag to move. Double-click to put it back."}
        className={cn("flex shrink-0 items-center gap-2.5 border-b border-line px-3 py-2.5 select-none", page && "px-gutter py-3", !docked && !page && "cursor-grab touch-none active:cursor-grabbing max-tablet:cursor-default")}>
        <BuilderAvatar size={30} mood={mood} ring />
        <div className="flex min-w-0 flex-1 flex-col">
          <b className="truncate text-ui font-semibold leading-tight">{session?.title || "Pawa"}</b>
          <span className={cn("truncate text-xs leading-tight", mood === "asking" ? "text-brand-fg" : "text-faint")}>{STATUS[mood] || "Ready"}</span>
        </div>
        <Button size="sm" variant="ghost" onClick={() => setHistory((v) => !v)} title="Earlier conversations" aria-label="Earlier conversations" aria-pressed={history}><Icon name="clock" size={14} /></Button>
        <Button size="sm" variant="ghost" onClick={fresh} title="New conversation" aria-label="New conversation"><Icon name="plus" size={14} /></Button>
        {!page && <Button size="sm" variant="ghost" onClick={toggleDock} className="max-tablet:hidden" title={docked ? "Float as a window" : "Dock full height beside the page"} aria-label={docked ? "Float as a window" : "Dock full height"} aria-pressed={docked}>
          <Icon name={docked ? "minimize" : "maximize"} size={14} />
        </Button>}
        {!page && <Button size="sm" variant="ghost" onClick={onClose} title="Close" aria-label="Close"><Icon name="x" size={14} /></Button>}
      </div>

      {history ? (
        <div className={cn("flex min-h-0 flex-1 flex-col gap-0.5 overflow-auto p-2", page && "mx-auto w-full max-w-[760px] py-4")}>
          {(info?.data || []).length === 0 && <p className="m-0 p-3 text-ui-sm text-muted">No conversations yet.</p>}
          {(info?.data || []).map((s) => (
            <button key={s.id} type="button" onClick={() => open(s.id)} className={cn("flex flex-col items-start gap-0.5 rounded-control border-0 bg-transparent px-2.5 py-2 text-left hover:bg-hover", s.id === sessionId && "bg-press")}>
              <span className="w-full truncate text-ui text-fg">{s.title || "Untitled"}</span>
              <span className="text-xs text-faint">{new Date(s.updated_at).toLocaleString()}</span>
            </button>
          ))}
        </div>
      ) : (
        <div ref={list} className={cn("flex min-h-0 flex-1 flex-col gap-3 overflow-auto px-3.5 py-4", page && "[&>*]:mx-auto [&>*]:w-full [&>*]:max-w-[760px] py-8")}>
          {info && !info.available && (info.in_development ? <InDevelopment /> : (
            <div className="rounded-card bg-control px-3 py-2.5 text-ui-sm text-muted">The builder isn't switched on for this server.</div>
          ))}
          {info?.available && notOnPlan && <NotOnPlan />}
          {info?.available && usedUp && <Allowance plan={info.plan} env={env} />}
          {!events.length && info?.available !== false && !notOnPlan && (
            <div className="flex flex-col gap-3 pt-6">
              <p className="m-0 text-body font-semibold text-fg">What should we build?</p>
              <p className="m-0 text-ui-sm leading-[1.55] text-muted">Describe your app in plain words. It adds the tables, access rules, flows and routes here, and shows you each change.</p>
              <div className="mt-1 flex flex-col gap-2">
                {STARTERS.map(([icon, name, prompt]) => (
                  <button key={name} type="button" onClick={() => setText(prompt)}
                    className="group/starter flex items-start gap-2.5 rounded-card border border-edge bg-surface p-2.5 text-left shadow-panel transition-colors hover:border-line-hover">
                    <span className="grid size-7 shrink-0 place-items-center rounded-control bg-control text-muted transition-colors group-hover/starter:text-brand-fg"><Icon name={icon} size={14} /></span>
                    <span className="flex min-w-0 flex-col gap-0.5">
                      <span className="text-ui-sm font-medium-plus text-fg">{name}</span>
                      <span className="text-xs leading-[1.45] text-muted">{prompt}</span>
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
          {events.map((e, i) => (
            <Entry key={i} event={e} last={i === events.length - 1} running={running} changes={session?.changes || []} onUndo={undo} undoing={undoing} />
          ))}
          {running && events[events.length - 1]?.type !== "step" && (
            <div className="flex"><div className="flex items-center gap-2 rounded-control bg-control px-2.5 py-1.5 text-ui-sm text-muted"><DotSpinner label={null} />Thinking</div></div>
          )}
          {waiting.map((batch) => <Proposal key={batch.id} batch={batch} busy={deciding} onDecide={decide} />)}
          {session?.status === "failed" && session.error && events[events.length - 1]?.type !== "error" && (
            <div className="rounded-card bg-danger-soft px-3 py-2 text-ui-sm text-danger">{session.error}</div>
          )}
        </div>
      )}

      <div className={cn("shrink-0 border-t border-line p-3", page && "border-t-0 pb-6 [&>*]:mx-auto [&>*]:max-w-[760px]")}>
        {madeOk > 0 && <p className="m-0 mb-2 text-xs text-faint">{madeOk} change{madeOk === 1 ? "" : "s"} made in this conversation</p>}
        <form
          onSubmit={(e) => { e.preventDefault(); send(); }}
          className="flex flex-col gap-2 rounded-lg border border-field-line bg-field p-2 focus-within:border-brand focus-within:ring-3 focus-within:ring-brand/15"
        >
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
            rows={3}
            disabled={blocked}
            placeholder={waiting.length ? "Or say what to do instead…" : session ? "What next?" : "Describe what you want to build"}
            className="min-h-16 w-full resize-none border-0 bg-transparent px-1 font-sans text-ui leading-[1.55] text-fg outline-none placeholder:text-faint"
          />
          <div className="flex items-center gap-2">
            <Segmented options={MODES} value={mode} onChange={changeMode} />
            <span className="flex-1" />
            {!usedUp && <Allowance plan={info?.plan} env={env} />}
            <Button type="submit" size="sm" variant="primary" busy={sending} disabled={!text.trim() || running || sending || blocked} aria-label="Send">
              <Icon name="send" size={13} />
            </Button>
          </div>
          <p className="m-0 px-1 text-xs text-faint">{MODE_HINT[mode]}</p>
        </form>
      </div>
    </aside>
  );
}
