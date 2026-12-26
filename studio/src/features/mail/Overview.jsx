// Mail at a glance: whether it is going out and through whom, the last 30 days, what needs attention, and the latest messages.

import { reachDays } from "@/app/core/plan";
import { Alert, Button, Card, Loading, Table, when } from "@/shared/components/ui";
import { envHref } from "@/app/shell/Layout";
import { router } from "@/app/core/nav";
import { envPath, useApi } from "@/app/core/api";
import { Stack } from "@/features/analytics/Pane";
import { MailHero, MailVerdict } from "@/features/analytics/services/Mail";
import { MailStatus } from "@/features/mail/common";
import { PROBLEMS, reasonFix, reasonName, sourceName } from "@/features/mail/words";

const DAY = 24 * 60;

export function Overview({ env, setup, onGo, onOpenMessage }) {
  const days = reachDays(30);
  const found = useApi(envPath(env, "/mail/insights"), { params: { minutes: days * DAY }, interval: 60000 });
  const recent = useApi(envPath(env, "/mail/log"), { params: { limit: 8 }, interval: 60000 });
  const from = (setup?.settings || []).find((r) => r.setting === "from")?.value;
  const through = setup?.transport === "sendly" ? "Sendly" : (setup?.settings || []).find((r) => r.setting === "host")?.value;
  return (
    <Loading state={found}>
      {(d) => (
        <Stack className="pt-0">
          <MailVerdict totals={d.totals} setup={setup}>
            {setup?.configured && <span className="mr-3 text-muted">{setup.provider === "pawabase" ? "Pawabase mail" : through}{from ? ` · ${from}` : ""}</span>}
            <Button size="sm" variant={setup && !setup.configured ? "primary" : "default"} onClick={() => onGo("delivery")}>{setup && !setup.configured ? "Set up mail" : "Setup"}</Button>
          </MailVerdict>
          {setup?.provider === "pawabase" && <Alert tone="warn" className="md:col-span-6">For testing only. Add your own provider before you go live: this sender is shared, and stops at its limit.</Alert>}
          <MailHero d={d} title={days === 1 ? "Last 24 hours" : `Last ${days} days`} />
          {d.reasons.length > 0 && (
            <Card flush className="md:col-span-6" title="Needs attention" actions={<Button size="sm" variant="ghost" onClick={() => onGo("activity", { status: PROBLEMS })}>See messages</Button>}>
              <Table rows={d.reasons} onRowClick={(r) => onOpenMessage(r.id)} columns={[
                { label: "Problem", render: (r) => <span className="font-medium-plus">{reasonName(r.reason)}</span> },
                { label: "What to do", render: (r) => <span className="text-muted">{reasonFix(r.reason)}</span> },
                { label: "Messages", align: "right", render: (r) => r.n.toLocaleString() },
              ]} />
            </Card>
          )}
          <Card flush className="md:col-span-6" title="Latest messages" actions={<><Button size="sm" variant="ghost" onClick={() => router.visit(`${envHref(env, "analytics")}?section=mail`)}>Analytics</Button><Button size="sm" variant="ghost" onClick={() => onGo("activity")}>All sent mail</Button></>}>
            <Table state={recent} rows={recent.data?.data} empty="Nothing sent yet." onRowClick={(m) => onOpenMessage(m.id)} columns={[
              { label: "Subject", render: (m) => <span className="block max-w-[320px] truncate font-medium-plus">{m.subject || "(no subject)"}</span> },
              { label: "To", render: (m) => <span className="block max-w-[220px] truncate">{(m.to || []).join(", ")}</span> },
              { label: "Sent by", render: (m) => <span className="text-muted">{sourceName(m.source)}</span> },
              { label: "Status", render: (m) => <MailStatus value={m.status} /> },
              { label: "When", align: "right", render: (m) => <span className="whitespace-nowrap text-muted">{when(m.created_at)}</span> },
            ]} />
          </Card>
        </Stack>
      )}
    </Loading>
  );
}
