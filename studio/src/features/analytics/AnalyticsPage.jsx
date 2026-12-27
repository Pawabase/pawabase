import { useState } from "react";
import Layout, { envHref, useSection } from "@/app/shell/Layout";
import { EmptyState, PageHead, Segmented } from "@/shared/components/ui";
import { hasFunctions, hasMail, sectionGap, useEngine } from "@/app/core/engine";
import { router } from "@/app/core/nav";
import { windows } from "@/features/observability/windows";
import { inPlan, NotInPlan } from "@/app/core/plan";
import Boards, { useReports } from "@/features/analytics/Boards";
import NewDashboard from "@/features/analytics/NewDashboard";
import Audience from "@/features/analytics/Audience";
import Database from "@/features/analytics/Database";
import Endpoints from "@/features/analytics/Endpoints";
import Errors from "@/features/analytics/Errors";
import Live from "@/features/analytics/Live";
import Reliability from "@/features/analytics/Reliability";
import Unusual from "@/features/analytics/Unusual";
import Network from "@/features/analytics/Network";
import Overview from "@/features/analytics/Overview";
import Service from "@/features/analytics/Service";
import { PARTS } from "@/features/analytics/shared";
import Mail from "@/features/analytics/services/Mail";
import { Stack } from "@/features/analytics/Pane";
import Engine from "@/features/analytics/Engine";

/** The services with a page. Mail's is its own, and Control has none: it is what Studio talks to. */
const SERVICES = PARTS.filter(([key]) => !["control", "mail"].includes(key));
const ENGINES = [["postgres", "Postgres"], ["pgbouncer", "PgBouncer"]];
import { useMinutes } from "@/features/traffic/useMinutes";

/** The parts a plan can leave out, by the section that shows them. */
const PART = { audience: "audience", network: "network", queries: "queries", unusual: "unusual" };

const GENERAL = [["overview", "Overview"]];
const TRAFFIC = [["endpoints", "Routes"], ["audience", "Audience"], ["live", "Live"]];
const HEALTH = [["reliability", "Reliability"], ["errors", "Errors"], ["unusual", "Unusual"]];
const RESOURCES = [["queries", "Query performance"], ["network", "Network"]];
const ALL = [...GENERAL, ...TRAFFIC, ...HEALTH, ...RESOURCES];
const ABOUT = {
  "svc:tablo": "Which tables are read and written, and what makes them slow.",
  "svc:idhub": "Who gets in, who does not and why.",
  "svc:storage_api": "What fills your space, and what goes in and out.",
  "svc:realtime": "Who is connected, and whether messages arrive.",
  "svc:functions": "Whether your functions answer, how fast, and what running them takes.",
  mail: "Whether mail gets there, what sends it, and why some of it does not arrive.",
  overview: "How the project is running: traffic, the database, what the services cost and how each one is doing.",
  endpoints: "Every route ranked by requests, time spent, speed and failures. Pick one to see it over time.",
  audience: "Who is using the project: where from, with what client, under which key.",
  live: "Requests as they arrive.",
  reliability: "Availability against a target, the error budget left, response times and the kinds of answers.",
  errors: "Failures grouped by what went wrong.",
  unusual: "What Pawabase noticed on its own.",
  queries: "The database statements that take longest.",
  network: "Data coming in and going out, and what uses the most.",
};

