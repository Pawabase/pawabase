import Layout, { envHref, useSection } from "@/app/shell/Layout";
import { PageHead, Segmented } from "@/shared/components/ui";
import { router } from "@/app/core/nav";
import { TRAFFIC_SECTIONS } from "@/app/core/sidebarSections";
import { windows } from "@/features/observability/windows";
import Locations from "@/features/observability/Locations";
import Bandwidth from "@/features/traffic/Bandwidth";
import Overview from "@/features/traffic/Overview";
import { inPlan, NotInPlan } from "@/app/core/plan";
import { useMinutes } from "@/features/traffic/useMinutes";

const ABOUT = {
  overview: "How many requests your API answers, and how fast.",
  bandwidth: "How much data your API sends and receives, and what uses the most.",
  locations: "Where in the world your requests come from.",
};

/** The numbers. What happened, one line at a time, is the Logs page: clicking something here opens it there. */
export default function Traffic({ env }) {
  const [section, setSection] = useSection(TRAFFIC_SECTIONS.map(([key]) => key), "overview");
  const [minutes, setMinutes] = useMinutes();
  const find = (q) => router.visit(`${envHref(env, "logs")}?q=${encodeURIComponent(q)}`);
  return (
    <Layout title="Traffic">
      <div className="mx-auto flex w-full max-w-[960px] min-w-0 flex-1 flex-col">
      <PageHead variant="plain" title="Traffic" description={ABOUT[section]} />
      <div className="flex shrink-0 items-end gap-6 border-b border-line">
      <div role="tablist" className="flex gap-6">
        {TRAFFIC_SECTIONS.map(([key, label]) => (
          <button key={key} type="button" role="tab" aria-selected={section === key} onClick={() => setSection(key)}
            className="-mb-px border-0 border-b-2 border-transparent bg-transparent px-0.5 pt-2 pb-3 text-ui font-medium text-muted hover:text-fg aria-selected:border-fg aria-selected:text-fg">{label}</button>
        ))}
      </div>
      <div className="mb-1.5 ml-auto"><Segmented options={windows()} value={minutes} onChange={setMinutes} /></div>
      </div>
      <div className="flex min-w-0 flex-col">
        {section === "overview" && <Overview env={env} minutes={minutes} />}
        {section === "bandwidth" && <Bandwidth env={env} minutes={minutes} onFind={find} />}
        {section === "locations" && !inPlan("audience") && <NotInPlan title="Locations" />}
        {section === "locations" && inPlan("audience") && <Locations env={env} minutes={minutes} onCountry={(code) => find(`country:${code}`)} />}
      </div>
      </div>
    </Layout>
  );
}
