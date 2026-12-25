import { useEffect, useLayoutEffect, useState } from "react";
import { cn } from "@/shared/ui/cn";
import { Ink, useInk } from "@/shared/ui/motion";
import { Icon } from "@/shared/components/icons";

// A tab: its icon and name; the chosen one sits in a small box with a fine border, which slides from tab to tab.
const tabItem = cn(
  "group/tab relative z-[1] inline-flex h-10 shrink-0 items-center gap-2 whitespace-nowrap rounded-none border-0 bg-transparent px-3 text-ui font-medium-plus text-muted transition-colors duration-150",
  "hover:text-fg aria-selected:text-fg",
  "[&_svg]:size-[16px] [&_svg]:shrink-0 [&_svg]:text-faint [&_svg]:transition-colors hover:[&_svg]:text-muted aria-selected:[&_svg]:text-fg",
  // no box around a tab: the chosen one is marked by an underline on the strip's bottom edge. Before the sliding line is measured
  // (and where JavaScript has not run), the chosen tab draws that line itself.
  "aria-selected:shadow-[inset_0_-2px_var(--color-fg)] group-data-[ink=on]/ink:aria-selected:shadow-none",
);

const tabInk = "bottom-0 h-[2px] rounded-none border-0 bg-fg shadow-none";

/** A tab's face: its icon (when it has one), its name, its count. */
function TabFace({ tab }) {
  return <>{tab.icon && <Icon name={tab.icon} size={17} />}{tab.label}{tab.count != null && <Count>{tab.count}</Count>}</>;
}

/** A count next to a tab's label. */
function Count({ children }) {
  return <span className="ml-0.5 rounded-full bg-sunken px-1.5 text-2xs font-semibold text-faint">{children}</span>;
}

/**
 * Text tabs on a hairline; one orange underline slides to the chosen tab. `tabs`: [{ value, label, count? }].
 * Use PageTabs for the strip under a page head (full width, with actions on the right).
 */
export function Tabs({ tabs, value, onChange, className }) {
  const ink = useInk(value);
  return (
    <div ref={ink} role="tablist" className={cn("group/ink relative flex shrink-0 items-stretch gap-1 overflow-x-auto border-b border-line scrollbar-none", className)}>
      {tabs.map((t) => (
        <button key={t.value} type="button" role="tab" aria-selected={value === t.value} className={tabItem} onClick={() => onChange(t.value)}>
          <TabFace tab={t} />
        </button>
      ))}
      <Ink className={tabInk} />
    </div>
  );
}

/**
 * The tab strip a multi-section page uses instead of a sidebar list. `groups` is
 * `[{ title, items: [[key, label], …] }]`. One group is a single row; several groups
 * add a row of group names, then the pages in the chosen group.
 */
/**
 * Where a page's sections go. Studio's frame turns this on and shows them as a second sidebar beside the main one; anywhere
 * else (the dashboard) they stay a strip of tabs on the page.
 */
export const sectionsHost = { enabled: false, current: null, key: "", listeners: new Set() };
function publish(next) {
  const key = next ? JSON.stringify([next.groups, next.value]) : "";
  if (key === sectionsHost.key) { if (next) sectionsHost.current = next; return; }
  sectionsHost.key = key;
  sectionsHost.current = next;
  sectionsHost.listeners.forEach((listen) => listen());
}

/** The sections a page has published, redrawing when they change. */
export function useSections() {
  const [, redraw] = useState(0);
  useEffect(() => {
    const listen = () => redraw((n) => n + 1);
    sectionsHost.listeners.add(listen);
    return () => sectionsHost.listeners.delete(listen);
  }, []);
  return sectionsHost.current;
}

const NARROW = "(max-width: 980px)";
function useNarrowScreen() {
  const [narrow, setNarrow] = useState(() => typeof window !== "undefined" && window.matchMedia(NARROW).matches);
  useEffect(() => {
    const media = window.matchMedia(NARROW);
    const change = () => setNarrow(media.matches);
    media.addEventListener("change", change);
    return () => media.removeEventListener("change", change);
  }, []);
  return narrow;
}

