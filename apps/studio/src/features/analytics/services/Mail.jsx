import Chart from "@/shared/components/Chart";
import { Button, Loading, Table } from "@/shared/components/ui";
import { envHref } from "@/app/shell/Layout";
import { router } from "@/app/core/nav";
import { envPath, useApi } from "@/app/core/api";
import { Pane } from "@/features/analytics/Pane";
import { ago, Gauge, number, percent } from "@/features/analytics/shared";
import { byHour } from "@/features/analytics/lib/services";
import { Clock, Fact, Hero, moved, Ranked, Split } from "@/features/analytics/services/visuals";
import { PROBLEMS, reasonFix, reasonName, sourceName, verdict } from "@/features/mail/words";

export const MAIL_SERIES = [{ key: "arrived", label: "Sent", color: "var(--color-brand)", type: "bar" }, { key: "problems", label: "Did not arrive", color: "var(--color-danger)", type: "bar" }, { key: "held", label: "Not sent", color: "var(--color-faint)", type: "bar" }];
const DOT = { ok: "bg-ok", bad: "bg-danger", warn: "bg-warn", none: "bg-line-hover" };
const ALLOWANCES = { emails: "Emails", pawabase_emails: "Through Pawabase mail" };

/** Sent mail, already narrowed: ``{ status, source, template, message }``. */
export const sentMail = (env, params = {}) => router.visit(`${envHref(env, "mail")}?${new URLSearchParams({ section: "activity", ...params })}`);

/** Is mail going out: one line, and who sends it. */
export function MailVerdict({ totals, setup, children }) {
  const { tone, words } = verdict(totals, setup);
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-ui text-muted md:col-span-6">
      <span className="inline-flex items-center gap-2 font-medium text-fg"><span className={`size-2 rounded-full ${DOT[tone]}`} />{words}</span>
      <span className="ml-auto flex items-center gap-1">{children}</span>
    </div>
  );
}

/** The chart of a period with its three numbers. Used here and at the top of the Mail page. */
export function MailHero({ d, title = "Mail" }) {
  const now = d.totals, was = d.previous;
  const bad = (t) => t.failed + t.bounced + t.complained;
  return (
    <Hero title={title} legend={MAIL_SERIES} facts={<>
      <Fact label="Sent" count={now.out} delta={moved(now.out, was.out)} worse="down" />
      <Fact label="Did not arrive" count={bad(now)} delta={moved(bad(now), bad(was))} />
      {now.waiting > 0 ? <Fact label="Waiting" count={now.waiting} /> : <Fact label="Not sent" count={now.held} />}
    </>}>
      <Chart data={d.series} series={MAIL_SERIES} stepSeconds={d.step_seconds} height={208} empty="No mail in this period." />
    </Hero>
  );
}

/** How far messages got, each step as a share of what was sent. */
function Journey({ totals }) {
  const steps = [["Sent", totals.out], ["Delivered", totals.delivered], ["Opened", totals.opened], ["Clicked", totals.clicked]];
  return (
    <div className="grid grid-cols-2 gap-px overflow-hidden rounded-control border border-line bg-line sm:grid-cols-4">
      {steps.map(([label, n], i) => (
        <div key={label} className="relative flex h-28 flex-col justify-between bg-surface p-3.5">
          <span className="absolute inset-x-0 bottom-0 bg-brand/10" style={{ height: `${totals.out ? (n / totals.out) * 100 : 0}%` }} aria-hidden="true" />
          <span className="relative text-ui-sm text-muted">{label}</span>
          <span className="relative flex items-baseline justify-between gap-2"><b className="text-display-sm leading-none font-semibold tracking-[-0.02em] tabular-nums">{number(n)}</b>{i > 0 && totals.out > 0 && <span className="text-ui-sm text-muted tabular-nums">{percent(n / totals.out)}</span>}</span>
        </div>
      ))}
    </div>
  );
}

/** How long messages waited before they left, from the counts of those under each limit. */
function speeds(speed) {
  const upto = [["under_2", "Within 2 seconds"], ["under_10", "Within 10 seconds"], ["under_60", "Within a minute"], ["under_300", "Within 5 minutes"]];
  let before = 0;
  const parts = upto.map(([key, label]) => { const value = speed[key] - before; before = speed[key]; return { key, label, value }; });
  return [...parts, { key: "later", label: "Longer", value: speed.total - before }];
}

