// A project can leave parts out (PAWABASE_OFF). Studio keeps showing where they are, and says in one place why they are not here.
import { usePage } from "@/app/core/nav";

// The pages that show nothing without a part, by the part.
const PAGES = {
  logs: ["logs", "traffic", "analytics", "observability", "alerts", "activity", "dashboards"],
  flowrun: ["flows", "routes", "events", "subscriptions", "schedules", "webhooks", "webhook-deliveries", "inbound-hooks", "inbound-calls", "jobs"],
  realtime: ["realtime"],
};
const PART_OF = Object.fromEntries(Object.entries(PAGES).flatMap(([part, pages]) => pages.map((page) => [page, part])));

const SAYS = {
  logs: "Logs, traffic and analytics",
  flowrun: "Flows, events, schedules and webhooks",
  realtime: "Realtime",
};

/** Why the page *section* has nothing to show when the parts in *off* are left out: ``{ title, why }``, or null when it works. */
export function pageGap(section, off) {
  const part = PART_OF[section];
  if (!part || !off?.includes(part)) return null;
  const one = part === "realtime";
  return { title: `${SAYS[part]} ${one ? "is" : "are"} turned off`, why: `This project was set up without ${one ? "it" : "them"}, to keep it small.` };
}

/** The parts this project leaves out, for a page. */
export const useOff = () => usePage().props.off;
