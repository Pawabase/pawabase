import Chart from "@/shared/components/Chart";
import { Loading, Table } from "@/shared/components/ui";
import { term } from "@/features/traffic/api";
import { useApi } from "@/app/core/api";
import { Pane } from "@/features/analytics/Pane";
import { ago, Gauge, number, percent } from "@/features/analytics/shared";
import { byHour } from "@/features/analytics/lib/services";
import { Clock, Fact, Hero, moved, Ranked } from "@/features/analytics/services/visuals";

const SERIES = [{ key: "sign_ins", label: "Signed in", color: "var(--color-brand)", type: "bar" }, { key: "failures", label: "Refused", color: "var(--color-danger)", type: "bar" }];
const NEW = [{ key: "new_users", label: "New accounts", color: "var(--color-brand)", type: "bar" }];
const METHODS = { password: "Password", magic_link: "Email link", email_code: "Code by email", email_verification: "After confirming their email", passkey: "Passkey", anonymous: "Guest", recovery: "After a password reset", totp: "Authenticator code" };
const words = (value) => { const text = String(value || "unknown").replace(/[_:]/g, " "); return text.charAt(0).toUpperCase() + text.slice(1); };

/** Signing in: who gets in, who does not and why, and how well accounts are protected. */
export default function SignIn({ env, minutes, onFind }) {
  const found = useApi("/insights", { service: "auth", params: { minutes }, interval: 60000 });
  const stats = useApi("/stats", { service: "auth", interval: 60000 });
  const s = stats.data;
  void env;
  return (
    <Loading state={found}>
      {(d) => {
        const now = d.totals, was = d.previous, tries = now.sign_ins + now.failures;
        return (
          <>
            <Hero title="Sign-ins" legend={SERIES} facts={<>
              <Fact label="People who signed in" count={now.people} delta={moved(now.people, was.people)} worse="down" />
              <Fact label="Got in" value={tries ? percent(now.sign_ins / tries) : "–"} note={tries ? `${number(now.failures)} refused` : undefined} />
              <Fact label="New accounts" count={now.new_users} delta={moved(now.new_users, was.new_users)} worse="down" />
            </>}>
              <Chart data={d.series} series={SERIES} stepSeconds={d.step_seconds} height={208} empty="Nobody signed in during this period." />
            </Hero>
            <Pane className="md:col-span-3" title="How people sign in">
              <Ranked empty="Nobody signed in during this period." items={d.methods.map((m) => ({ key: m.method, label: METHODS[m.method] || words(m.method), value: m.sign_ins + m.failures, bad: m.failures, note: `${number(m.people)} ${m.people === 1 ? "person" : "people"}` }))} />
            </Pane>
            <Pane className="md:col-span-3" title="Why people were refused">
              <Ranked tone="danger" empty="Nobody was refused." items={d.reasons.map((r) => ({ key: r.reason, label: words(r.reason), value: r.n }))} />
            </Pane>
            <Pane className="md:col-span-3" title="Time of day" description="Sign-ins by hour, in your time zone.">
              <Clock hours={byHour(d.hours)} noun="sign-ins" />
            </Pane>
            <Pane className="md:col-span-3" title="Accounts" description={s ? `${number(s.users)} in all` : undefined} bodyClass="flex flex-col gap-4">
              {s && <>
                <Gauge label="Email confirmed" used={s.verified} total={s.users} text={`${number(s.verified)} of ${number(s.users)}`} calm />
                <Gauge label="Second step at sign-in" used={s.mfa} total={s.users} text={`${number(s.mfa)} of ${number(s.users)}`} calm />
                <Gauge label="Turned off" used={s.disabled} total={s.users} text={number(s.disabled)} calm />
              </>}
            </Pane>
            <Pane className="md:col-span-6" title="New accounts">
              <Chart data={d.series} series={NEW} stepSeconds={d.step_seconds} height={150} empty="No new accounts in this period." />
            </Pane>
            <Pane className="md:col-span-6" title="Addresses that were refused" description="One address trying many accounts is usually someone guessing passwords." flush>
              <Table rows={d.addresses} search="addresses" text={(a) => a.ip} empty="No address was refused." onRowClick={(a) => onFind(term("ip", a.ip))}
                filters={[{ any: "Any address", options: [["many", "Tried several accounts"], ["never", "Never got in"]], of: (a) => [...(a.accounts > 1 ? ["many"] : []), ...(a.sign_ins ? [] : ["never"])] }]}
                columns={[
                  { label: "Address", render: (a) => <span className="font-mono text-ui-sm">{a.ip}</span> },
                  { label: "Refused", align: "right", render: (a) => number(a.failures) },
                  { label: "Accounts tried", align: "right", render: (a) => <span className={a.accounts > 4 ? "font-medium text-danger" : ""}>{number(a.accounts)}</span> },
                  { label: "Got in", align: "right", render: (a) => number(a.sign_ins) },
                  { label: "Last", align: "right", render: (a) => ago(a.last) },
                ]} />
            </Pane>
          </>
        );
      }}
    </Loading>
  );
}
