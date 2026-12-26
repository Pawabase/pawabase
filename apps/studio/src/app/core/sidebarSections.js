// The sections of the pages that have several, in one place. The page draws them as tabs.
// The sidebar keeps a single link for each of these pages. Like Data's, these are destinations, never individual records.

/** Mail's sections: ``[key, label, icon]``. */
export const MAIL_SECTIONS = [["overview", "Overview", "pulse"], ["templates", "Templates", "mail-templates"], ["activity", "Sent mail", "mail"], ["delivery", "Setup", "settings"]];

/**
 * What used to sit under Activity and now lives with its own feature: the old section → ``[page, section]``. Activity keeps only
 * what spans the whole app; old links and the findings on its overview are sent on with this.
 */
export const MOVED_FROM_ACTIVITY = { events: ["subscriptions", ""], "event-log": ["subscriptions", ""], "event-map": ["subscriptions", "map"], flows: ["flows", "insights"], webhooks: ["webhook-deliveries", "insights"], mail: ["mail", "overview"], realtime: ["realtime", "overview"], audit: ["audit", ""], bandwidth: ["traffic", "bandwidth"], locations: ["traffic", "locations"], requests: ["logs", ""], routes: ["logs", ""], errors: ["logs", ""], issues: ["logs", ""], logs: ["logs", ""] };

/** Where a section that left Activity is now, as a Studio address built by *path*. */
export function movedAddress(key, path) {
  const [page, section] = MOVED_FROM_ACTIVITY[key] || [];
  return page ? `${path(page)}${section ? `?section=${section}` : ""}` : null;
}

/** The Events page's views: what was emitted, who listens, and how events connect to what they start. */
export const EVENT_SECTIONS = [["events", "Event log", "events"], ["subscriptions", "Subscriptions", "subscriptions"], ["map", "Event map", "gitBranch"], ["insights", "Insights", "usage"]];

/** Flows' views: the flows, their runs, and how the runs have been going. */
export const FLOW_SECTIONS = [["flows", "Flows", "flows"], ["runs", "Runs", "events"], ["insights", "Insights", "usage"]];

/** Traffic's views: the numbers. What happened, one line at a time, is the Logs page. */
export const TRAFFIC_SECTIONS = [["overview", "Overview", "overview"], ["bandwidth", "Bandwidth", "usage"], ["locations", "Locations", "globe"]];

/** Functions' views. The address names them in ``?view=``. */
export const FUNCTION_SECTIONS = [["schedules", "Schedules", "schedules"], ["events", "Events", "events"], ["webhooks", "Webhooks", "webhooks"], ["values", "Values", "keys"]];

/** Analytics' views: how the running project is doing, service by service. */
export const ANALYTICS_SECTIONS = [["overview", "Overview", "overview"], ["queries", "Query performance", "database"], ["network", "Network", "usage"], ["svc:tablo", "Data API", "tables"], ["svc:idhub", "Sign-in", "users"], ["svc:storage_api", "Storage", "layers"], ["svc:realtime", "Realtime", "layers"], ["svc:flowrun", "FLOWRUN", "bolt"], ["mail", "Mail", "mail"]];

/** Settings' sections. */
/** The published API reference's settings (Develop → API docs). */
/** The published docs' settings: the API reference's Publish panel (an old /api-docs?section= address still opens it there). */
export const API_DOCS_SECTIONS = [["general", "Publishing", "book"], ["content", "Content", "layers"], ["access", "Access", "keys"], ["assistant", "AI assistant", "sparkle"]];

export const SETTINGS_SECTIONS = [["project", "Project", "org"], ["compute", "Compute", "database"], ["usage", "Usage and limits", "layers"], ["ai", "AI builder", "sparkle"], ["updates", "Updates", "refresh"], ["access", "API access", "keys"], ["keys", "API keys", "keys"]];

/** Realtime's views. They are tabs on its own page (a workbench that fills the screen), so the sidebar does not repeat them. */
export const REALTIME_SECTIONS = [["playground", "Workbench", "terminal"], ["overview", "Overview", "overview"], ["channels", "Channels", "layers"], ["connections", "Connections", "users"], ["subscriptions", "Subscriptions", "subscriptions"], ["protocols", "Protocols", "link"], ["settings", "Settings", "settings"]];

