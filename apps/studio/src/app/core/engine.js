// What this project's database can do. A project on SQLite has no Postgres, and any project can leave parts out (PAWABASE_OFF). Studio keeps
// showing where those features are, and says in one place why they are not here.
import { usePage } from "@/app/core/nav";
import { get } from "@/app/core/api";
import { readOnce } from "@/app/core/reads";

/** A project whose server does not say (an older one) is on Postgres with everything on. */
export const EVERYTHING = { engine: "postgres", needs_postgres: [], off: [] };

/** What the session says about the database; a server from before it did is asked. */
export async function engineOf(session) {
  if (session?.engine) return { ...EVERYTHING, ...session.engine };
  try {
    return { ...EVERYTHING, ...(await readOnce("engine", () => get("/database/engine"), { keep: 5 * 60_000 })) };
  } catch {
    return EVERYTHING;
  }
}

// The pages that show nothing without a part, by the part.
const PAGES = {
  logs: ["logs", "traffic", "analytics", "observability", "alerts", "activity", "dashboards"],
  flowrun: ["flows", "routes", "events", "subscriptions", "schedules", "webhooks", "webhook-deliveries", "inbound-hooks", "inbound-calls", "jobs"],
  realtime: ["realtime"],
  mail: ["mail"],
  functions: ["functions"],
};
const PART_OF = Object.fromEntries(Object.entries(PAGES).flatMap(([part, pages]) => pages.map((page) => [page, part])));

const SAYS = {
  logs: "Logs, traffic and analytics",
  flowrun: "Flows, events, schedules and webhooks",
  realtime: "Realtime",
  mail: "Mail",
  functions: "Functions",
};

/** Whether *feature* needs a database this project does not have. */
export const needsPostgres = (feature, engine) => Boolean(engine?.needs_postgres?.includes(feature));

/** Why the page *section* has nothing to show in this project: ``{ title, why }``, or null when it works. */
export function pageGap(section, engine) {
  const part = PART_OF[section];
  if (!part || !engine) return null;
  const one = part === "realtime" || part === "mail" || part === "functions";
  if (engine.off?.includes(part)) return { title: `${SAYS[part]} ${one ? "is" : "are"} turned off`, why: `This project was set up without ${one ? "it" : "them"}, to keep it small.` };
  return null;
}

/** The same for a section inside a page that only a Postgres project has. */
export const sectionGap = (feature, title, engine) => (needsPostgres(feature, engine) ? { title, why: "This project runs on SQLite, so there is nothing to show here." } : null);

/** Whether this project has Flowrun, Functions or Mail. One without it does not show it anywhere: its link, search results, analytics and guide are left out. */
export const hasFlowrun = (engine) => !engine?.off?.includes("flowrun");
export const hasMail = (engine) => !engine?.off?.includes("mail");
/** Whether *page* belongs in this project's links and search. */
export const hasPage = (page, engine) => page === "flowrun" ? hasFlowrun(engine) : !["flowrun", "mail", "functions"].includes(PART_OF[page]) || !engine?.off?.includes(PART_OF[page]);

/** This project's engine, for a page. */
export const useEngine = () => usePage().props.engine || EVERYTHING;
