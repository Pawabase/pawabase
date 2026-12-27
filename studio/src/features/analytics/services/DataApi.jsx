import { inPlan } from "@/app/core/plan";
import { useMemo, useState } from "react";
import Chart from "@/shared/components/Chart";
import { Loading, Segmented, Table } from "@/shared/components/ui";
import { term, useTW } from "@/features/traffic/api";
import { useApi } from "@/app/core/api";
import { Pane } from "@/features/analytics/Pane";
import { bytes, ms, number, nw, percent, ShareBar } from "@/features/analytics/shared";
import { ACTIONS, gather, isRead, pointsOf, sum, tableCall, tablesOf } from "@/features/analytics/lib/services";
import { Fact, Hero, Ranked, shade, Split, Weave } from "@/features/analytics/services/visuals";

const KINDS = [["all", "All"], ["reads", "Reads"], ["writes", "Writes"]];
const SERIES = [{ key: "reads", label: "Reads", color: "var(--color-brand)", type: "bar" }, { key: "writes", label: "Writes", color: shade(2), type: "bar" }];

/** Queries Pawabase makes for itself: reading what tables there are, and its own tables. Nothing an index of yours would change. */
const OURS = /information_schema|pg_catalog|indisunique|\bpb_|^SELECT 1 AS n /;

/** The data API by table: what is read and written, when, and what makes it slow. */
export default function DataApi({ env, minutes, onFind }) {
  const over = useTW(env, "/v1/breakdown/routes", { minutes, service: "tablo" });
  const rows = useTW(env, "/v1/breakdown", { minutes, by: "route", order: "requests", limit: 300, service: "tablo" });
  const slow = useTW(env, inPlan("queries") ? "/v1/slow-queries" : null, { minutes, over: 20, limit: 50, service: "tablo" });
  const resources = useApi("/resources");
  const [kind, setKind] = useState("all");
  const known = useMemo(() => (resources.data?.data ? new Set(resources.data.data.map((r) => r.name)) : null), [resources.data]);
  const mine = (name) => { const call = tableCall(name); return call && (!known || known.has(call.table)) ? call : null; };
  return (
    <Loading state={over}>
      {(d) => {
        const mix = pointsOf(d.times, gather(d.routes, (name) => { const call = mine(name); return call && (isRead(call.action) ? "reads" : "writes"); }));
        const reads = sum(mix.map((p) => p.reads || 0)), writes = sum(mix.map((p) => p.writes || 0));
        const wanted = (call) => kind === "all" || isRead(call.action) === (kind === "reads");
        const woven = gather(d.routes, (name) => { const call = mine(name); return call && wanted(call) && call.table; }).slice(0, 12);
        const actions = gather(d.routes, (name) => mine(name)?.action);
        const tables = tablesOf(rows.data?.data || [], known);
        const heavy = [...tables].map((t) => ({ key: t.table, label: t.table, mono: true, value: t.reads ? t.bytes / t.n : 0 })).filter((t) => t.value > 0).sort((a, b) => b.value - a.value).slice(0, 6);
        const total = sum(tables.map((t) => t.n)) || 1;
        return (
          <>
            <Hero title="Reads and writes" legend={SERIES} facts={<>
              <Fact label="Reads" count={reads} />
              <Fact label="Writes" count={writes} />
              <Fact label="Database time per query" value={slow.data?.total_queries ? ms(slow.data.avg_ms) : "–"} note={slow.data?.total_queries ? `${number(slow.data.total_queries)} queries` : undefined} />
            </>}>
              <Chart data={mix} series={SERIES} stepSeconds={d.step_seconds} height={208} empty="No table was read or written in this period." />
            </Hero>
            <Pane className="md:col-span-6" title="Busy tables, over time" actions={<Segmented options={KINDS} value={kind} onChange={setKind} />}>
              {woven.length ? <Weave rows={woven} times={d.times} /> : <p className="m-0 py-8 text-center text-ui text-muted">No {kind === "all" ? "requests" : kind} in this period.</p>}
            </Pane>
            <Pane className="md:col-span-6" title="Tables" flush>
              <Table rows={tables} state={rows} search="tables" text={(t) => t.table} empty="No table was used in this period." onRowClick={(t) => onFind(term("path", `/${t.table}`))}
                filters={[{ any: "Any use", options: [["read", "Mostly read"], ["write", "Mostly written"], ["failing", "Failing"]], of: (t) => [t.reads >= t.n / 2 ? "read" : "write", ...(t.errors ? ["failing"] : [])] }]}
                columns={[
                  { label: "Table", render: (t) => <span className="font-mono text-ui-sm">{t.table}</span>, csv: (t) => t.table },
                  { label: "Requests", render: (t) => <ShareBar share={t.n / total}>{number(t.n)}</ShareBar>, csv: (t) => t.n },
                  { label: "Read / write", render: (t) => <span className="flex h-1.5 w-24 gap-0.5 overflow-hidden rounded-full" title={`${number(t.reads)} reads, ${number(t.n - t.reads)} writes`}><i style={{ width: `${(t.reads / t.n) * 100}%`, background: shade(0) }} /><i className="flex-1" style={{ background: shade(2) }} /></span>, csv: (t) => t.reads },
                  { label: "Average", align: "right", render: (t) => nw(ms(t.avg)), csv: (t) => t.avg },
                  { label: "Slowest 5%", align: "right", render: (t) => nw(ms(t.p95)), csv: (t) => t.p95 },
                  { label: "Refused", align: "right", render: (t) => nw(percent(t.refused / t.n)), csv: (t) => t.refused },
                  { label: "Failed", align: "right", render: (t) => <span className={t.errors ? "text-danger" : ""}>{percent(t.errors / t.n)}</span>, csv: (t) => t.errors },
                ]} />
            </Pane>
            <Pane className="md:col-span-3" title="What was asked">
              <Split items={ACTIONS.map(([key, label]) => ({ key, label, value: sum(actions.find((a) => a.key === key)?.n || []) })).sort((a, b) => b.value - a.value)} />
              {!actions.length && <p className="m-0 text-ui text-muted">Nothing in this period.</p>}
            </Pane>
            <Pane className="md:col-span-3" title="Largest answers" description="Average size. Ask for fewer fields or rows to make one smaller.">
              <Ranked items={heavy} format={bytes} />
            </Pane>
            {inPlan("queries") && <Pane className="md:col-span-6" title="Slow queries" description="Took 20 ms or more. An index on the columns after WHERE usually helps." flush>
              <Table rows={(slow.data?.data || []).filter((q) => !OURS.test(q.sql))} pageSize={8} state={slow} search="queries" text={(q) => q.sql} empty="No slow queries in this period." columns={[
                { label: "Query", render: (q) => <span className="block max-w-[440px] truncate font-mono text-ui-sm" title={q.sql}>{q.sql}</span>, csv: (q) => q.sql },
                { label: "Times", align: "right", render: (q) => number(q.calls) },
                { label: "Average", align: "right", render: (q) => nw(ms(q.avg_ms)) },
                { label: "Longest", align: "right", render: (q) => nw(ms(q.max_ms)) },
                { label: "Time in all", align: "right", render: (q) => nw(ms(q.total_ms)) },
              ]} />
            </Pane>}
          </>
        );
      }}
    </Loading>
  );
}