/** Mail: whether it gets there, what sends it, where it goes, and why some of it does not arrive. */
export default function Mail({ env, minutes }) {
  const found = useApi(envPath(env, "/mail/insights"), { params: { minutes }, interval: 15000 });
  const setup = useApi(envPath(env, "/mail/config"));
  return (
    <Loading state={found}>
      {(d) => {
        const now = d.totals, reports = now.delivered + now.bounced + now.opened > 0;
        const rate = (row, key) => (row.out ? percent(row[key] / row.out) : "–");
        const lost = (row) => row.failed + row.bounced + row.complained;
        return (
          <>
            <MailVerdict totals={now} setup={setup.data}>
              {setup.data && !setup.data.configured && <Button size="sm" onClick={() => router.visit(`${envHref(env, "mail")}?section=delivery`)}>Set up mail</Button>}
              <Button size="sm" variant="ghost" onClick={() => sentMail(env)}>Open Sent mail</Button>
            </MailVerdict>
            <MailHero d={d} />
            <Pane className="md:col-span-6" title="How far it got" description={reports ? undefined : "Your provider does not report what happens after it takes a message. Sendly does."}>
              <Journey totals={now} />
            </Pane>
            <Pane className="md:col-span-3" title="Why it did not arrive" actions={d.reasons.length > 0 && <Button size="sm" variant="ghost" onClick={() => sentMail(env, { status: PROBLEMS })}>See messages</Button>}>
              <Ranked tone="danger" empty="Everything arrived." onPick={(r) => sentMail(env, { message: r.id })}
                items={d.reasons.map((r) => ({ key: r.reason, label: reasonName(r.reason), value: r.n, note: reasonFix(r.reason), id: r.id }))} />
            </Pane>
            <Pane className="md:col-span-3" title="What sent it">
              <Ranked empty="No mail in this period." onPick={(s) => sentMail(env, { source: s.key })} items={d.sources.map((s) => ({ key: s.name, label: sourceName(s.name), value: s.total, bad: lost(s) }))} />
            </Pane>
            <Pane className="md:col-span-6" title="Templates" flush>
              <Table rows={d.templates} search="templates" text={(t) => t.name || "Without a template"} empty="No mail in this period." onRowClick={(t) => t.name && sentMail(env, { template: t.name })}
                filters={[{ any: "Any result", options: [["lost", "Some did not arrive"], ["unopened", "Never opened"]], of: (t) => [...(lost(t) ? ["lost"] : []), ...(t.delivered && !t.opened ? ["unopened"] : [])] }]}
                columns={[
                  { label: "Template", sort: (t) => t.name, render: (t) => (t.name ? <span className="font-medium-plus">{t.name}</span> : <span className="text-muted">Without a template</span>) },
                  { label: "Messages", align: "right", sort: (t) => t.total, render: (t) => number(t.total) },
                  { label: "Did not arrive", align: "right", sort: lost, render: (t) => <span className={lost(t) ? "text-danger" : ""}>{number(lost(t))}</span> },
                  ...(reports ? [
                    { label: "Opened", align: "right", sort: (t) => t.opened / (t.out || 1), render: (t) => rate(t, "opened") },
                    { label: "Clicked", align: "right", sort: (t) => t.clicked / (t.out || 1), render: (t) => rate(t, "clicked") },
                  ] : []),
                ]} />
            </Pane>
            <Pane className="md:col-span-3" title="Where it goes" description="The mail services of the people you write to.">
              <Ranked empty="No mail in this period." items={d.domains.map((x) => ({ key: x.name, label: x.name, value: x.total, bad: x.problems }))} />
            </Pane>
            <Pane className="md:col-span-3" title="Time of day" description="Sent mail by hour, in your time zone.">
              <Clock hours={byHour(d.hours)} noun="messages" />
            </Pane>
            <Pane className={d.allowance.length ? "md:col-span-3" : "md:col-span-6"} title="How long it waited" description="From being asked for to leaving your project.">
              {d.speed.total ? <Split items={speeds(d.speed)} /> : <p className="m-0 text-ui text-muted">Nothing left in this period.</p>}
            </Pane>
            {d.allowance.length > 0 && (
              <Pane className="md:col-span-3" title="This month" bodyClass="flex flex-col gap-4">
                {d.allowance.map((a) => <Gauge key={a.metric} label={ALLOWANCES[a.metric]} used={a.used} total={a.limit} text={`${number(a.used)} of ${number(a.limit)}`} />)}
              </Pane>
            )}
            <Pane className="md:col-span-6" title="Addresses that did not get their mail" flush>
              <Table rows={d.addresses} search="addresses" text={(a) => a.address} empty="Everyone got their mail." onRowClick={(a) => sentMail(env, { message: a.id })}
                filters={[{ any: "Any reason", options: [...new Set(d.addresses.map((a) => a.reason))].map((r) => [r, reasonName(r)]), of: (a) => a.reason }]}
                columns={[
                  { label: "Address", sort: (a) => a.address, render: (a) => a.address },
                  { label: "Why", render: (a) => reasonName(a.reason) },
                  { label: "Times", align: "right", sort: (a) => a.n, render: (a) => number(a.n) },
                  { label: "Last", align: "right", sort: (a) => a.last, render: (a) => ago(a.last) },
                ]} />
            </Pane>
          </>
        );
      }}
    </Loading>
  );
}
