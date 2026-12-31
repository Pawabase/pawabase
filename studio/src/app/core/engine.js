// Which parts of Pawabase this project has. Any project can leave some out (PAWABASE_OFF). Studio keeps showing where those are, and says in one
// place why they are not here.
import { usePage } from "@/app/core/nav";
import { get } from "@/app/core/api";
import { readOnce } from "@/app/core/reads";

/** A project whose server does not say (an older one) has everything on. */
export const EVERYTHING = { engine: "postgres", off: [] };

/** What the session says about them; a server from before it did is asked. */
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
  realtime: ["realtime"],
  mail: ["mail"],
  functions: ["functions", "webhooks", "schedules", "events"],
};
const PART_OF = Object.fromEntries(Object.entries(PAGES).flatMap(([part, pages]) => pages.map((page) => [page, part])));

const SAYS = {
  logs: "Logs, traffic and analytics",
  realtime: "Realtime",
  mail: "Mail",
  functions: "Functions",
};

/** Why the page *section* has nothing to show in this project: ``{ title, why }``, or null when it works. */
export function pageGap(section, engine) {
  const part = PART_OF[section];
  if (!part || !engine) return null;
  const one = part === "realtime" || part === "mail" || part === "functions";
  if (engine.off?.includes(part)) return { title: `${SAYS[part]} ${one ? "is" : "are"} turned off`, why: `This project was set up without ${one ? "it" : "them"}, to keep it small.` };
  return null;
}

/** Whether this project has Functions or Mail. One without it does not show it anywhere: its link, search results, analytics and guide are left out. */
export const hasMail = (engine) => !engine?.off?.includes("mail");
export const hasFunctions = (engine) => !engine?.off?.includes("functions");
/** Whether *page* belongs in this project's links and search. */
export const hasPage = (page, engine) => !["mail", "functions"].includes(PART_OF[page]) || !engine?.off?.includes(PART_OF[page]);

/** The same, for a page. */
export const useEngine = () => usePage().props.engine || EVERYTHING;
