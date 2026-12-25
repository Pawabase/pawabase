// Flowrun is the part of a project that runs things on its own. It is one sidebar link; everything it does is in the second sidebar.

/** Its pages, in groups: ``[page, name, icon, section?]``. A page listed twice is told apart by its ``?section=``. */
export const FLOWRUN_GROUPS = [
  { items: [["flows", "Flows", "flows"], ["schedules", "Schedules", "schedules"], ["subscriptions", "Events", "subscriptions"], ["routes", "Routes", "routes"]] },
  { title: "Webhooks", items: [["webhooks", "Endpoints", "webhooks"], ["webhook-deliveries", "Deliveries", "layers"], ["inbound-hooks", "Inbound hooks", "inbound-hooks"], ["inbound-calls", "Received", "audit"], ["webhook-deliveries", "Insights", "usage", "insights"]] },
];

const ITEMS = FLOWRUN_GROUPS.flatMap((group) => group.items);

/** Every page that is Flowrun's, by its route name. ``events`` is the old address of the event log. */
export const FLOWRUN_SECTIONS = new Set([...ITEMS.map(([page]) => page), "events"]);

/** What a page is called in the breadcrumb and in search: "Endpoints" alone does not say whose. */
export const FLOWRUN_PAGES = [
  ["flows", "Flows"], ["schedules", "Schedules"], ["subscriptions", "Events"], ["routes", "Routes"],
  ["webhooks", "Webhooks"], ["webhook-deliveries", "Webhook deliveries"], ["inbound-hooks", "Inbound hooks"], ["inbound-calls", "Received calls"],
];

/** Whether *item* is the one open: its page, and its ``?section=`` when it names one. */
export function flowrunItemOpen([page, , , part], section, search = "") {
  if (page !== (section === "events" ? "subscriptions" : section)) return false;
  const named = new URLSearchParams(search).get("section");
  const parts = ITEMS.filter(([other, , , of]) => other === page && of).map(([, , , of]) => of);
  return part ? named === part : !parts.includes(named);
}
