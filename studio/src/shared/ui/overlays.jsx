import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Icon } from "@/shared/components/icons";
import { LogoMark } from "@/shared/components/Logo";
import { useScrollLock } from "@/app/core/scrollLock";
import { cn } from "@/shared/ui/cn";
import { DotSpinner } from "@/shared/ui/loader";
import { Button, ChoiceStyle, InPanel } from "@/shared/ui/controls";
import { PageTabs, SideMenu, Tabs } from "@/shared/ui/navigation";
import { FlatSections, Nested } from "@/shared/ui/surfaces";

/** The look every floating panel shares: menus, popovers, the palette, toasts. */
export const floatingPanel = "rounded-card border border-line-strong bg-float shadow-float";

/**
 * A panel anchored to its trigger: kept inside the viewport, closed by Escape or a click outside, focus returned to the trigger.
 * `trigger` is a render function `(props) => element` that receives the props the button needs. `maxHeight` caps the panel (320 by
 * default); a menu of choices should fit without scrolling where it can. Portaled to the body and marked as a
 * scroll layer, so a sheet's scroll lock does not cancel its wheel and touch scrolling.
 */
export function Popover({ trigger, children, align = "start", width = 320, maxHeight: cap = 320, label, className, panelClassName, wrapperStyle }) {
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState(null);
  const wrap = useRef(null);
  const panel = useRef(null);
  const button = useRef(null);
  const close = (refocus = true) => {
    setOpen(false);
    if (refocus) button.current?.focus?.();
  };
  useEffect(() => {
    if (!open) return undefined;
    // a menu opened from inside this one (a Select in a filter form) is drawn in its own layer: it is still "inside"
    const nested = (node) => node instanceof Element && node.closest("[data-popover-panel]") && !panel.current?.contains(node);
    const key = (event) => {
      if (event.key !== "Escape" || nested(document.activeElement)) return;
      event.stopPropagation();
      close();
    };
    const down = (event) => {
      if (!wrap.current?.contains(event.target) && !panel.current?.contains(event.target) && !nested(event.target)) close(false);
    };
    window.addEventListener("keydown", key, true);
    window.addEventListener("pointerdown", down);
    return () => { window.removeEventListener("keydown", key, true); window.removeEventListener("pointerdown", down); };
  }, [open]);
  useLayoutEffect(() => {
    if (!open || !panel.current || !button.current) { setPosition(null); return undefined; }
    const place = () => {
      if (!panel.current || !button.current) return;
      const anchor = button.current.getBoundingClientRect();
      const menu = panel.current;
      const menuRect = menu.getBoundingClientRect();
      const edge = 8;
      const gap = 6;
      const below = Math.max(0, window.innerHeight - anchor.bottom - gap - edge);
      const above = Math.max(0, anchor.top - gap - edge);
      const wanted = Math.min(menu.scrollHeight, cap);
      const desiredLeft = align === "end" ? anchor.right - menuRect.width : anchor.left;
      const left = Math.min(Math.max(edge, desiredLeft), Math.max(edge, window.innerWidth - menuRect.width - edge));
      let opensAbove = false, maxHeight, top;
      if (wanted <= below || (below >= above && below >= wanted)) {
        maxHeight = Math.max(80, Math.min(cap, below)); top = anchor.bottom + gap;
      } else if (wanted <= above) {
        opensAbove = true; maxHeight = Math.min(cap, above); top = anchor.top - gap - Math.min(menu.scrollHeight, maxHeight);
      } else {
        // fits on neither side: use the window's height and slide over the trigger, so every choice stays in view
        maxHeight = Math.min(cap, window.innerHeight - edge * 2);
        const height = Math.min(menu.scrollHeight, maxHeight);
        top = Math.min(Math.max(edge, anchor.bottom + gap), window.innerHeight - edge - height);
      }
      setPosition({ left, top, maxHeight, side: opensAbove ? "top" : "bottom" });
    };
    place();
    const first = panel.current.querySelector("input, [role=menuitem], [role=option], a, button");
    first?.focus?.({ preventScroll: true });
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(place);
    observer?.observe(panel.current);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, align, cap]);
  const onKeyDown = (event) => {
    if (!["ArrowDown", "ArrowUp"].includes(event.key) || !panel.current) return;
    const items = [...panel.current.querySelectorAll("[role=menuitem], [role=option]")].filter((el) => !el.disabled);
    if (!items.length) return;
    event.preventDefault();
    const at = items.indexOf(document.activeElement);
    const next = event.key === "ArrowDown" ? (at + 1) % items.length : (at <= 0 ? items.length - 1 : at - 1);
    items[next].focus();
  };
  return (
    <div data-popover className={cn("relative inline-flex", className)} ref={wrap} style={wrapperStyle}>
      {trigger({ ref: button, "aria-haspopup": "menu", "aria-expanded": open, onClick: () => setOpen((value) => !value) })}
      {open && createPortal(
        <div
          ref={panel}
          data-popover-panel
          data-scroll-layer
          className={cn(floatingPanel, "fixed z-100 flex animate-drop flex-col overflow-x-hidden overflow-y-auto overscroll-contain", position?.side === "top" ? "origin-bottom" : "origin-top", panelClassName)}
          role="menu"
          aria-label={label}
          style={{ width, maxWidth: "calc(100vw - 16px)", left: position?.left ?? 0, top: position?.top ?? 0, maxHeight: position?.maxHeight ?? cap, visibility: position ? "visible" : "hidden" }}
          onKeyDown={onKeyDown}
        >
          {typeof children === "function" ? children({ close }) : children}
        </div>,
        document.body,
      )}
    </div>
  );
}