/**
 * Every section that lives inside a page, for ⌘K: ``[page, key, label, icon, where]``. The sidebar keeps one row per page, so this
 * is how a deep section (Multi-factor, SQL editor, Audit log) is found by name. *where* is the page's name, shown beside the result.
 */
export function sectionDestinations({ authGroups = [], authPages = [], dataPages = [], flowrunPages = [] } = {}) {
  const of = (page, where, list) => list.map(([key, label, icon]) => [page, key, label, icon, where]);
  return [
    ...authGroups.flatMap((group) => of("users", "Users & sign-in", group.items)),
    ...authPages.map((item) => [item.page, null, item.label, "users", "Users & sign-in"]),
    ...dataPages.map(([key, label, icon]) => [key, null, label, icon, "Database"]),
    ...flowrunPages.map(([key, label]) => [key, null, label, key, "FLOWRUN"]),
    ...of("functions", "Functions", FUNCTION_SECTIONS),
    ...of("traffic", "Traffic", TRAFFIC_SECTIONS),
    ...of("analytics", "Analytics", ANALYTICS_SECTIONS),
    ...of("mail", "Mail", MAIL_SECTIONS),
    ...of("flows", "Flows", FLOW_SECTIONS),
    ...of("subscriptions", "Events", EVENT_SECTIONS),
    ...of("settings", "Settings", SETTINGS_SECTIONS),
    ...of("api-docs", "API reference · Publish", API_DOCS_SECTIONS),
  ];
}

/** The address of a section from ``sectionDestinations``: Activity names it after ``#``, the rest in ``?section=``. */
export function sectionAddress(page, key, path) {
  if (!key) return path(page);
  const spec = PAGES[page];
  if (page === "functions") return `${path(page)}?view=${key}`;
  if (page === "users") return `${path(page)}?section=${encodeURIComponent(key)}`;
  if (!spec || key === spec.first) return path(page);
  return spec.hash ? `${path(page)}#${key}` : `${path(page)}?section=${encodeURIComponent(key)}`;
}

// page → its sections, the one opened when none is named, and how the address names one (``?section=`` or ``#``)
const PAGES = {
  mail: { title: "Mail", sections: MAIL_SECTIONS, first: "overview" },
  traffic: { title: "Traffic", sections: TRAFFIC_SECTIONS, first: "overview" },
  analytics: { title: "Analytics", sections: ANALYTICS_SECTIONS, first: "overview" },
  flows: { title: "Flows", sections: FLOW_SECTIONS, first: "flows" },
  subscriptions: { title: "Events", sections: EVENT_SECTIONS, first: "events" },
  settings: { title: "Settings", sections: SETTINGS_SECTIONS, first: "project" },
  "api-docs": { title: "API docs", sections: API_DOCS_SECTIONS, first: "general" },
};

/** The section the address names for *page* (``?section=`` or ``#``), or the page's first. */
export function currentSection(page, location = typeof window === "undefined" ? null : window.location) {
  const spec = PAGES[page];
  if (!spec) return null;
  let named = null;
  try { named = spec.hash ? location.hash.replace("#", "") : new URLSearchParams(location.search).get("section"); } catch { /* no address */ }
  return spec.sections.some(([key]) => key === named) ? named : spec.first;
}

/**
 * What the sidebar lists under a page: ``{ title, active, groups: [{ items: [{ key, label, icon, href }] }] }``, or null for a page
 * with a single view. *path* builds a Studio address (``envHref``); *active* is the section shown now, when this page is open.
 */
export function sidebarSections(page, path, active = null) {
  const spec = PAGES[page];
  if (!spec) return null;
  const href = (key) => (key === spec.first ? path(page) : spec.hash ? `${path(page)}#${key}` : `${path(page)}?section=${encodeURIComponent(key)}`);
  return { title: spec.title, active, groups: [{ items: spec.sections.map(([key, label, icon]) => ({ key, label, icon, href: href(key) })) }] };
}
