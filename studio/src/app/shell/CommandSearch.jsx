import { router, usePage } from "@/app/core/nav";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Icon } from "@/shared/components/icons";
import { cn } from "@/shared/ui/cn";
import { envHref, navFor } from "@/app/shell/Layout";
import { AUTH_GROUPS, AUTH_PAGES } from "@/app/core/authNavigation";
import { DATA_PAGES } from "@/app/core/dataNavigation";
import { hasMail, hasPage, useEngine } from "@/app/core/engine";
import { sectionAddress, sectionDestinations } from "@/app/core/sidebarSections";

// The sections inside pages, found by name once something is typed.
const SECTIONS = sectionDestinations({ authGroups: AUTH_GROUPS, authPages: AUTH_PAGES, dataPages: DATA_PAGES });
import { useToast } from "@/shared/components/ui";
import { dashboardPage } from "@/app/core/codeView";
import { selfHosted } from "@/app/core/host";
import { openPawa } from "@/features/pawa/lib/state";
import { useScrollLock } from "@/app/core/scrollLock";

// The command palette: ⌘K (or /) opens it from anywhere. It finds pages and actions, remembers what was
// opened last, and `g` then a letter jumps straight to a page (g o = Overview). Arrow keys move, Enter runs, Esc closes.

const RECENT_KEY = "pb_recent_pages";
const JUMPS = { o: "overview", d: "data", e: "explorer", u: "users", p: "policies", s: "secrets", c: "code", f: "functions", r: "realtime", m: "mail", t: "storage", a: "traffic", l: "logs", b: "backups", g: "settings" };

function score(text, query) {
  if (!query) return 1;
  const hay = text.toLowerCase();
  const q = query.toLowerCase().trim();
  if (hay.startsWith(q)) return 100;
  const at = hay.indexOf(q);
  if (at >= 0) return 80 - at;
  let i = 0; // letters in order ("mt" finds "mail templates")
  for (const ch of hay) if (ch === q[i]) i += 1;
  return i === q.length ? 20 : 0;
}

function recents() {
  try { return JSON.parse(localStorage.getItem(RECENT_KEY) || "[]"); } catch { return []; }
}
function remember(href) {
  try { localStorage.setItem(RECENT_KEY, JSON.stringify([href, ...recents().filter((h) => h !== href)].slice(0, 5))); } catch { /* history is a convenience */ }
}

const typingIn = () => /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName) || document.activeElement?.isContentEditable;

