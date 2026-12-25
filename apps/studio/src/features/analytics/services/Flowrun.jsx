import Chart from "@/shared/components/Chart";
import { Button, Loading, Table } from "@/shared/components/ui";
import { envHref } from "@/app/shell/Layout";
import { router } from "@/app/core/nav";
import { useApi } from "@/app/core/api";
import { Pane } from "@/features/analytics/Pane";
import { ago, ms, number, nw, percent, ShareBar } from "@/features/analytics/shared";
import { Fact, Hero, moved, Ranked, Scatter, Split } from "@/features/analytics/services/visuals";

const RUNS = [{ key: "succeeded", label: "Finished", color: "var(--color-brand)", type: "bar" }, { key: "failed", label: "Failed", color: "var(--color-danger)", type: "bar" }];
const EVENTS = [{ key: "events", label: "Events", color: "var(--color-brand)", type: "area" }];
const CALLS = [{ key: "delivered", label: "Delivered", color: "var(--color-brand)", type: "bar" }, { key: "pending", label: "Waiting", color: "var(--color-warn)", type: "bar" }, { key: "failed", label: "Failed", color: "var(--color-danger)", type: "bar" }];
const BY = { http: "A request", event: "An event", schedule: "A schedule", manual: "A test", webhook: "A webhook", flow: "Another flow", job: "A background job" };

/** FLOWRUN: what ran by itself, which flows take the time, what set them off and what went wrong. */
export default function Flowrun({ env, minutes }) {
  const found = useApi("/flow-insights", { params: { minutes }, interval: 15000 });
  const go = (page) => router.visit(`${envHref(env, page.split("?")[0])}${page.includes("?") ? `?${page.split("?")[1]}` : ""}`);
  return (
    <Loading state={found}>
      {(d) => {
        const { runs, events, webhooks } = d, step = d.step_seconds;
        const list = runs.by_flow.map((f) => ({ ...f, spent: f.runs * (f.avg_ms || 0) }));
        const spent = list.reduce((n, f) => n + f.spent, 0) || 1;
        return (
          <>
            <Hero title="Runs" legend={RUNS} facts={<>
              <Fact label="Runs" count={runs.total} delta={moved(runs.total, runs.previous.runs)} worse="down" />
              <Fact label="Finished" value={runs.total ? percent((runs.total - runs.failed) / runs.total) : "–"} note={runs.failed ? `${number(runs.failed)} failed` : undefined} />
              <Fact label="Events received" count={events.total} />
            </>}>
              <Chart data={runs.series} series={RUNS} stepSeconds={step} height={208} empty="Nothing ran in this period." />
            </Hero>
            <Pane className="md:col-span-4" title="Busy and slow" description="Each circle is a flow. The larger it is, the more time it took in all." bodyClass="pb-9">
              {list.length ? <Scatter items={[...list].sort((a, b) => b.spent - a.spent).map((f) => ({ key: f.flow, n: f.runs, ms: f.avg_ms || 0, bad: f.failed / f.runs > 0.02 }))} onPick={() => go("flows?section=runs")} /> : <p className="m-0 py-20 text-center text-ui text-muted">No flow ran in this period.</p>}
            </Pane>
            <Pane className="md:col-span-2" title="Events that came in">
              <Ranked empty="No events in this period." items={events.top.slice(0, 7).map((e) => ({ key: e.name, label: e.name, mono: true, value: e.count }))} />
            </Pane>
            {runs.total > 0 && <Pane className="md:col-span-6" title="What starts them">
              <Split items={runs.by_trigger.map((t) => ({ key: t.name, label: BY[t.name] || t.name, value: t.runs, note: t.failed ? `${number(t.failed)} failed` : undefined }))} />
            </Pane>}
            <Pane className="md:col-span-6" title="Flows" flush>
              <Table rows={list.map((f) => ({ ...f, id: f.flow }))} search="flows" text={(f) => f.flow} empty="No flow ran in this period." onRowClick={() => go("flows?section=runs")}
                filters={[{ any: "Any result", options: [["failing", "Some failed"], ["clean", "None failed"]], of: (f) => (f.failed > 0 ? "failing" : "clean") }]}
                columns={[
                  { label: "Flow", render: (f) => <span className="font-medium">{f.flow}</span>, csv: (f) => f.flow },
                  { label: "Runs", align: "right", render: (f) => number(f.runs), csv: (f) => f.runs },
                  { label: "Failed", align: "right", render: (f) => <span className={f.failed ? "text-danger" : ""}>{number(f.failed)}</span>, csv: (f) => f.failed },
                  { label: "Average", align: "right", render: (f) => nw(ms(f.avg_ms)), csv: (f) => f.avg_ms },
                  { label: "Slowest 5%", align: "right", render: (f) => nw(ms(f.p95_ms)), csv: (f) => f.p95_ms },
                  { label: "Share of time", render: (f) => <ShareBar share={f.spent / spent}>{f.spent / spent < 0.005 ? "<1%" : `${Math.round((f.spent / spent) * 100)}%`}</ShareBar>, csv: (f) => f.spent },
                ]} />
            </Pane>
            <Pane className="md:col-span-6" title="What went wrong" actions={runs.failures.length > 0 && <Button size="sm" onClick={() => go("flows?section=runs")}>All runs</Button>} flush>
              <Table rows={runs.failures.map((f, i) => ({ ...f, id: i }))} search="failures" text={(f) => `${f.flow} ${f.error}`} empty="No flow failed." columns={[
                { label: "Error", render: (f) => <span className="block max-w-[420px] truncate" title={f.error}>{f.error || "It gave no reason"}</span> },
                { label: "Flow", key: "flow" },
                { label: "Started by", render: (f) => BY[f.trigger] || f.trigger },
                { label: "Times", align: "right", render: (f) => number(f.count) },
                { label: "Last", align: "right", render: (f) => ago(f.at) },
              ]} />
            </Pane>
            <Pane className="md:col-span-3" title="Events over time">
              <Chart data={events.series} series={EVENTS} stepSeconds={step} height={170} bare timeAxis empty="No events in this period." />
            </Pane>
            <Pane className="md:col-span-3" title="Webhooks sent" description={webhooks.total ? `${number(webhooks.total)} in all, ${number(webhooks.failed)} failed` : undefined}>
              {webhooks.total ? <Chart data={webhooks.series} series={CALLS} stepSeconds={step} height={170} bare timeAxis /> : <p className="m-0 grid h-40 place-items-center text-ui text-muted">No webhooks in this period.</p>}
            </Pane>
          </>
        );
      }}
    </Loading>
  );
}