/** Everything measured about the running project: a board for the whole thing, one for each service, and reports of your own. */
export default function Analytics({ env }) {
  const reports = useReports(env);
  const project = useEngine();
  const functions = hasFunctions(project), mail = hasMail(project);
  const keys = [...ALL.map(([k]) => k), ...SERVICES.map(([k]) => `svc:${k}`), ...(mail ? ["mail"] : []), ...ENGINES.map(([k]) => `eng:${k}`), ...reports.reports.map((r) => `report:${r.id}`)];
  const [section, setSection] = useSection((value) => keys.includes(value) || value.startsWith("report:"), "overview");
  const [minutes, setMinutes] = useMinutes();
  const [creating, setCreating] = useState(false);
  const find = (q) => router.visit(`${envHref(env, "logs")}?q=${encodeURIComponent(q)}`);
  const part = SERVICES.find(([k]) => section === `svc:${k}`);
  const engine = ENGINES.find(([k]) => section === `eng:${k}`);
  const gap = sectionGap("engine_metrics", engine?.[0] === "postgres" ? "These figures come from Postgres" : `${engine?.[1]} needs Postgres`, project);
  const report = reports.reports.find((r) => section === `report:${r.id}`);
  const missing = !inPlan(PART[section] || (engine && "engines") || (report && "dashboards") || "");
  const title = section === "mail" ? "Mail" : part ? part[1] : engine ? engine[1] : report ? report.name : ALL.find(([k]) => k === section)?.[1];
  const ICONS = { overview: "overview", endpoints: "routes", audience: "globe", live: "pulse", reliability: "policies", errors: "bell", unusual: "sparkle", queries: "database", network: "usage", "svc:tablo": "tables", "svc:idhub": "users", "svc:storage_api": "layers", "svc:realtime": "realtime", "svc:functions": "functions", mail: "mail", "eng:postgres": "database", "eng:pgbouncer": "layers" };
  const item = ([key, label]) => ({ key, label, icon: ICONS[key] || "dashboards" });
  const subnav = {
    title: "Analytics", rail: true, active: section,
    onSelect: (key) => (key === "report:new" ? setCreating(true) : setSection(key)),
    groups: [
      { items: GENERAL.map(item) },
      { title: "Traffic", items: TRAFFIC.map(item) },
      { title: "Health", items: HEALTH.map(item) },
      { title: "Resources", items: RESOURCES.map(item) },
      { title: "Services", items: [...SERVICES.filter(([k]) => k !== "functions" || functions).map(([k, l]) => item([`svc:${k}`, l])), ...(mail ? [item(["mail", "Mail"])] : []), ...ENGINES.map(([k, l]) => item([`eng:${k}`, l]))] },
      inPlan("dashboards") && { title: "Dashboards", items: [...reports.reports.map((r) => item([`report:${r.id}`, r.name])), { key: "report:new", label: "New dashboard", icon: "plus" }] },
    ].filter(Boolean),
  };
  return (
    <Layout title="Analytics" subnav={subnav}>
      <div className="mx-auto flex w-full max-w-[1040px] min-w-0 flex-1 flex-col">
        <PageHead variant="plain" title={title || "Analytics"} description={ABOUT[section] || (engine ? (engine[0] === "postgres" ? "The database engine: connections, transactions, memory use and size." : "The connection pooler between the services and the database: throughput and how long clients wait.") : "Your own dashboard: add panes and choose what each one shows.")} />
        <div className="flex shrink-0 items-center justify-between gap-3 pb-3">
          <select aria-label="Section" value={section} onChange={(e) => subnav.onSelect(e.target.value)} className="h-control rounded-control border border-line bg-surface px-2 text-ui navigation:hidden">{subnav.groups.flatMap((g) => g.items).map((i) => <option key={i.key} value={i.key}>{i.label}</option>)}</select>
          {!["live", "errors", "unusual"].includes(section) && !missing && !(engine && gap) && <span className="ml-auto"><Segmented options={windows()} value={minutes} onChange={setMinutes} /></span>}
        </div>
        <div className="flex min-w-0 flex-col">
          {section === "overview" && <Overview env={env} minutes={minutes} go={setSection} />}
          {section === "endpoints" && <Endpoints env={env} minutes={minutes} onFind={find} />}
          {missing && <NotInPlan title={title} />}
          {section === "audience" && !missing && <Audience env={env} minutes={minutes} onFind={find} />}
          {section === "live" && <Live env={env} onFind={find} />}
          {section === "reliability" && <Reliability env={env} minutes={minutes} />}
          {section === "errors" && <Errors env={env} onFind={find} />}
          {section === "unusual" && !missing && <Unusual env={env} />}
          {section === "queries" && !missing && <Database env={env} minutes={minutes} onFind={find} />}
          {section === "network" && !missing && <Network env={env} minutes={minutes} onFind={find} />}
          {engine && !missing && gap && <EmptyState title={gap.title}>{gap.why}</EmptyState>}
          {engine && !missing && !gap && <Engine key={engine[0]} env={env} minutes={minutes} source={engine[0]} onFind={find} />}
          {section === "mail" && <Stack className="pt-2"><Mail env={env} minutes={minutes} /></Stack>}
          {part && <Service key={part[0]} env={env} minutes={minutes} part={part} onFind={find} />}
          {report && !missing && <Boards key={report.id} env={env} minutes={minutes} report={report} update={reports.update} remove={(id) => { reports.remove(id); setSection("overview"); }} />}
        </div>
      </div>
      {creating && <NewDashboard count={reports.reports.length} onClose={() => setCreating(false)} onCreate={(name, panes) => { setCreating(false); setSection(`report:${reports.add(name, panes)}`); }} />}
    </Layout>
  );
}
