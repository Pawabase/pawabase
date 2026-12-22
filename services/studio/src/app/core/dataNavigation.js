// Data navigation contains destinations, never individual database tables.
export const DATA_PAGES = [["tables", "Tables", "resources"], ["database", "SQL editor", "database"], ["history", "Migrations", "clock"], ["schemas", "Schemas", "schemas"], ["topology", "Topology", "resources"]];
/** `flags` marks pages that need a look: `{ history: "warn" }` puts a dot beside Migrations. */
export function dataNavigation(env, active, flags = {}) {
  return { title: "Data", active: DATA_PAGES.some(([key]) => key === active) ? active : null, groups: [{ items: DATA_PAGES.map(([key, label, icon]) => ({ key, label, icon, href: `/${key}`, flag: flags[key] })) }] };
}