export default function CommandSearch({ variant } = {}) {
  const { props } = usePage();
  const { runtime, envs, env, gateway_url: gatewayUrl, confined } = props;
  const engine = useEngine();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const input = useRef(null);
  const list = useRef(null);
  const chord = useRef(0);

  useScrollLock(open);
  const close = useCallback(() => { setOpen(false); setQuery(""); }, []);

  useEffect(() => {
    function onKey(e) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((v) => !v);
      } else if (e.key === "/" && !typingIn() && !open) {
        e.preventDefault();
        setOpen(true);
      } else if (!open && !typingIn() && !e.metaKey && !e.ctrlKey && !e.altKey && env) {
        if (e.key === "g") chord.current = Date.now();
        else if (Date.now() - chord.current < 900 && JUMPS[e.key] && hasPage(JUMPS[e.key], engine)) {
          chord.current = 0;
          const href = envHref(env, JUMPS[e.key]);
          remember(href);
          router.visit(href);
        }
      }
    }
    const show = () => { setQuery(""); setOpen(true); };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pawabase:search", show);
    return () => { window.removeEventListener("keydown", onKey); window.removeEventListener("pawabase:search", show); };
  }, [open, env, engine]);

  useEffect(() => { if (open) requestAnimationFrame(() => input.current?.focus()); }, [open]);
  useEffect(() => setActive(0), [query, open]);

  const copy = useCallback((value, what) => {
    navigator.clipboard?.writeText(value).then(() => toast(`${what} copied`), () => toast(`Could not copy ${what.toLowerCase()}`, "error"));
  }, [toast]);

  const items = useMemo(() => {
    const projectId = (envs || []).find((e) => e.name === env)?.project_id;
    const here = `${runtime?.name || "Pawabase"} · ${env}`;
    const pages = [];
    if (env) {
      const inCode = window.location.pathname.replace(/\/$/, "").endsWith("/code");
      pages.push(inCode
        ? { group: "Pages", label: "Back to the dashboard", hint: "Leave the code", icon: "overview", href: envHref(env, dashboardPage()) }
        : { group: "Pages", label: "Edit as code", hint: "This project written as code", icon: "code", href: envHref(env, "code"), keys: "c" });
      for (const group of navFor(engine)) {
        for (const [key, label] of group.items) {
          pages.push({ group: "Pages", label, hint: group.title || "Overview", icon: key, href: envHref(env, key), keys: Object.entries(JUMPS).find(([, v]) => v === key)?.[0] });
        }
      }
    }
    const seen = new Set(pages.map((p) => p.href));
    const sections = env ? SECTIONS.filter(([page, key]) => hasPage(page, engine) && !(page === "analytics" && key === "mail" && !hasMail(engine))).map(([page, key, label, icon, where]) => ({ group: "Sections", label, hint: where, icon, href: sectionAddress(page, key, (to) => envHref(env, to)) }))
      .filter((item) => !seen.has(item.href) && (seen.add(item.href), true)) : [];
    const actions = [];
    const withPawa = env && !selfHosted();
    if (withPawa) actions.push({ group: "Actions", label: "Ask Pawa", hint: "⌘I", icon: "sparkle", run: () => openPawa() });
    if (env) {
      actions.push({ group: "Actions", label: "Create an API key", hint: here, icon: "keys", href: `${envHref(env, "settings")}?section=keys` });
      if (projectId) actions.push({ group: "Actions", label: "Copy project ID", hint: projectId.slice(0, 10) + "…", icon: "copy", run: () => copy(projectId, "Project ID") });
      if (gatewayUrl) actions.push({ group: "Actions", label: "Copy service URL", hint: gatewayUrl, icon: "link", run: () => copy(gatewayUrl, "Service URL") });
    }
    const others = [];
    // the installation's log is the operator's; a project's own history is under Monitor → Audit log
    const audit = confined ? [] : [{ group: "Runtime", label: "Audit log", hint: "What changed", icon: "audit", href: "/audit" }];
    const all = [...pages, ...sections, ...actions, ...others, ...audit];
    if (!query) {
      const recent = recents().map((href) => pages.find((p) => p.href === href)).filter(Boolean).map((p) => ({ ...p, group: "Recent", keys: undefined }));
      return [...recent, ...actions, ...pages.filter((p) => !recent.some((r) => r.href === p.href)), ...others, ...audit].slice(0, 18);
    }
    const asked = withPawa && query.trim().length > 2 ? [{ group: "Pawa", label: `Ask Pawa: ${query.trim()}`, icon: "sparkle", run: () => openPawa({ message: query.trim(), send: true }) }] : [];
    return all
      .map((item) => ({ ...item, rank: Math.max(score(item.label, query), score(item.hint || "", query) * 0.6) }))
      .filter((item) => item.rank > 0)
      .sort((a, b) => b.rank - a.rank)
      .slice(0, 14)
      .reduce((kinds, item) => { (kinds.get(item.group) || kinds.set(item.group, []).get(item.group)).push(item); return kinds; }, new Map())
      .values().toArray().flat().concat(asked); // one heading per kind, each kind where its best match ranked
  }, [runtime, env, envs, gatewayUrl, confined, query, copy, engine]);

  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
  }, [active]);

  function run(item) {
    close();
    if (item.run) item.run();
    else if (item.href) {
      if (item.group !== "Actions") remember(item.href);
      router.visit(item.href);
    }
  }

  function onKeyDown(e) {
    if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(items.length - 1, a + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(0, a - 1)); }
    else if (e.key === "Enter" && items[active]) { e.preventDefault(); run(items[active]); }
    else if (e.key === "Escape") { e.preventDefault(); close(); }
  }

  let lastGroup = null;
  const kbd = "inline-grid h-auto min-w-0 place-items-center rounded-hair border border-line-strong bg-transparent px-[5px] py-px text-2xs font-medium text-muted";
  return (
    <>
      {variant === "sidebar" ? (
        <button type="button" data-tour="search" data-label="Quick actions" className="flex h-9 w-full items-center gap-2.5 rounded-control border border-line bg-surface pr-1.5 pl-2.5 text-ui text-muted transition-colors duration-150 hover:border-line-strong hover:text-fg navigation:group-data-[sidebar=collapsed]/shell:w-10 navigation:group-data-[sidebar=collapsed]/shell:justify-center navigation:group-data-[sidebar=collapsed]/shell:px-0" onClick={() => setOpen(true)} aria-label="Quick actions" aria-haspopup="dialog">
          <Icon name="search" size={15} className="shrink-0 text-faint" />
          <span className="flex-1 truncate text-left navigation:group-data-[sidebar=collapsed]/shell:hidden">Quick actions</span>
          <span className="flex gap-1 navigation:group-data-[sidebar=collapsed]/shell:hidden" aria-hidden="true"><kbd className={kbd}>⌘</kbd><kbd className={kbd}>K</kbd></span>
        </button>
      ) : (
      <button type="button" data-tour="search" className="inline-flex h-9 w-[min(400px,30vw)] items-center gap-2.5 rounded-card border border-line bg-sunken pr-1.5 pl-3 text-ui text-faint shadow-[inset_0_1px_2px_rgb(0_0_0/0.4)] transition-colors duration-150 hover:border-line-strong hover:text-muted light:shadow-[inset_0_1px_2px_rgb(18_19_22/0.06)] max-layout:w-9 max-layout:justify-center max-layout:px-0" onClick={() => setOpen(true)} aria-label="Open the command palette" aria-haspopup="dialog">
        <Icon name="search" size={15} />
        <span className="flex-1 truncate text-left max-layout:hidden">Search or jump to…</span>
        <span className="flex gap-1 max-layout:hidden" aria-hidden="true"><kbd className={kbd}>⌘</kbd><kbd className={kbd}>K</kbd></span>
      </button>
      )}
      {open && createPortal(
        <div className="fixed inset-0 z-2000 grid animate-fade items-start justify-items-center bg-overlay pt-[min(14vh,140px)] backdrop-blur-sm" onMouseDown={(e) => { if (e.target === e.currentTarget) close(); }}>
          <div className="flex max-h-[min(560px,74vh)] w-[min(640px,calc(100vw-24px))] animate-drop flex-col overflow-hidden rounded-lg border border-line-strong bg-surface shadow-float" data-scroll-layer role="dialog" aria-modal="true" aria-label="Command palette" onKeyDown={onKeyDown}>
            <div className="flex h-[52px] shrink-0 items-center gap-2.5 border-b border-line px-4 text-faint">
              <Icon name="search" size={18} />
              <input
                ref={input}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search pages and actions…"
                role="combobox"
                aria-expanded="true"
                aria-controls="palette-results"
                autoComplete="off"
                spellCheck={false}
                className="h-full min-w-0 flex-1 border-0 bg-transparent p-0 text-title text-fg shadow-none outline-none hover:border-0 focus:ring-0 focus:shadow-none"
              />
              <kbd className={kbd}>esc</kbd>
            </div>
            <div className="overflow-auto px-2 pt-1.5 pb-2" id="palette-results" role="listbox" ref={list}>
              {items.length === 0 && <div className="px-4 py-7 text-center text-body text-muted">Nothing matches “{query}”. Try a page name, like “mail” or “keys”.</div>}
              {items.map((item, i) => {
                const head = item.group !== lastGroup ? item.group : null;
                lastGroup = item.group;
                return (
                  <div key={`${item.group}${item.href || item.label}`}>
                    {head && <div className="px-2 pt-3 pb-1 text-caption font-medium text-faint">{head}</div>}
                    <button type="button" role="option" aria-selected={i === active} className="relative flex min-h-9 w-full items-center gap-2.5 rounded-control border-0 bg-transparent px-2 py-1.5 text-left text-body text-fg aria-selected:bg-press" onMouseMove={() => active !== i && setActive(i)} onClick={() => run(item)}>
                      <span className="grid size-[18px] shrink-0 place-items-center text-muted"><Icon name={item.icon} size={17} /></span>
                      <span className="min-w-0 flex-1 truncate">{item.label}</span>
                      <span className="max-w-[200px] truncate text-xs text-faint max-tablet:hidden">{item.hint}</span>
                      {item.keys && <span className="inline-flex gap-[3px]"><kbd className={kbd}>g</kbd><kbd className={kbd}>{item.keys}</kbd></span>}
                    </button>
                  </div>
                );
              })}
            </div>
            <div className="flex items-center gap-3.5 border-t border-line px-4 py-2.5 text-xs text-faint [&>span]:inline-flex [&>span]:items-center [&>span]:gap-1.5">
              <span className="max-tablet:hidden"><kbd className={kbd}>↑</kbd><kbd className={kbd}>↓</kbd> move</span>
              <span className="max-tablet:hidden"><kbd className={kbd}>↵</kbd> open</span>
              <span className="max-tablet:hidden"><kbd className={kbd}>g</kbd> then a letter jumps to a page</span>
              <span className="ml-auto"><kbd className={kbd}>⌘K</kbd> toggle</span>
            </div>
          </div>
        </div>,
        document.body,
      )}
    </>
  );
}
