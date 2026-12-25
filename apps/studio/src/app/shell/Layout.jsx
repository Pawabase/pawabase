import { ThemeToggle } from "@/shared/dashboard/ThemeToggle";
import { connectionNow } from "@/app/core/host";
import { Head, Link, router, useMoving, usePage } from "@/app/core/nav";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import Console from "@/app/shell/Console";
import CommandSearch from "@/app/shell/CommandSearch";
import PageHeader from "@/app/shell/TopBar";
import { SidebarAccount } from "@/app/shell/Bar";
import { BrandMark } from "@/shared/ui/brandMark";
import { projectAddress } from "@/app/core/address.js";
import Tour from "@/app/shell/Tour";
import { StudioMfaReminder } from "@/app/shell/MfaReminder";
import { AUTH_GROUPS, AUTH_PAGES } from "@/app/core/authNavigation";
import { currentSection, sidebarSections } from "@/app/core/sidebarSections";
import { hasFlowrun, pageGap, useEngine } from "@/app/core/engine";
import { DATA_PAGES, dataNavigation } from "@/app/core/dataNavigation";
import { FLOWRUN_GROUPS, FLOWRUN_PAGES, FLOWRUN_SECTIONS, flowrunItemOpen } from "@/app/core/flowrunNavigation";
import { SchemaPicker, chooseSchema, tablesHref, useDataSubnav } from "@/app/shell/DataNav";
import { useTableListHidden } from "@/app/core/secondaryNav";

import { Icon } from "@/shared/components/icons";
import { sectionsHost, useSections } from "@/shared/ui/navigation";
import { Select, Badge, Button, cn, copyToClipboard, Dialog, DotProgress, DotSpinner, Field, Loading, Popover, Sheet, stagger, Status, Table, useAction, useToast, when } from "@/shared/components/ui";
import { del, envPath, get, post, useApi } from "@/app/core/api";
import { KINDS } from "@/app/core/kinds";

// Highlight Data for each of its page destinations.
const DATA_SECTIONS = DATA_PAGES.map(([key]) => key);

