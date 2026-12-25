import Chart from "@/shared/components/Chart";
import { Button, Loading, Table } from "@/shared/components/ui";
import { envHref } from "@/app/shell/Layout";
import { router } from "@/app/core/nav";
import { useTW } from "@/features/traffic/api";
import { useApi } from "@/app/core/api";
import { Pane } from "@/features/analytics/Pane";
import { ago, number, percent } from "@/features/analytics/shared";
import { gather, sum, toolCall } from "@/features/analytics/lib/services";
import { Fact, Hero, Ranked, Weave } from "@/features/analytics/services/visuals";

const MAIL = [{ key: "sent", label: "Sent", color: "var(--color-brand)", type: "bar" }, { key: "suppressed", label: "Held back", color: "var(--color-warn)", type: "bar" }, { key: "failed", label: "Failed", color: "var(--color-danger)", type: "bar" }];

/** Mail that left the project, and the other tools that share its service. */
export default function MailTools({ env, minutes }) {
  const system = useApi("/observability/system", { params: { minutes, only: "mail" }, interval: 15000 });
  const over = useTW(env, "/v1/breakdown/routes", { minutes, service: "control" });
  const tools = gather(over.data?.routes || [], (name) => toolCall(name).tool);
  return (
    <Loading state={system}>
      {({ mail, window }) => {
        const { total, sent, suppressed, failed } = mail.totals;
        return (
          <>
            <Hero title="Mail" legend={MAIL} facts={<>
              <Fact label="Sent" count={sent} />
              <Fact label="Went out" value={total ? percent(sent / total) : "–"} note={failed ? `${number(failed)} failed` : undefined} />
              <Fact label="Held back" count={suppressed} note={suppressed ? "bounced or opted out before" : undefined} />
            </>}>
              <Chart data={mail.series} series={MAIL} stepSeconds={window.step_seconds} height={208} empty="No mail in this period." />
            </Hero>
            <Pane className="md:col-span-2" title="By template">
              <Ranked search="templates" empty="No mail in this period." items={mail.by_template.map((t) => ({ key: t.template || "plain", label: t.template || "Without a template", value: t.total, bad: t.failed }))} />
            </Pane>
            <Pane className="md:col-span-4" title="Mail that failed" actions={<Button size="sm" onClick={() => router.visit(`${envHref(env, "mail")}?section=activity`)}>Sent mail</Button>} flush>
              <Table rows={mail.recent_failures} search="failed mail" text={(m) => `${m.subject || ""} ${m.error || ""}`} empty="No mail failed." columns={[
                { label: "Subject", render: (m) => <span className="block max-w-[200px] truncate" title={m.subject}>{m.subject || "No subject"}</span> },
                { label: "Reason", render: (m) => <span className="block max-w-[260px] truncate" title={m.error}>{m.error || "It gave no reason"}</span> },
                { label: "Times", align: "right", render: (m) => number(m.count || 1) },
                { label: "Last", align: "right", render: (m) => ago(m.at) },
              ]} />
            </Pane>
            <Pane className="md:col-span-6" title="Tools" description="Requests to the parts of the project that share this service.">
              {tools.length ? <Weave rows={tools.filter((t) => sum(t.n) > 0)} times={over.data.times} /> : <p className="m-0 py-8 text-center text-ui text-muted">No tool was used in this period.</p>}
            </Pane>
          </>
        );
      }}
    </Loading>
  );
}
