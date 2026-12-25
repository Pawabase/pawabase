import { Link, router } from "@/app/core/nav";
import { useMemo, useState } from "react";
import Layout, { envHref, useSection } from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Badge, buttonClass, EmptyState, PageHead, SectionTabs, Table } from "@/shared/components/ui";
import { envPath, useApi } from "@/app/core/api";
import { FLOW_SECTIONS } from "@/app/core/sidebarSections";
import { FlowRuns } from "@/features/observability/EventTools";
import { FlowInsights } from "@/features/observability/Health";
import TagFilter from "@/features/flows/TagFilter";
import { filterFlows, tagCounts } from "@/features/flows/lib/flowTags";
import FlowHistory from "@/features/flows/components/FlowHistory";

const HEAD = {
  flows: ["Flows", "Visual workflows built from blocks. Triggered by routes, events, schedules, webhooks, realtime messages or other flows."],
  runs: ["Flow runs", "Every time a flow ran: what started it, how long it took and whether it worked. Open one to see its steps."],
  insights: ["Flow insights", "How runs have been going: volume over time, each flow's success rate and speed, and recent failures."],
};

export default function Flows({ env }) {
  const base = envPath(env);
  const flows = useApi(`${base}/flows`);
  const [view, setView] = useSection(FLOW_SECTIONS.map(([key]) => key), "flows");
  const [chosen, setChosen] = useState([]);
  const [history, setHistory] = useState(null);
  const all = flows.data?.data;
  const tags = useMemo(() => tagCounts(all), [all]);
  const shown = useMemo(() => filterFlows(all, "", chosen), [all, chosen]);
  const toggle = (tag) => setChosen((now) => (now.includes(tag) ? now.filter((t) => t !== tag) : [...now, tag]));
  const editor = (name) => envHref(env, "flows", name);
  return (
    <Layout title="Flows">
      <SectionTabs groups={[{ title: "Flows", items: FLOW_SECTIONS }]} value={view} onChange={setView} onPage />
      <PageHead
        title={HEAD[view][0]}
        description={HEAD[view][1]}
        tab={FLOW_SECTIONS.find(([key]) => key === view)?.[1]}
        actions={view === "flows" ? <Link className={buttonClass("primary")} href={editor("new")}><Icon name="plus" />New flow</Link> : null}
      />
      {view === "runs" && <div className="pb-6"><FlowRuns env={env} /></div>}
      {view === "insights" && <div className="pb-6"><FlowInsights env={env} /></div>}
      {view === "flows" && (
            <Table
              framed
              state={flows}
              rows={shown}
              search="flows"
              text={(f) => [f.name, f.description, ...(f.tags || [])].filter(Boolean).join(" ")}
              filters={[
                { any: "Any trigger", of: triggers },
                { any: "Any state", of: (r) => (r.enabled ? "on" : "off"), options: [["on", "On"], ["off", "Off"]] },
              ]}
              tools={tags.length > 0 && <TagFilter counts={tags} chosen={chosen} onToggle={toggle} onClear={() => setChosen([])} />}
              empty={all?.length ? "No flows have these tags." : <EmptyState title="No flows yet" action={<Link className={buttonClass("secondary")} href={editor("new")}><Icon name="plus" />New flow</Link>}>Run steps when a record changes, an event fires, a schedule ticks or a request comes in.</EmptyState>}
              onRowClick={(f) => router.visit(editor(f.name))}
              columns={[
                { label: "Name", render: (f) => <b>{f.name}</b> },
                ...(all?.some((f) => f.description) ? [{ label: "Description", key: "description" }] : []),
                ...(tags.length ? [{ label: "Tags", render: (f) => <div className="flex flex-wrap items-center gap-1">{(f.tags || []).slice(0, 2).map((t) => <Badge key={t}>{t}</Badge>)}{(f.tags || []).length > 2 && <span className="text-xs text-faint" title={f.tags.slice(2).join(", ")}>+{f.tags.length - 2}</span>}</div> }] : []),
                { label: "Triggers", render: (f) => <div className="min-w-0 flex-wrap flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">{triggers(f).join(", ")}</div> },
                { label: "Blocks", render: (f) => f.definition?.nodes?.length ?? 0 },
                { label: "State", render: (f) => <span className={f.enabled ? "" : "text-faint"}>{f.enabled ? "On" : "Off"}</span> },
                { label: "", render: (f) => (
                  <button type="button" className={buttonClass("ghost", "sm")} onClick={(e) => { e.stopPropagation(); setHistory(f.name); }} title="Every time this flow ran">
                    <Icon name="clock" size={14} />Runs
                  </button>
                ) },
              ]}
            />
      )}
      {history && <FlowHistory env={env} name={history} onClose={() => setHistory(null)} />}
    </Layout>
  );
}

function triggers(flow) {
  return (flow.definition?.nodes || []).map((n) => n.data?.block).filter((b) => b?.startsWith("trigger.")).map((b) => b.slice(8));
}