/** The part of a page shown now, kept in ``?section=`` so a reload, a shared link and Back return to it. */
export function useSection(keys, fallback = Array.isArray(keys) ? keys[0] : undefined) {
  // ``keys`` is the list of sections, or a test for pages whose sections are their own records (``fn:checkout``).
  const valid = Array.isArray(keys) ? (value) => keys.includes(value) : keys;
  const read = () => {
    const value = new URLSearchParams(window.location.search).get("section");
    return value && valid(value) ? value : fallback;
  };
  const [section, setSection] = useState(read);
  useEffect(() => {
    const back = () => setSection(read());
    const onNav = () => setSection(read());
    window.addEventListener("popstate", back);
    window.addEventListener("locationchange", onNav);
    const origPush = history.pushState;
    const origReplace = history.replaceState;
    history.pushState = function (...args) {
      const result = origPush.apply(this, args);
      window.dispatchEvent(new Event("locationchange"));
      return result;
    };
    history.replaceState = function (...args) {
      const result = origReplace.apply(this, args);
      window.dispatchEvent(new Event("locationchange"));
      return result;
    };
    return () => {
      window.removeEventListener("popstate", back);
      window.removeEventListener("locationchange", onNav);
      history.pushState = origPush;
      history.replaceState = origReplace;
    };
    // keys are a constant list per page
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const choose = (next) => {
    setSection(next);
    const target = new URL(window.location.href);
    if (next === fallback) target.searchParams.delete("section");
    else target.searchParams.set("section", next);
    window.history.pushState(window.history.state, "", `${target.pathname}${target.search}`);
    window.dispatchEvent(new Event("locationchange"));
  };
  return [section, choose];
}

/** A secondary sidebar listing a page's sections: ``groups`` is ``[{ pinned?, items: [[key, label, sub?, extra?], …] }]``.
 *  A ``pinned`` group (e.g. actions that shouldn't scroll with a long list above them) renders fixed at the
 *  bottom of the sidebar instead of in the scrollable list — see ``SubNav``. */
export function sectionNav(title, groups, active, onSelect, extra = {}) {
  return {
    title,
    groups: groups.map((group) => ({
      pinned: group.pinned,
      items: group.items.map(([key, label, sub, more]) => ({ key, label, sub, ...(more || {}) })),
    })),
    active,
    onSelect,
    ...extra,
  };
}

/**
 * The sidebar, grouped by what a person is doing: Build (database, sign-in, files, policies and the
 * services beside them, with Flowrun, which holds everything that runs on its own), Connect (how the outside reaches the API), Monitor (how it is
 * doing) and Project (backups, secrets, plan). A page goes in the group of what it is
 * about. Every entry is a page; one with sections lists them under itself only while it is open. Keep it short enough to read
 * without scrolling: a deep section is found with ⌘K (see ``sectionDestinations``) rather than with another sidebar row.
 */
export const ENV_NAV = [
  { items: [["overview", "Overview"], ["pawa", "Pawa"]] },
  { title: "Build", items: [["data", "Database", "tables", "database"], ["users", "Users & sign-in"], ["storage", "Storage"], ["policies", "Policies"], ["realtime", "Realtime"], ["mail", "Mail"], ["flowrun", "FLOWRUN", "flows", "bolt"]] },
  { title: "Connect", items: [["explorer", "API reference"], ["mcp", "MCP server", null, "mcp"], ["integrations", "Integrations", null, "link"]] },
  { title: "Monitor", items: [["analytics", "Analytics", null, "overview"], ["traffic", "Traffic", null, "usage"], ["logs", "Logs", null, "book"], ["status", "Status page"]] },
  { title: "Project", items: [["backups", "Backups"], ["import", "Import", null, "upload"], ["secrets", "Secrets"], ["usage", "Usage & plan"], ["audit", "Audit log"], ["settings", "Settings", null, "settings"]] },
];

/** The sidebar of this project: Flowrun is only there when the project has it. */
export const navFor = (engine) => (hasFlowrun(engine) ? ENV_NAV : ENV_NAV.map((group) => ({ ...group, items: group.items.filter(([key]) => key !== "flowrun") })));

// The pastel each section wears on its sheet headers and empty states.
export const SECTION_TONES = {
  resources: "lavender", schemas: "sky", policies: "mint", routes: "peach",
  flows: "lavender", subscriptions: "rose", schedules: "butter", webhooks: "peach",
  "inbound-hooks": "mint", mail: "rose", buckets: "sky", storage: "sky",
};

const ENV_TONES = ["lavender", "peach", "mint", "butter", "sky", "rose"];

export function envTone(name, index = 0) {
  if (name === "production") return "peach";
  if (name === "development") return "mint";
  if (name === "staging") return "butter";
  return ENV_TONES[index % ENV_TONES.length];
}

export function envHref(env, section, child = "") {
  const path = section === "overview" ? "/" : `/${section}${child ? `/${child}` : ""}`;
  return path;
}

function useSidebarMode() {
  const [mode, setMode] = useState(() => {
    try { return localStorage.getItem("pawabase.sidebar") || "expanded"; } catch { return "expanded"; }
  });
  const choose = (next) => {
    setMode(next);
    try { localStorage.setItem("pawabase.sidebar", next); } catch { /* the choice lasts for this page only */ }
  };
  return [mode, choose];
}

/** True below the width where the sidebar becomes a slide-out menu. */
function useNarrow() {
  const query = "(max-width: 980px)";
  const [narrow, setNarrow] = useState(() => typeof window !== "undefined" && window.matchMedia(query).matches);
  useEffect(() => {
    const media = window.matchMedia(query);
    const change = () => setNarrow(media.matches);
    media.addEventListener("change", change);
    return () => media.removeEventListener("change", change);
  }, []);
  return narrow;
}

/** Closes a popover on Escape or a click outside it. */
function useDismiss(open, close, ref) {
  useEffect(() => {
    if (!open) return undefined;
    const key = (event) => { if (event.key === "Escape") close(); };
    const down = (event) => { if (ref.current && !ref.current.contains(event.target)) close(); };
    window.addEventListener("keydown", key);
    window.addEventListener("pointerdown", down);
    return () => { window.removeEventListener("keydown", key); window.removeEventListener("pointerdown", down); };
  }, [open, close, ref]);
}

/*
 * The sidebar's look. The shell carries data-sidebar="collapsed" when it is an icon rail (wide screens only) and data-nav="open" when the
 * narrow-screen drawer is out; pieces read those through the `group/shell` variants below.
 */
// Calm and airy: outline icons and plain words. The page you are on is a raised pill; a section you have open turns its name bold
// and hangs its own pages off a line that curves into each one. On the collapsed rail only the icons show.
const navItem = cn(
  "group/item relative flex min-h-[32px] w-full items-center gap-3 rounded-card border-0 bg-transparent px-3 text-left text-base font-medium text-muted transition-[color,background-color,box-shadow] duration-150",
  "hover:text-fg aria-[current=page]:bg-press aria-[current=page]:text-fg focus-visible:outline-1 focus-visible:-outline-offset-1 focus-visible:outline-line-hover",
  "navigation:group-data-[sidebar=collapsed]/shell:justify-center navigation:group-data-[sidebar=collapsed]/shell:px-0",
);
const navTile = "relative grid size-[18px] shrink-0 place-items-center text-faint transition-colors duration-150 [&_svg]:size-[18px] group-hover/item:text-muted group-aria-[current=page]/item:text-fg";
// FLOWRUN is a service of its own inside the project, so its link reads as a name: set in the code face, on a hairline plate, with the mark
// of a menu that opens beside it. No colour: it is told apart, not advertised.
const flowrunItem = "mt-1.5 border border-line bg-surface text-fg hover:border-line-hover navigation:group-data-[sidebar=collapsed]/shell:mt-1";
const flowrunName = "font-mono text-ui-sm font-semibold tracking-[0.12em]";
const navLabel = "min-w-0 flex-1 truncate whitespace-nowrap navigation:group-data-[sidebar=collapsed]/shell:hidden";
// A section's own pages: each hangs off the line that drops from the parent's icon, on a rounded elbow; the chosen one is a pill.
// In the second sidebar a page's sections are plain rows, with no line hanging from a parent.
// Sidebar items are flat rows: no radius, no tint. The current page is marked by a rule on its left edge and heavier text.
const flatItem = cn(
  "relative flex min-h-[32px] w-full items-center gap-2 rounded-none border-0 bg-transparent px-3 text-left text-body text-muted transition-colors duration-150",
  "hover:text-fg aria-[current=page]:font-medium aria-[current=page]:text-fg aria-[current=page]:shadow-[inset_2px_0_var(--color-fg)]",
);
const subItem = cn(
  "relative flex min-h-[32px] w-full items-center gap-2 rounded-none border-0 bg-transparent px-3 text-left text-body text-muted transition-colors duration-150",
  "hover:text-fg aria-[current=page]:font-medium aria-[current=page]:text-fg aria-[current=page]:shadow-[inset_2px_0_var(--color-fg)]",
  "before:pointer-events-none before:absolute before:-top-[17px] before:-left-[13px] before:h-[32px] before:w-[11px] before:rounded-bl-[10px] before:border-b before:border-l before:border-line-hover",
);
const navNote = "mx-2.5 my-4 text-ui text-muted";
// A group's name, quiet: it only says where one kind of page ends and the next begins.
const groupTitle = "px-3 pt-5 pb-1.5 text-xs font-medium text-faint";
// A group's name is also its switch: it folds the group away, and a folded group says how many pages it holds.
const groupToggle = "group/title flex w-full items-center gap-1.5 rounded-control border-0 bg-transparent px-3 pt-3.5 pb-1 text-left text-xs font-medium text-faint hover:text-muted";

/** Folders in the secondary sidebar: ``tree`` is ``[{ key, title, icon?, folders?: [{ key, title, items }], items? }]``.
 *  A folder opens on click; the one holding the active item, and every folder while searching, opens on its own. */
function SubNavTree({ tree, active, forceOpen, row }) {
  const [open, setOpen] = useState(() => new Set());
  const holds = (node) => (node.items || []).some((item) => item.key === active) || (node.folders || []).some(holds);
  useEffect(() => {
    if (!active) return;
    setOpen((current) => {
      const next = new Set(current);
      for (const node of tree) {
        if (holds(node)) next.add(node.key);
        for (const folder of node.folders || []) if (holds(folder)) next.add(folder.key);
      }
      return next;
    });
  // reopen when the active item changes
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active]);
  const toggle = (key) => setOpen((current) => { const next = new Set(current); next.has(key) ? next.delete(key) : next.add(key); return next; });
  const count = (node) => (node.items || []).length + (node.folders || []).reduce((sum, folder) => sum + count(folder), 0);
  const folder = (node, depth) => {
    const isOpen = forceOpen || open.has(node.key);
    return (
      <div key={node.key}>
        <button type="button" className={cn("flex min-h-8 w-full items-center gap-[7px] rounded-control border-0 bg-transparent px-2 py-1.5 text-left text-ui font-semibold text-fg hover:bg-hover", depth > 0 && "text-ui-sm font-medium-plus text-muted")} aria-expanded={isOpen} onClick={() => toggle(node.key)}>
          <Icon name="chevronRight" size={13} className={cn("flex-none text-faint transition-transform duration-150", isOpen && "rotate-90")} />
          {node.icon && <Icon name={node.icon} size={14} className="text-faint" />}
          <span className="min-w-0 flex-1">{node.title}</span>
          <span className="text-2xs font-semibold text-faint">{count(node)}</span>
        </button>
        {isOpen && (
          <div className="ml-[13px] flex animate-enter flex-col gap-px border-l border-line-strong pl-3">
            {(node.folders || []).map((child) => folder(child, depth + 1))}
            {(node.items || []).map(row)}
          </div>
        )}
      </div>
    );
  };
  return <div className="flex flex-col gap-px">{tree.map((node) => folder(node, 0))}</div>;
}

/** A section's own pages, listed under its entry in the sidebar. */
function SubNav({ subnav, flat }) {
  const row = (item) => {
    const body = (
      <>
        {item.badge && <span className={cn("min-w-[42px] rounded-chip bg-sunken px-1.5 py-px text-center font-mono text-3xs font-bold text-muted", { "bg-info-soft text-info": item.badgeTone === "blue", "bg-ok-soft text-ok": item.badgeTone === "green", "bg-warn-soft text-warn": item.badgeTone === "yellow", "bg-danger-soft text-danger": item.badgeTone === "red" })}>{item.badge}</span>}
        <span className={cn("min-w-0 flex-1 truncate", item.mono && "font-mono")}>{item.label}</span>
        {item.tag && <span className="text-2xs text-faint">{item.tag}</span>}
        {item.flag && <i className={cn("size-2 flex-none rounded-full", item.flag === "critical" ? "bg-danger" : "bg-warn")} />}
      </>
    );
    const active = subnav.active === item.key;
    if (subnav.rail) {
      const inner = (
        <>
          {item.icon && <span className={navTile}><Icon name={item.icon} size={18} /></span>}
          <span className={navLabel}>{item.label}</span>
          {item.tag && <span className="text-2xs font-normal text-faint">{item.tag}</span>}
          {item.flag && <i className={cn("size-2 flex-none rounded-full", item.flag === "critical" ? "bg-danger" : "bg-warn")} />}
        </>
      );
      return item.href
        ? <Link key={item.key} data-subnav href={item.href} className={navItem} aria-current={active ? "page" : undefined}>{inner}</Link>
        : <button key={item.key} type="button" data-subnav className={navItem} aria-current={active ? "page" : undefined} onClick={() => subnav.onSelect(item.key)}>{inner}</button>;
    }
    return item.href ? (
      <Link key={item.key} data-tour={`sub-${item.key}`} data-subnav href={item.href} className={flat ? flatItem : subItem} aria-current={active ? "page" : undefined}>{body}{item.external && <Icon name="chevronRight" size={13} className="text-faint" />}</Link>
    ) : (
      <button key={item.key} type="button" data-subnav className={flat ? flatItem : subItem} aria-current={active ? "page" : undefined} title={item.title || item.label} onClick={() => subnav.onSelect(item.key)}>{body}</button>
    );
  };
  return (
    <div className="flex w-full flex-col" aria-label={subnav.title}>
      {subnav.search && (
        <label className="mx-1.5 mt-1.5 mb-2 flex h-control items-center gap-2 rounded-control border border-field-line bg-field px-2.5 text-faint focus-within:border-brand">
          <Icon name="search" size={14} />
          <input className="h-full min-h-0 flex-1 border-0 bg-transparent p-0 text-ui shadow-none focus:ring-0 focus:shadow-none" value={subnav.search.value} onChange={(event) => subnav.search.onChange(event.target.value)} placeholder={subnav.search.placeholder} aria-label={subnav.search.placeholder} />
        </label>
      )}
      <div className="flex flex-col">
        {subnav.loading && <p className={cn(navNote, "flex items-center gap-2")}><DotSpinner label={null} />Loading…</p>}
        {subnav.tree && !subnav.loading && subnav.tree.length === 0 && <p className={navNote}>{subnav.empty || "Nothing here yet."}</p>}
        {subnav.tree && <SubNavTree tree={subnav.tree} active={subnav.active} forceOpen={subnav.expandAll} row={row} />}
        {!subnav.tree && !subnav.loading && subnav.groups.every((group) => group.items.length === 0) && <p className={navNote}>{subnav.empty || "Nothing here yet."}</p>}
        {!subnav.tree && subnav.groups.filter((g) => !g.pinned).map((group, index) => (group.items.length > 0 || group.empty) && (
          <div key={index} className="flex flex-col gap-0.5">
            {subnav.rail && group.title && <div className={groupTitle}>{group.title}</div>}
            {group.items.map(row)}
            {group.items.length === 0 && group.empty && <p className="mx-2.5 mt-0.5 mb-2.5 text-ui-sm text-muted">{group.empty}</p>}
          </div>
        ))}
      </div>
      {subnav.note && <div className="px-2.5 py-2.5 text-xs text-muted">{subnav.note}</div>}
      {!subnav.tree && subnav.groups.filter((g) => g.pinned && g.items.length > 0).map((group, index) => (
        <div key={`pinned-${index}`} className="mt-1.5 flex flex-col gap-px">
          {group.items.map(row)}
        </div>
      ))}
    </div>
  );
}

/** The pages inside the open page, as a second sidebar: the page's name, then its sections in groups. Nothing shows when it has none. */
function SecondaryNav({ env, section, subnav, flowPage }) {
  const sections = useSections();
  const entry = navEntry(section);
  const navKey = entry?.[0];
  const label = entry?.[1];
  const here = useAddressSection(navKey, true);
  const drift = useApi(navKey === "data" && env ? envPath(env, "/schema/drift") : null, { interval: 60000 });
  const drifted = navKey === "data" && (drift.data?.drifted || 0) > 0;
  const gap = pageGap(section, useEngine());
  if (!env || !entry || gap) return null;
  if (navKey === "data") return <DataSidebar env={env} section={section} drifted={drifted} />;
  if (navKey === "flowrun") return flowPage ? null : <FlowrunSidebar env={env} section={section} label={label} />; // the flow editor fills the screen
  if (navKey === "users") return <AuthSidebar env={env} section={section} label={label} />;
  let nested = null;
  if (!sections) {
    nested = navKey === "data" ? dataNavigation(env, section, drifted ? { history: "warn" } : {})
      : navKey === "users" ? groupMenu(env, "users", label, AUTH_GROUPS, true, false, AUTH_PAGES, section)
      : !PAGE_TABS.has(navKey) && subnav ? subnav
      : PAGE_TABS.has(navKey) ? null : sidebarSections(navKey, (to, child) => envHref(env, to, child), here);
  }
  if (!sections && !nested) return null;
  const several = sections && sections.groups.length > 1;
  return (
    <aside className="hidden w-[236px] shrink-0 flex-col overflow-y-auto border-r border-line bg-canvas navigation:flex" aria-label={`${label} pages`}>
      <h2 className="sticky top-0 z-1 m-0 border-b border-line bg-canvas px-5 pt-[18px] pb-3 text-heading font-semibold tracking-[-0.01em]">{label}</h2>
      <div className="flex flex-col px-3 pt-4 pb-6">
        {sections ? sections.groups.map((group, index) => (
          <div key={group.title} role="group" aria-label={group.title} className={cn("flex flex-col gap-0.5", index > 0 && "mt-5")}>
            {(several || index > 0) && <div className={groupTitle}>{group.title}</div>}
            {group.items.map(([key, name, icon]) => (
              <button key={key} type="button" data-subnav className={navItem} aria-current={sections.value === key ? "page" : undefined} onClick={() => sections.onChange(key)}>
                {icon && <span className={navTile}><Icon name={icon} size={18} /></span>}
                <span className={navLabel}>{name}</span>
              </button>
            ))}
          </div>
        )) : <SubNav subnav={{ ...nested, action: undefined, create: undefined, rail: nested.rail ?? Boolean(nested.groups) }} flat />}
        {sections && navKey === "settings" && <OrgLinks />}
        {sections && navKey === "users" && (
          <div role="group" aria-label="More" className="mt-5 flex flex-col gap-0.5">
            <div className="px-3 pb-1.5 font-mono text-2xs font-medium tracking-[0.08em] text-faint uppercase">More</div>
            {AUTH_PAGES.map((item) => <Link key={item.key} href={envHref(env, item.page)} data-subnav className={flatItem} aria-current={section === item.page ? "page" : undefined}>{item.label}</Link>)}
          </div>
        )}
      </div>
    </aside>
  );
}

/** Pages that belong to the organization, not this project: set apart under a rule at the foot of the Settings sidebar. */
const ORG_LINKS = [["Billing", "billing", ""], ["Usage", "usage", "/usage"], ["Payments", "layers", "/payments"], ["Team", "users", "/../settings/team"]];

function OrgLinks() {
  const org = typeof window === "undefined" ? undefined : projectAddress(window.location.pathname)?.org;
  if (!org) return null;
  return (
    <div role="group" aria-label="Organization" className="mt-5 flex flex-col gap-0.5 border-t border-line pt-4">
      <div className={groupTitle}>Organization</div>
      {ORG_LINKS.map(([name, icon, path]) => (
        <a key={name} href={path.startsWith("/..") ? `/${org}/settings/team` : `/${org}/billing${path}`} data-subnav className={navItem}>
          <span className={navTile}><Icon name={icon} size={18} /></span>
          <span className={navLabel}>{name}</span>
          <Icon name="arrowUpRight" size={14} className="ml-auto text-faint" />
        </a>
      ))}
    </div>
  );
}

/** Users & auth's second sidebar: its eight entries. Each opens its page at the first tab; the page's tabs hold the rest. */
function AuthSidebar({ env, section, label }) {
  const current = typeof window === "undefined" ? null : new URLSearchParams(window.location.search).get("section");
  const here = (group) => group.items.some(([key]) => key === (current || section));
  return (
    <aside className="hidden w-[236px] shrink-0 flex-col border-r border-line bg-canvas navigation:flex" aria-label={`${label} pages`}>
      <h2 className="m-0 shrink-0 border-b border-line px-5 pt-[18px] pb-3 text-heading font-semibold tracking-[-0.01em]">{label}</h2>
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-3 pt-3 pb-6">
        {AUTH_GROUPS.map((group, index) => {
          const [first] = group.items;
          const to = first[3] ? envHref(env, first[3]) : `${envHref(env, "users")}?section=${first[0]}`;
          const divided = index > 0 && AUTH_GROUPS[index - 1].section !== group.section;
          return (
            <div key={group.title} className={cn("flex flex-col gap-0.5", divided && "-mx-3 mt-3 border-t border-line px-3 pt-3")}>
              <Link href={to} data-subnav className={flatItem} aria-current={here(group) ? "page" : undefined}>
                <span className="min-w-0 flex-1 truncate">{group.title}</span>
              </Link>
            </div>
          );
        })}
      </div>
    </aside>
  );
}

/** Flowrun's pages as links, for its second sidebar and, on a narrow screen, under its link in the menu. */
function FlowrunLinks({ env, section }) {
  useAddressSection("flowrun", true); // the address can change which entry is open without changing the page
  const search = typeof window === "undefined" ? "" : window.location.search;
  return FLOWRUN_GROUPS.map((group, index) => (
    <div key={group.title || "pages"} role="group" aria-label={group.title || "FLOWRUN"} className={cn("flex flex-col gap-0.5", index > 0 && "mt-2")}>
      {group.title && <div className={groupTitle}>{group.title}</div>}
      {group.items.map((item) => {
        const [page, name, icon, part] = item;
        return (
          <Link key={`${page}${part || ""}`} href={`${envHref(env, page)}${part ? `?section=${part}` : ""}`} data-subnav data-tour={part ? undefined : `nav-${page}`} className={navItem} aria-current={flowrunItemOpen(item, section, search) ? "page" : undefined}>
            <span className={navTile}><Icon name={icon} size={18} /></span>
            <span className="min-w-0 flex-1 truncate">{name}</span>
          </Link>
        );
      })}
    </div>
  ));
}

function FlowrunSidebar({ env, section, label }) {
  return (
    <aside className="hidden w-[236px] shrink-0 flex-col border-r border-line bg-canvas navigation:flex" aria-label={`${label} pages`}>
      <h2 className="m-0 flex shrink-0 items-center gap-2 border-b border-line px-5 pt-[18px] pb-3 text-heading leading-none font-semibold"><Icon name="bolt" size={16} /><span className="font-mono text-base leading-[1.5] tracking-[0.12em]">{label}</span></h2>
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-3 pt-4 pb-6"><FlowrunLinks env={env} section={section} /></div>
    </aside>
  );
}

/** Database's second sidebar: the tables (search and create at the top, each with its own menu), and the other Database pages pinned at the foot. */
function DataSidebar({ env, section, drifted }) {
  const [query, setQuery] = useState("");
  const { tables: listed, schemas, schema, own, locked, loading, reload } = useDataSubnav(env, section === "tables" ? "tables" : section);
  const current = typeof window === "undefined" ? null : new URLSearchParams(window.location.search).get("table");
  const folded = useTableListHidden();
  if (folded) return null;
  const tables = listed.filter((t) => t.name.toLowerCase().includes(query.trim().toLowerCase())).sort((a, b) => a.name.localeCompare(b.name));
  const pinned = DATA_PAGES.filter(([key]) => key !== "tables");
  return (
    <aside className="hidden w-[236px] shrink-0 flex-col border-r border-line bg-canvas navigation:flex" aria-label="Database pages">
      <h2 className="m-0 shrink-0 border-b border-line px-5 pt-[18px] pb-3 text-heading font-semibold tracking-[-0.01em]">Tables</h2>
      <div className="flex shrink-0 flex-col gap-2.5 px-3 pt-3 pb-3">
        <SchemaPicker schemas={schemas} value={schema} own={own} onChange={chooseSchema} />
        <input className="h-8 w-full rounded-control border border-line bg-surface px-2.5 text-ui-sm" placeholder="Search tables" aria-label="Search tables" value={query} onChange={(e) => setQuery(e.target.value)} />
        {locked
          ? <div className="flex h-8 w-full items-center justify-center gap-1.5 rounded-control border border-line bg-sunken text-ui-sm text-faint" title="Only public can be changed"><Icon name="lock" size={13} />Read only</div>
          : <Link href={envHref(env, "tables") + "?new=1"} className="flex h-8 w-full items-center justify-center gap-1.5 rounded-control border border-line-strong bg-surface text-ui-sm font-medium text-fg hover:bg-hover"><Icon name="plus" size={13} />New table</Link>}
      </div>
      <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto px-3 pb-3">
        {tables.map((t) => (
          <div key={`${t.schema || own}.${t.name}`} className="group/row relative flex items-center">
            <Link href={tablesHref(env, t.name, schema, own)} data-subnav className={cn(flatItem, "min-w-0 flex-1 truncate pr-9 font-mono text-ui-sm")} aria-current={section === "tables" && current === t.name ? "page" : undefined} title={t.name}>
              <Icon name={locked ? "lock" : "resources"} size={14} className="mr-1.5 inline-block align-[-2px] text-faint" />{t.name}
            </Link>
            <TableMenu env={env} table={t} names={listed.map((x) => x.name)} onChanged={reload} locked={locked} schema={schema} own={own} />
          </div>
        ))}
        {!tables.length && <div className="px-3 py-2 text-ui-sm text-faint">{loading ? "Loading…" : (query ? "No tables match." : "No tables yet.")}</div>}
      </div>
      <div className="flex shrink-0 flex-col gap-0.5 border-t border-line px-3 py-2.5">
        {pinned.map(([key, label, icon]) => (
          <Link key={key} href={envHref(env, key)} data-subnav className={flatItem} aria-current={section === key ? "page" : undefined}>
            <Icon name={icon} size={15} className="shrink-0 text-faint" /><span className="min-w-0 flex-1 truncate">{label}</span>
            {key === "history" && drifted && <i className="size-2 rounded-full bg-warn" title="Tables need a migration" />}
          </Link>
        ))}
      </div>
    </aside>
  );
}

/** The menu on each table in the Database list: copy, duplicate and delete. */
function TableMenu({ env, table, names, onChanged, locked = false, schema, own }) {
  const toast = useToast();
  const [confirming, setConfirming] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const { name, resource } = table;
  const run = async (work, done) => {
    setBusy(true);
    try { await work(); if (done) toast(done, "ok"); onChanged?.(); }
    catch (error) { toast(error?.message || "That did not work", "error"); }
    finally { setBusy(false); }
  };
  const copyName = () => run(async () => { if (!(await copyToClipboard(name))) throw new Error("Could not copy"); }, "Name copied");
  const copyDefinition = () => run(async () => {
    const info = await get(envPath(env, `/database/tables/${encodeURIComponent(name)}`), { params: schema && schema !== own ? { schema } : undefined });
    if (!(await copyToClipboard(JSON.stringify(info, null, 2)))) throw new Error("Could not copy");
  }, "Table definition copied");
  const duplicate = () => run(async () => {
    if (!resource) throw new Error("Only tables defined as resources can be duplicated");
    const source = await get(envPath(env, `/resources/${encodeURIComponent(resource)}`));
    const body = Object.fromEntries(Object.keys(KINDS.resources.blank).filter((key) => key in source).map((key) => [key, source[key]]));
    const taken = new Set(names);
    let copy = `${name}_copy`, n = 2;
    while (taken.has(copy)) copy = `${name}_copy${n++}`;
    await post(envPath(env, "/resources"), { ...body, name: copy, provision_table: true });
  }, `${name} duplicated (structure only, no rows)`);
  const remove = () => run(async () => {
    if (locked) throw new Error("This schema is read-only. Only public can be changed.");
    if (resource) await post(envPath(env, `/resources/${encodeURIComponent(resource)}/delete`), { confirm: name });
    else await del(envPath(env, `/database/tables/${encodeURIComponent(name)}`), { params: schema && schema !== own ? { schema } : undefined });
    setConfirming(false); setTyped("");
  }, `${name} was deleted. Restore it from Recently deleted on the Tables page.`);
  const item = "flex w-full items-center gap-2 rounded-control border-0 bg-transparent px-2.5 py-2 text-left text-ui-sm text-fg hover:bg-hover disabled:opacity-50";
  return (
    <>
      <Popover
        label={`Actions for ${name}`}
        width={200}
        align="end"
        trigger={(props) => (
          <button type="button" {...props} aria-label={`Actions for ${name}`} className="absolute top-1/2 right-1 grid size-7 -translate-y-1/2 place-items-center rounded-control border-0 bg-transparent p-0 text-faint opacity-0 hover:bg-hover hover:text-fg group-hover/row:opacity-100 aria-expanded:opacity-100 focus-visible:opacity-100">
            <Icon name="more" size={15} />
          </button>
        )}
      >
        {({ close }) => (
          <div className="flex flex-col p-1" role="menu">
            <button type="button" role="menuitem" className={item} disabled={busy} onClick={() => { close(); copyDefinition(); }}><Icon name="copy" size={14} />Copy table</button>
            <button type="button" role="menuitem" className={item} disabled={busy} onClick={() => { close(); copyName(); }}><Icon name="copy" size={14} />Copy name</button>
            <button type="button" role="menuitem" className={item} disabled={busy || locked || !resource} onClick={() => { close(); duplicate(); }}><Icon name="plus" size={14} />Duplicate</button>
            <button type="button" role="menuitem" className={cn(item, "text-danger")} disabled={busy || locked} onClick={() => { close(); setConfirming(true); }}><Icon name="trash" size={14} />Delete</button>
          </div>
        )}
      </Popover>
      {confirming && (
        <Dialog
          title={`Delete ${name}?`}
          onClose={() => { setConfirming(false); setTyped(""); }}
          footer={<><Button onClick={() => { setConfirming(false); setTyped(""); }}>Cancel</Button><Button variant="danger" disabled={busy || typed !== name} onClick={remove}>Delete table</Button></>}
        >
          <p className="m-0 text-ui text-muted">The table and its definition are removed, and its API stops. Nothing is lost yet: the rows stay aside and can be brought back from Recently deleted on the Tables page.</p>
          <Field label={<>Type <span className="font-mono">{name}</span> to confirm</>}>
            <input className="h-9 w-full rounded-control border border-line bg-surface px-2.5 font-mono text-ui-sm" value={typed} onChange={(e) => setTyped(e.target.value)} aria-label="Confirm table name" />
          </Field>
        </Dialog>
      )}
    </>
  );
}

/** The section of *page* that the address names, kept up to date as it changes; null while another page is open. */
function useAddressSection(page, active) {
  const [, redraw] = useState(0);
  useEffect(() => {
    if (!active) return undefined;
    const again = () => redraw((n) => n + 1);
    for (const name of ["popstate", "hashchange", "locationchange"]) window.addEventListener(name, again);
    return () => { for (const name of ["popstate", "hashchange", "locationchange"]) window.removeEventListener(name, again); };
  }, [active]);
  return active ? currentSection(page) || page : null;
}

// These pages are one sidebar link. Their sections are tabs on the page, the way Realtime works.
const PAGE_TABS = new Set(["traffic", "api-docs", "explorer", "storage", "realtime", "mail", "flows", "subscriptions", "settings"]);

function groupOpen(groups, hash) {
  try {
    const named = hash ? window.location.hash.replace("#", "") : new URLSearchParams(window.location.search).get("section");
    return groups.find((group) => group.items.some(([key]) => key === named))?.title || groups[0].title;
  } catch { return groups[0].title; }
}

function groupMenu(env, page, label, groups, active, hash = false, pages = [], section = null) {
  const href = (key) => (hash ? `${envHref(env, page)}#${key}` : `${envHref(env, page)}?section=${encodeURIComponent(key)}`);
  // Pages with an address of their own sit beside the groups; one of them being open means no group is.
  const own = pages.find((item) => item.page === section);
  return {
    title: label,
    active: active ? (own ? own.key : groupOpen(groups, hash)) : null,
    groups: [{ items: [...groups.map((group) => ({ key: group.title, label: group.title, href: href(group.items[0][0]) })), ...pages.map((item) => ({ key: item.key, label: item.label, href: envHref(env, item.page) }))] }],
  };
}

/** Pawa's link: the mascot in a small round tile, where other links have an icon. */
function navIcon(navKey, icon) {
  if (navKey === "pawa") {
    return <BrandMark size={18} alt="" />;
  }
  return <Icon name={icon || navKey} size={18} />;
}

/** Pages still in beta: the sidebar says so next to their name. */
const BETA_PAGES = new Set(["import"]);

export function NavigationItem({ item: [navKey, label, to, icon], env, section, subnav, onExpand, onNavigate }) {
  const active = holdsSection([navKey], section);
  const live = active && !PAGE_TABS.has(navKey) ? subnav : null;
  // Pages with several sections list them here even when another page is open, so any of them is one click away.
  const here = useAddressSection(navKey, active);
  // These drop down to their groups. The pages inside a group are the tabs on that page.
  const menu = navKey === "users" ? groupMenu(env, "users", label, AUTH_GROUPS, active, false, AUTH_PAGES, section) : null;
  // Tables that no longer match their definitions: Data and its Migrations page carry a dot until someone has looked.
  const drift = useApi(navKey === "data" && env ? envPath(env, "/schema/drift") : null, { interval: 60000 });
  const drifted = navKey === "data" && (drift.data?.drifted || 0) > 0;
  // The pages inside a page are listed in the second sidebar (SecondaryNav), not under it: the main sidebar stays one flat list.
  const nested = null; // eslint-disable-line no-unused-vars
  void [live, menu, here];
  // The sections show while their page is open; the chevron peeks at another page's without leaving this one.
  const [open, setOpen] = useState(active);
  useEffect(() => { setOpen(active); }, [active]);
  const href = envHref(env, to || navKey);
  const gap = pageGap(navKey, useEngine()); // a page this project leaves out stays in the list, fainter; opening it says why
  const named = navKey === "flowrun";
  if (!nested) return <Link data-tour={`nav-${navKey}`} href={href} title={gap?.title} className={cn(navItem, named && flowrunItem, gap && "text-faint")} aria-label={label} data-label={label} aria-current={active ? "page" : undefined}><span className={cn(navTile, named && "text-fg")}>{navIcon(navKey, icon)}</span><span className={cn(navLabel, named && flowrunName)}>{label}</span>{named && <Icon name="chevronRight" size={14} className="shrink-0 text-faint transition-transform duration-150 group-hover/item:translate-x-0.5 navigation:group-data-[sidebar=collapsed]/shell:hidden" />}{drifted && <i className="size-2 flex-none rounded-full bg-warn" title="Tables need a migration" />}{BETA_PAGES.has(navKey) && <span title={`${label} is in beta`} className="ml-auto shrink-0 rounded-chip border border-line px-1.5 py-px font-mono text-3xs leading-[14px] font-semibold uppercase tracking-[0.08em] text-faint navigation:group-data-[sidebar=collapsed]/shell:hidden">Beta</span>}</Link>;
  return <div>
    <div className="relative">
      <Link data-tour={`nav-${navKey}`} href={href} className={cn(navItem, "pr-9", active && "text-fg")} aria-label={label} data-label={label} onClick={() => onExpand()}>
        <span className={cn(navTile, active && "text-fg")}>{navIcon(navKey, icon)}</span><span className={cn(navLabel, active && "font-semibold text-fg")}>{label}</span>
        {drifted && <i className="size-2 flex-none rounded-full bg-warn" title="Tables need a migration" />}
      </Link>
      <button type="button" className="absolute top-1/2 right-1 grid size-7 -translate-y-1/2 place-items-center rounded-control border-0 bg-transparent p-0 text-faint hover:bg-hover hover:text-fg navigation:group-data-[sidebar=collapsed]/shell:hidden" aria-label={`${open ? "Hide" : "Show"} ${label} pages`} aria-expanded={open} aria-controls={`navigation-${navKey}`} onClick={() => { onExpand(); setOpen(!open); }}>
        <Icon name="chevronDown" size={14} className={cn("size-3.5 transition-transform duration-200", open && "rotate-180")} />
      </button>
    </div>
    {open && <div id={`navigation-${navKey}`} className="mt-0.5 mb-1.5 ml-[21px] flex animate-enter flex-col gap-0.5 pl-[13px] navigation:group-data-[sidebar=collapsed]/shell:hidden" onClick={(event) => { if (event.target.closest("[data-subnav]")) onNavigate?.(); }}>
      {(nested.action || nested.create) && <div>{[nested.action, nested.create].filter(Boolean).map((action, index) => <button key={index} type="button" className="flex w-full items-center gap-1.5 border-0 bg-transparent px-2.5 py-2 text-left text-2xs text-brand-fg" onClick={action.onClick}><Icon name="plus" size={13} />{action.label}</button>)}</div>}
      <SubNav subnav={{ ...nested, action: undefined, create: undefined }} />
    </div>}
  </div>;
}

/** Whether *item* is the page open now, or one of its sections or sub-pages is. */
function holdsSection([navKey], section) {
  // A page of Flowrun (Webhooks, Events) is never claimed by a sign-in tab that happens to share its name.
  return section === navKey || (navKey === "users" && !FLOWRUN_SECTIONS.has(section) && !ENV_NAV.some((group) => group.items.some(([key]) => key === section)) && AUTH_GROUPS.some((group) => group.items.some(([key]) => key === section))) || (navKey === "data" && DATA_SECTIONS.includes(section)) || (navKey === "flowrun" && FLOWRUN_SECTIONS.has(section)) || (navKey === "explorer" && ["api-docs"].includes(section));
}

/** One group of the sidebar. Its name folds it away (remembered); the group holding the open page never folds. */
function NavGroup({ group, children, section }) {
  const key = `pawabase.navgroup.${group.title}`;
  const here = group.items.some((item) => holdsSection(item, section));
  const [folded, setFolded] = useState(() => { try { return localStorage.getItem(key) === "folded"; } catch { return false; } });
  const fold = () => { const next = !folded; setFolded(next); try { localStorage.setItem(key, next ? "folded" : "open"); } catch { /* lasts for this page */ } };
  const shut = folded && !here;
  return (
    <div role="group" aria-label={group.title} className="mt-1">
      <button type="button" className={cn(groupToggle, "navigation:group-data-[sidebar=collapsed]/shell:hidden")} aria-expanded={!shut} onClick={fold}>
        <span className="min-w-0 flex-1">{group.title}</span>
        {shut && <span className="tabular-nums">{children.length}</span>}
        <Icon name="chevronDown" size={12} className={cn("size-3 opacity-0 transition duration-150 group-hover/title:opacity-100 group-focus-visible/title:opacity-100", shut && "-rotate-90 opacity-100")} />
      </button>
      {/* On the icon rail every group shows: there are no names there to unfold it by. */}
      <div className={cn("flex flex-col gap-0.5", shut && "hidden navigation:group-data-[sidebar=collapsed]/shell:flex")}>{children}</div>
    </div>
  );
}

/** The sidebar entry a section belongs to. */
function navEntry(section) {
  for (const group of ENV_NAV) for (const item of group.items) if (holdsSection(item, section)) return item;
  return null;
}

// The pages under a sidebar entry, by section, for the second step of the breadcrumb.
const SUB_PAGES = Object.fromEntries([
  ...DATA_PAGES.map(([key, label]) => [key, label]),
  ...AUTH_PAGES.map((item) => [item.page, item.label]),
  ...FLOWRUN_PAGES,
  ["events", "Events"],
  ["api-docs", "API docs"],
]);

const crumbText = (c) => (typeof c === "string" ? c : typeof c?.props?.children === "string" ? c.props.children : "");

/**
 * The page header's breadcrumb, from the outside in: the sidebar entry (with its icon), the page under it, then what the page
 * names (its crumbs, or its title when it names something deeper, such as an open table). Steps that repeat are dropped.
 */
function pageTrail(env, section, title, crumbs) {
  const entry = navEntry(section);
  if (!entry) return { icon: null, steps: [title].filter(Boolean) };
  const [navKey, label, to, icon] = entry;
  const steps = [{ label, href: env ? envHref(env, to || navKey) : undefined }];
  if (section !== navKey && SUB_PAGES[section] && SUB_PAGES[section] !== label) steps.push({ label: SUB_PAGES[section], href: env ? envHref(env, section) : undefined });
  const seen = (text) => steps.some((s) => String(s.label).toLowerCase() === String(text).toLowerCase());
  // A page that is the sidebar entry itself (Users & auth under Users & sign-in) does not repeat its own name.
  const rest = crumbs.length ? crumbs : title && navKey !== "overview" && navKey !== "flowrun" && section !== navKey ? [title] : [];
  for (const c of rest) { const text = crumbText(c); if (text && seen(text)) continue; steps.push({ label: text || c }); }
  return { icon: navIcon(navKey, icon), steps };
}


const NAV_SCROLL = "pawabase.nav.scroll";

/**
 * Keep the sidebar where the person scrolled it. Only their own scrolling is remembered (wheel, touch, keys, the scroll bar):
 * while a page loads the list can shrink for a moment (a section closing, the next page's links arriving), and the browser then
 * clamps the scroll to the top; that is not a choice to remember. Whenever the list's content changes the remembered position is put
 * back, and the link for the page you are on is scrolled into view only if it is out of sight.
 */
function useNavScroll(url) {
  const ref = useRef(null);
  const kept = useRef(0);
  const touched = useRef(0);
  useLayoutEffect(() => {
    const nav = ref.current;
    if (!nav) return undefined;
    try { kept.current = Number(sessionStorage.getItem(NAV_SCROLL)) || 0; } catch { /* starts at the top */ }
    nav.scrollTop = kept.current;
    const mine = () => { touched.current = performance.now(); };
    const bar = (event) => { if (event.target === nav) mine(); };
    const onScroll = () => {
      if (performance.now() - touched.current > 1200) return;
      kept.current = nav.scrollTop;
      try { sessionStorage.setItem(NAV_SCROLL, String(kept.current)); } catch { /* not kept */ }
    };
    const restore = () => { if (performance.now() - touched.current > 1200 && nav.scrollTop !== kept.current) nav.scrollTop = kept.current; };
    const watch = new MutationObserver(() => requestAnimationFrame(restore));
    watch.observe(nav, { childList: true, subtree: true });
    nav.addEventListener("wheel", mine, { passive: true });
    nav.addEventListener("touchmove", mine, { passive: true });
    nav.addEventListener("keydown", mine);
    nav.addEventListener("pointerdown", bar);
    nav.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      watch.disconnect();
      nav.removeEventListener("wheel", mine);
      nav.removeEventListener("touchmove", mine);
      nav.removeEventListener("keydown", mine);
      nav.removeEventListener("pointerdown", bar);
      nav.removeEventListener("scroll", onScroll);
    };
  }, []);
  useLayoutEffect(() => {
    const nav = ref.current;
    if (!nav) return undefined;
    nav.scrollTop = kept.current;
    const frame = requestAnimationFrame(() => {
      nav.scrollTop = kept.current;
      const active = nav.querySelector("[aria-current=page]");
      if (!active) return;
      const box = nav.getBoundingClientRect();
      const item = active.getBoundingClientRect();
      if (item.top < box.top || item.bottom > box.bottom) {
        active.scrollIntoView({ block: "nearest" });
        kept.current = nav.scrollTop;
        try { sessionStorage.setItem(NAV_SCROLL, String(kept.current)); } catch { /* not kept */ }
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [url]);
  return ref;
}

const MOD = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl+";

/** On the icon-only rail the labels are hidden, so a tooltip beside the hovered icon says what it is. */
function RailTip({ tip }) {
  if (!tip || typeof document === "undefined") return null;
  return createPortal(<div role="tooltip" className="pointer-events-none fixed z-1200 -translate-y-1/2 animate-fade rounded-control bg-fg px-2.5 py-1.5 text-ui-sm leading-none font-medium whitespace-nowrap text-chrome shadow-float" style={{ top: tip.top, left: tip.left }}>{tip.label}</div>, document.body);
}

/** The project navigation: the grouped pages and Settings, plus the handle on the sidebar's edge that collapses it. */
export function Sidebar({ env, envs, section, subnav, name, sidebar, setSidebar, navRef, setNavOpen, confined, runtime, studioProject, onCreateEnv }) {
  const [tip, setTip] = useState(null);
  const engine = useEngine();
  const collapsed = sidebar === "collapsed";
  const flip = () => setSidebar(sidebar === "expanded" ? "collapsed" : "expanded");
  useEffect(() => { if (!collapsed) setTip(null); }, [collapsed]);
  const point = (event) => {
    if (!collapsed) return;
    const target = event.target.closest?.("[data-label]");
    if (!target) { setTip(null); return; }
    const box = target.getBoundingClientRect();
    setTip({ label: target.dataset.label, top: box.top + box.height / 2, left: box.right + 12 });
  };
  return (
    <>
      <aside
        className={cn(
          "absolute inset-y-0 left-0 z-30 flex h-full min-h-0 w-[272px] flex-col border-r border-line bg-canvas transition-[width] duration-200 ease-smooth",
          "navigation:group-data-[sidebar=collapsed]/shell:w-16",
          "max-navigation:fixed max-navigation:z-45 max-navigation:w-[292px] max-navigation:-translate-x-[105%] max-navigation:transition-transform max-navigation:group-data-[nav=open]/shell:translate-x-0",
        )}
        aria-label="Project navigation"
      >
        {/* the project (its menu also holds the environment), and the sidebar's own toggle; who you are is at the foot */}
        <div className="flex shrink-0 items-center gap-1 px-3 pt-3 pb-1 navigation:group-data-[sidebar=collapsed]/shell:flex-col navigation:group-data-[sidebar=collapsed]/shell:px-[9px]">
          <div className="min-w-0 flex-1 navigation:group-data-[sidebar=collapsed]/shell:hidden" />
          <Button variant="ghost" size="icon-sm" className="hidden max-navigation:inline-flex" aria-label="Close navigation" onClick={() => setNavOpen(false)}><Icon name="x" size={17} /></Button>
        </div>
        {/* finding things */}
        <div className="shrink-0 px-3 pt-1.5 pb-1 navigation:group-data-[sidebar=collapsed]/shell:flex navigation:group-data-[sidebar=collapsed]/shell:justify-center"><CommandSearch variant="sidebar" /></div>
        <nav className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto px-3 pt-2.5 pb-3 navigation:group-data-[sidebar=collapsed]/shell:px-[9px]" aria-label="Project pages" ref={navRef} onMouseOver={point} onMouseLeave={() => setTip(null)} onScroll={() => setTip(null)}>
          {env ? (
            navFor(engine).filter((group) => !group.footer).map((group) => {
              const rows = group.items.map((item) => (
                <div key={item[0]}>
                  <NavigationItem item={item} env={env} section={section} subnav={subnav} onNavigate={() => setNavOpen(false)} onExpand={() => { if (sidebar !== "expanded") setSidebar("expanded"); }} />
                  {/* the second sidebar has no room on a narrow screen, so its links are here instead */}
                  {item[0] === "flowrun" && FLOWRUN_SECTIONS.has(section) && <div className="mt-0.5 ml-5 border-l border-line pl-2 navigation:hidden"><FlowrunLinks env={env} section={section} /></div>}
                </div>
              ));
              return group.title ? <NavGroup key={group.title} group={group} section={section}>{rows}</NavGroup> : <div key="top" role="group" aria-label="Overview" className="flex flex-col gap-0.5">{rows}</div>;
            })
          ) : (
            <>
              <div className={cn(groupTitle, "navigation:group-data-[sidebar=collapsed]/shell:hidden")}>{name}</div>
              {(envs || []).map((e) => (
                <Link key={e.name} href={envHref(e.name, "overview")} data-label={e.name} className={navItem}>
                  <span className="grid size-[18px] shrink-0 place-items-center rounded-chip border border-line-strong bg-sunken text-3xs font-extrabold text-fg">{e.name.slice(0, 1).toUpperCase()}</span>
                  <span className={navLabel}>{e.name}</span>
                </Link>
              ))}
            </>
          )}
        </nav>
        <footer className="flex shrink-0 flex-col gap-0.5 border-t border-line px-3 py-2.5 navigation:group-data-[sidebar=collapsed]/shell:px-[9px]">
          {/* who is signed in, then the two switches: light or dark, and the sidebar itself (a rail of icons when closed) */}
          <div className="flex items-center gap-1 navigation:group-data-[sidebar=collapsed]/shell:flex-col">
            <div className="min-w-0 flex-1 navigation:group-data-[sidebar=collapsed]/shell:w-full">
              <SidebarAccount org={typeof window === "undefined" ? undefined : projectAddress(window.location.pathname)?.org} go={(path, search) => window.location.assign(search ? `${path}?${new URLSearchParams(search)}` : path)} />
            </div>
            <ThemeToggle size="icon-sm" />
            <Button variant="ghost" size="icon-sm" className="max-navigation:hidden" onClick={flip} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} title={`${collapsed ? "Expand" : "Collapse"} sidebar (${MOD}B)`} aria-keyshortcuts="Control+B Meta+B">
              <Icon name="panelLeft" size={16} />
            </Button>
          </div>
        </footer>
      </aside>
      <RailTip tip={tip} />
    </>
  );
}

// ── the frame stays; the pages come and go ────────────────────────────────────────────────────────────────────────
//
// The top bar, sidebar, terminal and guide are one <StudioFrame> mounted once. Each page renders <Layout>, which hands the frame
// its title, crumbs and sub-navigation and puts the page's content into the frame's content slot (a portal), so going from one
// page to the next swaps only the content; the frame is never torn down and rebuilt.

sectionsHost.enabled = true;

const frame = { props: { title: undefined, crumbs: [], subnav: undefined, full: false, flowPage: false }, slot: null, version: 0 };
const frameListeners = new Set();
const changed = () => { frame.version += 1; frameListeners.forEach((listener) => listener()); };

function useFrame() {
  const [, setVersion] = useState(0);
  useEffect(() => {
    const listener = () => setVersion(frame.version);
    frameListeners.add(listener);
    listener();
    return () => frameListeners.delete(listener);
  }, []);
  return frame;
}

/** What a page tells the frame, compared by value so a page re-rendering as someone types does not re-render the frame. */
function sameFrameProps(a, b) {
  if (a.title !== b.title || a.full !== b.full || a.flowPage !== b.flowPage) return false;
  try {
    return JSON.stringify(a.crumbs) === JSON.stringify(b.crumbs) && JSON.stringify(a.subnav) === JSON.stringify(b.subnav);
  } catch {
    return false;
  }
}

/** Render `children` into the frame's content slot. */
export function FrameSlot({ children }) {
  const { slot } = useFrame();
  return slot ? createPortal(children, slot) : null;
}

/** The page's own frame: what each Studio page wraps its content in. */
export default function Layout({ title, crumbs = [], children, full, subnav, flowPage = false }) {
  useLayoutEffect(() => {
    const next = { title, crumbs, subnav, full: Boolean(full), flowPage: Boolean(flowPage) };
    if (!sameFrameProps(frame.props, next)) {
      frame.props = next;
      changed();
    }
  });
  return <FrameSlot>{children}</FrameSlot>;
}

export function StudioFrame() {
  const { props: { title, crumbs, subnav, full, flowPage } } = useFrame();
  const { props, url, key: pageKey } = usePage();
  const moving = useMoving();
  const main = useRef(null);
  const setSlot = useCallback((element) => {
    if (element && frame.slot !== element) { frame.slot = element; changed(); }
  }, []);
  // A new page starts at the top.
  useEffect(() => { main.current?.scrollTo?.(0, 0); }, [pageKey]);
  const { runtime, envs, env, section, confined, studioProject } = props;
  const [navOpen, setNavOpen] = useState(false);
  const [sidebar, setSidebar] = useSidebarMode();
  const narrow = useNarrow();
  const sidebarBeforeFlow = useRef(sidebar);
  // Anything that asks for Pawa (a link, the old shortcut) opens its page.
  useEffect(() => {
    const open = () => { if (env) router.visit(envHref(env, "pawa")); };
    window.addEventListener("pawabase:builder", open);
    return () => window.removeEventListener("pawabase:builder", open);
  }, [env]);
  const navRef = useNavScroll(url);
  const trail = pageTrail(env, section, title, crumbs || []);
  useEffect(() => { setNavOpen(false); }, [url]);
  useEffect(() => {
    if (!navOpen) return;
    const dismiss = (event) => {
      if (event.key !== "Escape") return;
      setNavOpen(false);
      document.querySelector('[aria-label="Open navigation"]')?.focus();
    };
    window.addEventListener("keydown", dismiss);
    return () => window.removeEventListener("keydown", dismiss);
  }, [navOpen]);
  useEffect(() => {
    if (!flowPage) return undefined;
    sidebarBeforeFlow.current = sidebar;
    if (sidebar !== "collapsed") setSidebar("collapsed");
    return () => {
      if (sidebarBeforeFlow.current !== "collapsed") setSidebar(sidebarBeforeFlow.current);
    };
  // The editor owns this temporary navigation mode for its lifetime.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [flowPage]);
  useEffect(() => {
    const key = (event) => {
      if (!(event.metaKey || event.ctrlKey) || event.altKey || event.shiftKey || event.key.toLowerCase() !== "b" || narrow) return;
      const target = event.target;
      if (target instanceof HTMLElement && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName))) return;
      event.preventDefault();
      setSidebar(sidebar === "expanded" ? "collapsed" : "expanded");
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [sidebar, narrow]);
  const name = runtime?.name || "Pawabase";
  const envIndex = Math.max(0, (envs || []).findIndex((e) => e.name === env));
  const mode = narrow ? "expanded" : sidebar === "hover" ? "collapsed" : sidebar;
  return (
    <>
      <Head title={title} />
      <StudioMfaReminder />
      <div data-sidebar={mode} data-nav={navOpen ? "open" : undefined} className="animate-fade group/shell relative flex h-full w-full flex-col overflow-clip bg-canvas">
        <DotProgress active={moving} className="absolute inset-x-0 top-0 z-40" />
        <PageHeader env={env} envs={envs} section={section} trail={trail} confined={confined} onMenu={() => setNavOpen(true)} runtime={runtime} studioProject={studioProject} />
        <div className="flex min-h-0 min-w-0 flex-1">
        <div className="relative z-30 w-[272px] shrink-0 transition-[width] duration-200 ease-smooth navigation:group-data-[sidebar=collapsed]/shell:w-16 max-navigation:w-0">
          <Sidebar env={env} envs={envs} section={section} subnav={subnav} name={name} sidebar={mode} setSidebar={setSidebar} navRef={navRef} setNavOpen={setNavOpen} confined={confined}
            runtime={runtime} studioProject={studioProject} />
        </div>
        <SecondaryNav env={env} section={section} subnav={subnav} flowPage={flowPage} />
        <div className="flex min-h-0 min-w-0 flex-1 flex-col">
          <div className="flex min-h-0 flex-1">
            {navOpen && <div className="fixed inset-0 z-39 animate-fade bg-overlay" onClick={() => setNavOpen(false)} />}
            <div className="flex h-full min-w-0 flex-1 flex-col">
              <div className="relative flex min-h-0 flex-1 flex-col">
                <main ref={main} className={cn("main min-h-0 min-w-0 flex-1 bg-canvas", flowPage ? "overflow-hidden" : "overflow-auto")}>
                {/* The page column. Its regions sit inside the gutter (padding, so a region's own mx-auto still centres it), 16px apart,
                    fading up one after another; a piece marked data-bleed (the page head, a tab strip, a data grid) reaches out over the
                    gutter to the full width instead. Full-height work areas own their geometry. */}
                <div
                  ref={setSlot}
                  className={cn(
                    "content flex flex-col",
                    full || flowPage ? "full h-full min-h-0" : cn("min-h-full px-gutter pb-12 [&>*:not([data-bleed])]:mt-4 [&>[data-bleed]]:-mx-gutter", stagger),
                    flowPage && "flow-content w-full min-w-0 flex-1 overflow-hidden",
                  )}
                />
              </main>
              </div>
              <Console env={env} />
            </div>
          </div>
        </div>
        </div>
        <Tour env={env} section={section} />
      </div>
    </>
  );
}