/** `onPage` keeps the strip on the page inside Studio too: for a page whose second sidebar lists other pages (Flowrun's). */
export function SectionTabs({ groups, value, onChange, onPage = false }) {
  const list = (groups || []).filter((group) => group.items?.length);
  const current = list.find((group) => group.items.some(([key]) => key === value)) || list[0];
  const narrow = useNarrowScreen();
  const beside = sectionsHost.enabled && !narrow && !onPage;
  useLayoutEffect(() => {
    if (!beside) return undefined;
    publish({ groups: list, value, onChange });
    return undefined;
  });
  useLayoutEffect(() => (beside ? () => publish(null) : undefined), [beside]);
  if (!current || beside) return null;
  return (
    <>
      {list.length > 1 && (
        <PageTabs
          tabs={list.map((group) => ({ value: group.title, label: group.title }))}
          value={current.title}
          onChange={(title) => {
            const next = list.find((group) => group.title === title);
            if (next && !next.items.some(([key]) => key === value)) onChange(next.items[0][0]);
          }}
        />
      )}
      {current.items.length > 1 && (
        <PageTabs
          tabs={current.items.map(([key, label, icon]) => ({ value: key, label, icon }))}
          value={value}
          onChange={onChange}
        />
      )}
    </>
  );
}

// `panel` lines the tabs up with the big panel's centred content column (overlays.jsx `panelColumn`).
const INSETS = { gutter: "px-gutter", sheet: "px-5", panel: "px-[max(24px,calc((100%_-_1180px)/2_+_24px))]", form: "px-[max(24px,calc((100%_-_720px)/2))]", none: "" };

/** The tab strip of a page or a sheet: full width on a hairline, the tabs inset to line up with the content, actions on the right. */
export function PageTabs({ tabs, value, onChange, actions, inset = "gutter", rule = true, className }) {
  const ink = useInk(value);
  return (
    <div data-bleed="" className={cn("flex shrink-0 animate-fade items-end gap-3", rule && "border-b border-line", INSETS[inset], className)}>
      <div ref={ink} role="tablist" className="group/ink relative -ml-3 flex min-w-0 flex-1 gap-1 overflow-x-auto scrollbar-none">
        {tabs.map((t) => (
          <button key={t.value} type="button" role="tab" aria-selected={value === t.value} className={tabItem} onClick={() => onChange(t.value)}>
            <TabFace tab={t} />
          </button>
        ))}
        <Ink className={tabInk} />
      </div>
      {actions && <div className="flex gap-2 self-center">{actions}</div>}
    </div>
  );
}

const sideItem = cn(
  "relative z-10 flex min-h-8 w-full items-center gap-2 rounded-control border-0 bg-transparent px-2.5 py-1.5 text-left text-body font-medium text-muted transition-colors duration-150",
  "hover:bg-hover hover:text-fg aria-[current=page]:font-semibold aria-[current=page]:text-fg aria-[current=page]:bg-press group-data-[ink=on]/ink:aria-[current=page]:bg-transparent",
  "[&_svg]:size-4 [&_svg]:shrink-0",
);

/** A vertical menu of sections; the highlight slides to the chosen one. `items`: [{ value, label, sub? }]. */
export function SideMenu({ items, value, onChange, className, label = "Sections" }) {
  const ink = useInk(value);
  return (
    <nav ref={ink} className={cn("group/ink relative flex flex-col gap-0.5", className)} aria-label={label}>
      {items.map((t) => (
        <button key={t.value} type="button" className={sideItem} aria-current={value === t.value ? "page" : undefined} onClick={() => onChange(t.value)}>
          <span className="grid min-w-0 flex-1 gap-px">
            <span className="truncate">{t.label}</span>
            {t.sub && <small className="truncate text-caption font-book text-faint">{t.sub}</small>}
          </span>
        </button>
      ))}
      <Ink vertical className="z-0 rounded-control bg-press" />
    </nav>
  );
}

/** The classes a link in a side menu wears (the dashboard's settings menu uses router links). */
export const sideMenuItemClass = sideItem;
export const tabItemClass = tabItem;
export const tabInkClass = tabInk;
