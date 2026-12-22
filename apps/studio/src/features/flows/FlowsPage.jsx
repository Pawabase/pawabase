import { Link, router } from "@/app/core/nav";
import { useMemo, useState } from "react";
import Layout, { envHref, useSection } from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Badge, buttonClass, Card, EmptyState, Loading, PageHead, SectionTabs, Table } from "@/shared/components/ui";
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
  const [query, setQuery] = useState("");
  const [chosen, setChosen] = useState([]);
  const [history, setHistory] = useState(null);
  const all = flows.data?.data;
  const tags = useMemo(() => tagCounts(all), [all]);
  const shown = useMemo(() => filterFlows(all, query, chosen), [all, query, chosen]);
  const toggle = (tag) => setChosen((now) => (now.includes(tag) ? now.filter((t) => t !== tag) : [...now, tag]));
  const editor = (name) => envHref(env, "flows", name);
  return (
    <Layout title="Flows">
      <SectionTabs groups={[{ title: "Flows", items: FLOW_SECTIONS }]} value={view} onChange={setView} />
      <PageHead
        title={HEAD[view][0]}
        description={HEAD[view][1]}
        tab={FLOW_SECTIONS.find(([key]) => key === view)?.[1]}
        actions={view === "flows" ? <Link className={buttonClass("primary")} href={editor("new")}><Icon name="plus" />New flow</Link> : null}
      />
      {view === "runs" && <div className="pb-6"><FlowRuns env={env} /></div>}
      {view === "insights" && <div className="pb-6"><FlowInsights env={env} /></div>}
      {view === "flows" && <div>
      {all?.length > 0 && (
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <div className="relative flex max-w-80 flex-[1_1_240px] items-center [&>svg]:pointer-events-none [&>svg]:absolute [&>svg]:left-2.5 [&>svg]:text-faint [&_input]:pl-8">
            <Icon name="search" size={14} />
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search names, descriptions and tags" aria-label="Search flows" />
          </div>
          <TagFilter counts={tags} chosen={chosen} onToggle={toggle} onClear={() => setChosen([])} />
          {(query || chosen.length > 0) && <button type="button" className="cursor-pointer border-0 bg-transparent text-xs text-muted underline hover:text-fg" onClick={() => { setQuery(""); setChosen([]); }}>Clear</button>}
        </div>
      )}
      <Card flush title="Flows">
        <Loading state={flows} empty={<EmptyState art="flows" guide title="Build your first flow" action={<Link className={buttonClass("primary")} href={editor("new")}><Icon name="plus" />New flow</Link>}>Run steps when something happens: a record changes, an event fires, a schedule ticks or a request comes in.</EmptyState>}>
          {() => shown.length === 0 ? (
            <p className="m-0 px-4 py-6 text-ui text-muted">No flow matches{query ? ` “${query}”` : ""}{chosen.length ? ` with ${chosen.length === 1 ? "tag" : "tags"} ${chosen.join(", ")}` : ""}.</p>
          ) : (
            <Table
              rows={shown}
              onRowClick={(f) => router.visit(editor(f.name))}
              columns={[
                { label: "Name", render: (f) => <b>{f.name}</b> },
                { label: "Description", key: "description" },
                { label: "Tags", render: (f) => <div className="flex flex-wrap items-center gap-1">{(f.tags || []).slice(0, 2).map((t) => <Badge key={t}>{t}</Badge>)}{(f.tags || []).length > 2 && <span className="text-xs text-faint" title={f.tags.slice(2).join(", ")}>+{f.tags.length - 2}</span>}</div> },
                { label: "Triggers", render: (f) => <div className="min-w-0 flex-wrap flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">{triggers(f).map((t) => <Badge key={t} tone="blue">{t}</Badge>)}</div> },
                { label: "Blocks", render: (f) => f.definition?.nodes?.length ?? 0 },
                { label: "State", render: (f) => <Badge tone={f.enabled ? "green" : ""}>{f.enabled ? "enabled" : "disabled"}</Badge> },
                { label: "", render: (f) => (
                  <button type="button" className={buttonClass("ghost", "sm")} onClick={(e) => { e.stopPropagation(); setHistory(f.name); }} title="Every time this flow ran">
                    <Icon name="clock" size={14} />Runs
                  </button>
                ) },
              ]}
            />
          )}
        </Loading>
      </Card>
      </div>}
      {history && <FlowHistory env={env} name={history} onClose={() => setHistory(null)} />}
    </Layout>
  );
}

function triggers(flow) {
  return (flow.definition?.nodes || []).map((n) => n.data?.block).filter((b) => b?.startsWith("trigger.")).map((b) => b.slice(8));
}