/* ── toasts ───────────────────────────────────────────────────────────────────────────────────────────────────────── */

const ToastContext = createContext(() => {});

/* ── running tasks ────────────────────────────────────────────────────────────────────────────────────────────────── */

// Work that is still going (an upload, a restore, a save that takes a while) shows in a small tray above the toasts, so a person can
// see it running and how far it has got. Work that ends within SHOW_AFTER never shows: quick saves stay quiet.
const SHOW_AFTER = 400;

const noTask = { progress: () => {}, end: () => {} };
const TaskContext = createContext({ start: () => noTask });

/**
 * Run `fn(progress)` as a task the tray shows while it runs. `progress(fraction)` (0 to 1) turns the spinner into a bar.
 * `guard` asks the browser to confirm before leaving the page while it runs (uploads: leaving cancels them).
 */
export function useTask() {
  const { start } = useContext(TaskContext);
  return async (label, fn, { guard = false } = {}) => {
    const task = start(label, { guard });
    try {
      return await fn(task.progress);
    } finally {
      task.end();
    }
  };
}

function TaskTray({ tasks }) {
  const shown = tasks.filter((t) => t.shown);
  if (!shown.length) return null;
  return (
    <div role="status" aria-live="polite" className={cn(floatingPanel, "w-[320px] max-w-[calc(100vw-32px)] animate-lift overflow-hidden rounded-control")}>
      <div className="border-b border-line px-3 py-2 text-ui-sm text-muted">{shown.length === 1 ? "1 task running" : `${shown.length} tasks running`}</div>
      <ul className="max-h-[220px] overflow-y-auto">
        {shown.map((t) => (
          <li key={t.id} className="flex flex-col gap-1.5 px-3 py-2.5">
            <div className="flex min-w-0 items-center gap-2 text-body text-fg">
              <DotSpinner label={null} />
              <span className="min-w-0 flex-1 truncate">{t.label}</span>
              {t.progress != null && <span className="shrink-0 font-mono text-ui-sm text-muted tabular-nums">{Math.round(t.progress * 100)}%</span>}
            </div>
            {t.progress != null && (
              <div className="h-1 overflow-hidden rounded-full bg-control" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(t.progress * 100)} aria-label={t.label}>
                <div className="h-full rounded-full bg-brand transition-[width] duration-200" style={{ width: `${Math.max(2, t.progress * 100)}%` }} />
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);
  const [tasks, setTasks] = useState([]);
  const push = (message, tone = "ok") => {
    const id = Math.random();
    setToasts((t) => [...t, { id, message, tone }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), tone === "error" ? 8000 : 4000);
  };
  const taskApi = useRef({
    start(label, { guard = false } = {}) {
      const id = Math.random();
      const change = (patch) => setTasks((all) => all.map((t) => (t.id === id ? { ...t, ...patch } : t)));
      setTasks((all) => [...all, { id, label: label || "Working…", progress: null, shown: false, guard }]);
      const timer = setTimeout(() => change({ shown: true }), SHOW_AFTER);
      return {
        progress: (fraction) => change({ progress: Math.min(1, Math.max(0, Number(fraction) || 0)) }),
        end: () => { clearTimeout(timer); setTasks((all) => all.filter((t) => t.id !== id)); },
      };
    },
  }).current;
  const guarded = tasks.some((t) => t.guard);
  useEffect(() => {
    if (!guarded) return undefined;
    const warn = (event) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [guarded]);
  return (
    <ToastContext.Provider value={push}>
      <TaskContext.Provider value={taskApi}>
        {children}
      </TaskContext.Provider>
      <div className="fixed right-[calc(1rem_+_var(--pawa-room,0px))] bottom-14 z-60 flex flex-col items-end gap-2">
        <TaskTray tasks={tasks} />
        {toasts.map((t) => (
          <div key={t.id} role="status" className={cn(floatingPanel, "flex max-w-[460px] min-w-[220px] animate-lift items-center gap-2.5 rounded-control py-2.5 pr-3.5 pl-2.5 text-body font-medium-plus text-fg")}>
            <span className={cn("shrink-0 [&_svg]:size-[17px]", t.tone === "error" ? "text-danger" : "text-ok")}><Icon name={t.tone === "error" ? "x" : "check"} /></span>
            <span className="min-w-0 flex-1">{t.message}</span>
            {t.tone === "error" && (
              <button type="button" className="shrink-0 text-ui-sm font-medium text-muted underline-offset-2 hover:text-fg hover:underline"
                onClick={() => { setToasts((all) => all.filter((x) => x.id !== t.id)); window.dispatchEvent(new CustomEvent("pawabase:support", { detail: { kind: "bug" } })); }}>
                Report
              </button>
            )}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast() {
  return useContext(ToastContext);
}

/**
 * Run an async action, toast its outcome, and report whether it succeeded. While it runs it is a task in the tray (after a moment,
 * so quick ones stay quiet): `label` names it there. With `progress: true`, `fn` is called as `fn(progress)` and can report how
 * far it has got (otherwise it is called with nothing, as before). `guard` warns before the page is left while it runs.
 */
export function useAction() {
  const toast = useToast();
  const track = useTask();
  const [busy, setBusy] = useState(false);
  const run = async (fn, success, { label, guard, progress = false } = {}) => {
    setBusy(true);
    try {
      const result = await track(label, (report) => (progress ? fn(report) : fn()), { guard });
      if (success) toast(success);
      return result ?? true;
    } catch (error) {
      toast(error.message || "Something went wrong", "error");
      return false;
    } finally {
      setBusy(false);
    }
  };
  return [run, busy];
}

/* ── save bar ─────────────────────────────────────────────────────────────────────────────────────────────────────── */

/** How many top-level fields differ between what was loaded and what is in the form. */
export function changedCount(initial, current) {
  const a = initial || {}, b = current || {};
  return [...new Set([...Object.keys(a), ...Object.keys(b)])].filter((k) => JSON.stringify(a[k] ?? null) !== JSON.stringify(b[k] ?? null)).length;
}

/**
 * One Save for a whole page, floating at the bottom centre once something changed (count, Discard, Save; Cmd/Ctrl+S saves too).
 * In a sheet (`variant="sheet"`) it floats at the bottom centre of the sheet instead.
 */
export function SaveBar({ count = 0, busy = false, canSave = true, onSave, onDiscard, saveLabel = "Save", variant = "page", message }) {
  useEffect(() => {
    if (!count) return undefined;
    const onKey = (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        if (!busy && canSave) onSave?.();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [count, busy, canSave, onSave]);

  if (!count) return null;
  const inSheet = variant === "sheet";
  const bar = (
    <div
      role="region"
      aria-label="Unsaved changes"
      className={cn(
        floatingPanel,
        inSheet ? "absolute z-3" : "fixed z-60",
        "bottom-4 left-1/2 flex w-max max-w-[calc(100%-2rem)] -translate-x-1/2 animate-lift items-center gap-3 px-3 py-2 max-phone:w-[calc(100%-2rem)] max-phone:flex-wrap max-phone:justify-between max-phone:gap-2",
      )}
    >
      <span className="text-ui-sm text-muted">{message || `${count} unsaved change${count === 1 ? "" : "s"}`}</span>
      <span className="flex items-center gap-2 max-phone:ml-auto">
        <Button size="sm" disabled={busy} onClick={onDiscard}>Discard</Button>
        <Button size="sm" variant="primary" disabled={busy || !canSave} onClick={onSave}>{busy ? "Saving…" : saveLabel}</Button>
      </span>
    </div>
  );
  return inSheet ? bar : createPortal(bar, document.body);
}

/* ── dialogs ──────────────────────────────────────────────────────────────────────────────────────────────────────── */
//
// Two kinds, and nothing docks to the side any more:
//   Dialog (`Modal`, or `Sheet size="small"`): a small centred box for a short form or a question (new user, rename, delete?).
//   Sheet: the big panel, full width, rising from the bottom and stopping short of the top, for a record's details and for anything
//          rich to build (a user, an organization, a policy, a function's run).

/** Escape closes, and the page under it does not scroll. */
function useDialog(onClose) {
  useScrollLock();
  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
}

const portal = (node) => (typeof document === "undefined" ? node : createPortal(node, document.body));
const backdrop = "fixed inset-0 z-50 animate-fade bg-overlay backdrop-blur-[3px]";
const bodyStagger = "*:animate-enter [&>:nth-child(2)]:[animation-delay:30ms] [&>:nth-child(n+3)]:[animation-delay:60ms]";
/** The big panel's content column: full width up to 1180px, centred, 24px in from the edges. */
const panelColumn = "px-[max(24px,calc((100%_-_1180px)/2_+_24px))]";
/** A centred panel's head, tabs and footer line up with its 720px body column. */
const formColumn = "px-[max(24px,calc((100%_-_720px)/2))]";

/**
 * The small dialog: centred, a head (title, a line under it, close), a scrolling body and a footer for its buttons. With onSave it
 * shows a SaveBar while there are `changes`. `width`: sm 420 · md 520 (default) · lg 640.
 */
export function Dialog({ title, subtitle, icon, onClose, footer, children, changes = 0, busy = false, canSave = true, onSave, onDiscard, saveLabel = "Save", saveMessage, width = "md", className }) {
  useDialog(onClose);
  const widths = { sm: "w-[min(420px,100%)]", md: "w-[min(520px,100%)]", lg: "w-[min(640px,100%)]" };
  return portal(
    <InPanel.Provider value={false}>
    <ChoiceStyle.Provider value="radio">
      <div className={backdrop} onMouseDown={onClose} />
      <div className="pointer-events-none fixed inset-0 z-51 grid place-items-center p-4" style={{ right: "var(--pawa-room, 0px)" }}>
        <div
          data-scroll-layer
          role="dialog"
          aria-modal="true"
          aria-label={typeof title === "string" ? title : undefined}
          className={cn(
            "pointer-events-auto relative flex max-h-[min(760px,calc(100dvh-48px))] animate-pop flex-col overflow-clip rounded-xl border border-edge bg-surface p-1.5",
            widths[width] || widths.md, className,
          )}
        >
          <div className="flex shrink-0 items-center gap-3 px-3.5 pt-2.5 pb-3">
            {icon && <span className="grid size-8 shrink-0 place-items-center rounded-control bg-sunken text-muted"><Icon name={icon} size={16} /></span>}
            <div className="min-w-0 flex-1">
              <h2 className="text-heading leading-snug font-semibold tracking-[-0.01em]">{title}</h2>
              {subtitle && <p className="mt-0.5 text-ui-sm text-muted">{subtitle}</p>}
            </div>
            <Button variant="ghost" size="icon-sm" className="-mr-1" onClick={onClose} aria-label="Close"><Icon name="x" /></Button>
          </div>
          <div className={cn("relative flex min-h-0 flex-1 flex-col gap-3.5 overflow-auto rounded-lg bg-panel px-5 py-5", bodyStagger, changes && "pb-20")}>
            <Nested.Provider value={true}>{children}</Nested.Provider>
            {onSave && <SaveBar variant="sheet" count={changes} busy={busy} canSave={canSave} onSave={onSave} onDiscard={onDiscard} saveLabel={saveLabel} message={saveMessage} />}
          </div>
          {footer && <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 px-2 pt-2.5 pb-1">{footer}</div>}
        </div>
      </div>
    </ChoiceStyle.Provider>
    </InPanel.Provider>,
  );
}

// Every form, detail and "new thing" opens as a drawer from the right, full height. Drawers stack: one opened from inside another
// sits on top of it, a little narrower, so the one beneath still shows at its left edge. Only the top one answers Escape. While Pawa
// is open they stand to its left (`--pawa-room`, set by its panel), so both can be read.
const drawers = { list: [], listeners: new Set() };
const announce = () => drawers.listeners.forEach((listen) => listen());

/** This drawer's place in the stack (0 = the first), and whether it is the one on top. */
function useDrawerPlace() {
  const id = useRef(Symbol("drawer")).current;
  const [, redraw] = useState(0);
  useLayoutEffect(() => {
    drawers.list.push(id);
    const listen = () => redraw((n) => n + 1);
    drawers.listeners.add(listen);
    announce();
    return () => {
      drawers.list = drawers.list.filter((x) => x !== id);
      drawers.listeners.delete(listen);
      announce();
    };
  }, [id]);
  const place = Math.max(0, drawers.list.indexOf(id));
  return { place, top: drawers.list[drawers.list.length - 1] === id };
}

/**
 * Full-height panel on the right: a plain head (icon, title, line under it, close), a body that scrolls, an optional footer for the buttons.
 * `tabs` become a list of sections down the panel's left edge instead of a strip of tabs. `wide` is for rich content (a person, a request).
 */
export function Sheet({ size, wide = false, title, subtitle, icon, tabs, tab, onTab, tabsPlacement, onClose, footer, children, changes = 0, busy = false, canSave = true, onSave, onDiscard, saveLabel = "Save", saveMessage, className, width }) {
  if (size === "small") return <Dialog {...{ title, subtitle, icon, onClose, footer, children, changes, busy, canSave, onSave, onDiscard, saveLabel, saveMessage, className, width }} />;
  return <Panel {...{ wide, title, subtitle, icon, tabs, tab, onTab, tabsPlacement, onClose, footer, children, changes, busy, canSave, onSave, onDiscard, saveLabel, saveMessage, className }} />;
}

function Panel({ wide, title, subtitle, icon, tabs, tab, onTab, tabsPlacement, onClose, footer, children, changes, busy, canSave, onSave, onDiscard, saveLabel, saveMessage, className }) {
  const { place, top } = useDrawerPlace();
  useDialog(() => { if (top) onClose(); });
  const several = Boolean(tabs && tabs.length > 1);
  // Sections are a strip of tabs along the top, under the title; a list down the left edge only when a panel asks for it.
  const sections = several && tabsPlacement === "side";
  const strip = several && !sections;
  const base = wide || sections ? 1040 : 680;
  return portal(
    <InPanel.Provider value={true}>
    <ChoiceStyle.Provider value="radio">
      <div className={cn("fixed inset-0 animate-fade", place === 0 ? "z-50 bg-overlay" : "z-50 bg-black/10")} style={{ zIndex: 50 + place * 2 }} onMouseDown={onClose} />
      <div
        data-scroll-layer
        role="dialog"
        aria-modal="true"
        aria-label={typeof title === "string" ? title : undefined}
        style={{ right: "var(--pawa-room, 0px)", width: `min(${base - place * 56}px, 100vw - var(--pawa-room, 0px) - ${24 + place * 24}px)`, zIndex: 51 + place * 2 }}
        className={cn(
          "fixed inset-y-0 flex min-h-0 animate-drawer flex-col overflow-clip border-l border-line bg-chrome",
          "max-phone:!w-full",
          className,
        )}
      >
        <div className={cn("flex shrink-0 items-center gap-3 px-6 pt-4", strip ? "pb-2" : "border-b border-line pb-4")}>
          {icon && <span className="grid size-9 shrink-0 place-items-center rounded-card bg-sunken text-muted"><Icon name={icon} size={17} /></span>}
          <div className="min-w-0 flex-1">
            <h2 className="truncate text-title leading-tight font-semibold tracking-[-0.01em]">{title}</h2>
            {subtitle && <p className="mt-0.5 truncate text-ui-sm text-muted">{subtitle}</p>}
          </div>
          <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close"><Icon name="x" /></Button>
        </div>
        {strip && <Tabs tabs={tabs} value={tab} onChange={onTab} className="bg-chrome px-6" />}
        <div className="relative flex min-h-0 flex-1 bg-canvas max-tablet:flex-col">
          {sections && <SideMenu className="w-[190px] flex-none overflow-auto border-r border-line px-3 py-4 max-tablet:w-auto max-tablet:flex-row max-tablet:overflow-x-auto max-tablet:border-r-0 max-tablet:border-b max-tablet:py-2" items={tabs} value={tab} onChange={onTab} />}
          <div className={cn("flex min-h-0 min-w-0 flex-1 basis-0 flex-col gap-4 overflow-auto px-6 pt-5 pb-10", bodyStagger, changes && "pb-24")}><Nested.Provider value={false}><FlatSections.Provider value={true}>{children}</FlatSections.Provider></Nested.Provider></div>
          {onSave && <SaveBar variant="sheet" count={changes} busy={busy} canSave={canSave} onSave={onSave} onDiscard={onDiscard} saveLabel={saveLabel} message={saveMessage} />}
        </div>
        {footer && <div className="flex min-h-16 shrink-0 flex-wrap items-center justify-end gap-2 border-t border-line bg-chrome px-6 py-3">{footer}</div>}
      </div>
    </ChoiceStyle.Provider>
    </InPanel.Provider>,
  );
}

/** What opens when something is made or changed: a drawer from the right (`size="small"` stays a small box, for a question). */
export function Modal({ size, ...props }) {
  if (size === "small") return <Dialog {...props} />;
  return <Sheet {...props} />;
}

/* ── menus: the parts of a Popover's panel ────────────────────────────────────────────────────────────────────────── */

/** A small heading at the top of a menu, with an optional count or note on the right. */
export function MenuHead({ title, aside, className }) {
  return (
    <div className={cn("flex items-center justify-between gap-2 px-3 pt-2.5 pb-1.5", className)}>
      <span className="text-caption font-medium text-faint">{title}</span>
      {aside != null && <span className="text-ui-sm text-faint">{aside}</span>}
    </div>
  );
}

/** The scrolling list of entries in a menu. */
export function MenuList({ children, className, ...props }) {
  return <div className={cn("flex min-h-0 flex-col gap-px overflow-y-auto px-1.5 pt-0.5 pb-1.5", className)} {...props}>{children}</div>;
}

/** Actions under a menu's list, set off by a hairline. */
export function MenuFoot({ children, className }) {
  return <div className={cn("flex flex-col gap-px border-t border-line p-1.5", className)}>{children}</div>;
}

/**
 * One entry in a menu: an icon, a title, a line under it, something trailing (a check, a dot). Renders `as` (a button by default, or a
 * router Link / <a>); pass `current` for the entry that is chosen now.
 */
export function MenuEntry({ as: Tag = "button", icon, title, sub, trailing, current, wrap = false, className, children, ...props }) {
  return (
    <Tag
      role="menuitem"
      {...(Tag === "button" ? { type: "button" } : {})}
      className={cn(
        "flex min-h-10 w-full items-center gap-2.5 rounded-chip border-0 bg-transparent px-2 py-1.5 text-left text-ui text-fg transition-colors duration-150",
        "hover:bg-hover focus-visible:bg-hover focus-visible:outline-none disabled:cursor-default disabled:opacity-50",
        current && "bg-press",
        className,
      )}
      {...props}
    >
      {typeof icon === "string" ? <Icon name={icon} size={15} className="shrink-0 text-faint" /> : icon}
      {title != null ? (
        <span className="min-w-0 flex-1">
          <b className={cn("block font-medium-plus", !wrap && "truncate")}>{title}</b>
          {sub && <small className={cn("block text-xs text-muted", !wrap && "truncate")}>{sub}</small>}
        </span>
      ) : children}
      {trailing}
    </Tag>
  );
}

/** A plain one-line action at the foot of a menu. */
export function MenuAction({ as: Tag = "button", icon, children, className, ...props }) {
  return (
    <Tag
      role="menuitem"
      {...(Tag === "button" ? { type: "button" } : {})}
      className={cn("flex h-8 w-full items-center gap-2.5 rounded-chip border-0 bg-transparent px-2 text-left text-ui text-muted transition-colors duration-150 hover:bg-hover hover:text-fg focus-visible:bg-hover focus-visible:text-fg focus-visible:outline-none disabled:pointer-events-none disabled:opacity-45", className)}
      {...props}
    >
      {icon && <Icon name={icon} size={15} className="shrink-0" />}{children}
    </Tag>
  );
}

/** A line of text inside a menu when its list is empty. */
export function MenuNote({ children }) {
  return <p className="px-3 py-3.5 text-ui-sm text-muted">{children}</p>;
}
