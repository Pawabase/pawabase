import { Link } from "@/app/core/nav";
import { Card, Loading, Table, when } from "@/shared/components/ui";
import { envHref } from "@/app/shell/Layout";
import { COLOR, RateBadge, SeriesCard, num } from "@/features/observability/system";
import { ms } from "@/features/observability/shared";

export default function Flows({ env, system }) {
  return (
    <Loading state={system}>
      {(s) => {
        const f = s.flows;
        const rate = f.totals.runs ? Math.round(((f.totals.runs - f.totals.failed) / f.totals.runs) * 1000) / 10 : null;
        return (
          <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5">
            <SeriesCard title="Runs over time" window={s.window} data={f.series} lines={[["succeeded", "Succeeded", COLOR.ok], ["failed", "Failed", COLOR.bad, "line"]]} empty="No flow runs in this window." />
            <Card icon="flows" flush title="By flow" actions={<Link className="link-more inline-flex items-center gap-0.5 text-ui-sm font-semibold text-muted [&:hover]:text-fg" href={`${envHref(env, "flows")}?section=runs`}>All runs</Link>}>
              <Table rows={f.by_flow} empty="No flow runs in this window." columns={[
                { label: "Flow", render: (x) => <b>{x.flow}</b> }, { label: "Runs", key: "runs" },
                { label: "Failed", render: (x) => x.failed ? <span className="text-danger text-ui-sm font-medium">{x.failed}</span> : 0 },
                { label: "Success", render: (x) => <RateBadge value={x.success_rate} /> },
                { label: "Avg", render: (x) => ms(x.avg_ms) }, { label: "p95", render: (x) => x.p95_ms != null ? ms(x.p95_ms) : "—" },
              ]} />
            </Card>
            <Card icon="pulse" flush title="Recent failures">
              <Table rows={f.recent_failures} empty="No flow failed in this window." columns={[
                { label: "When", render: (x) => when(x.at) }, { label: "Flow", render: (x) => <b>{x.flow}</b> }, { label: "Trigger", key: "trigger" },
                { label: "Error", render: (x) => <span className="text-danger text-ui-sm font-medium">{x.error.slice(0, 140)}</span> },
              ]} />
            </Card>
          </div>
        );
      }}
    </Loading>
  );
}
