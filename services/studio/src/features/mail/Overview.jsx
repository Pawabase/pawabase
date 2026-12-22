// Mail at a glance: how much went out over the last 30 days (a bar for each day), how delivery is set up, which templates are used,
// what failed, and the latest messages.

import { Button, Card, cn, Loading, when } from "@/shared/components/ui";
import { envPath, useApi } from "@/app/core/api";
import { MailStatus } from "@/features/mail/common";

const day = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** One bar a day: what was sent, with what failed stacked on top. */
function Bars({ series }) {
  const peak = Math.max(1, ...series.map((d) => d.sent + d.failed));
  const quiet = series.every((d) => !d.sent && !d.failed);
  return (
    <div>
      <div className="flex h-[132px] items-end gap-[3px]">
        {series.map((d) => {
          const total = d.sent + d.failed;
          return (
            <div key={d.day} title={`${day(d.day)}: ${d.sent} sent${d.failed ? `, ${d.failed} failed` : ""}`} className="group flex h-full flex-1 flex-col justify-end">
              {quiet || !total
                ? <div className="h-[3px] rounded-full bg-line" />
                : (
                  <div className="flex flex-col justify-end overflow-hidden rounded-hair transition-opacity group-hover:opacity-80" style={{ height: `${Math.max(4, (total / peak) * 100)}%` }}>
                    {d.failed > 0 && <div className="bg-danger" style={{ flex: d.failed }} />}
                    {d.sent > 0 && <div className="bg-brand" style={{ flex: d.sent }} />}
                  </div>
                )}
            </div>
          );
        })}
      </div>
      <div className="mt-2 flex justify-between text-xs text-faint"><span>{day(series[0].day)}</span><span>{quiet ? "Nothing sent in this time" : "Today"}</span></div>
    </div>
  );
}

function Fact({ label, children }) {
  return (
    <div className="flex items-baseline justify-between gap-4 px-4 py-2.5 text-ui">
      <span className="shrink-0 text-muted">{label}</span>
      <span className="min-w-0 truncate text-right font-medium-plus text-fg">{children}</span>
    </div>
  );
}

export function Overview({ env, setup, onGo, onOpenMessage }) {
  const base = envPath(env);
  const stats = useApi(`${base}/mail/stats`, { params: { days: "30" }, interval: 20000 });
  const recent = useApi(`${base}/mail/log`, { params: { limit: 8 }, interval: 15000 });
  const configured = Boolean(setup?.configured) && !setup?.suppressed;
  const row = (name) => (setup?.settings || []).find((r) => r.setting === name)?.value;
  const own = setup?.provider !== "pawabase";
  const state = configured ? "On" : setup?.configured ? "Paused" : "Not set up";

  return (
    <div className="flex flex-col gap-5">
      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
        <Card title="Last 30 days" description="Messages this environment sent">
          <Loading state={stats}>
            {(s) => (
              <>
                <div className="flex flex-wrap items-baseline gap-x-6 gap-y-1">
                  <div><b className="text-display leading-none font-semibold tracking-[-0.02em] tabular-nums">{(s.by_status.sent || 0).toLocaleString()}</b><span className="ml-2 text-ui text-muted">sent</span></div>
                  <span className={cn("text-ui", s.by_status.failed ? "text-danger" : "text-muted")}>{(s.by_status.failed || 0).toLocaleString()} failed</span>
                  <span className="text-ui text-muted">{(s.scheduled || 0).toLocaleString()} scheduled</span>
                </div>
                <Bars series={s.series} />
              </>
            )}
          </Loading>
        </Card>

        <Card flush title="Delivery" actions={<Button size="sm" variant={configured ? "default" : "primary"} onClick={() => onGo("delivery")}>{configured ? (own ? "Change" : "Use your own") : "Set up"}</Button>}>
          <div className="flex flex-col divide-y divide-line">
            <Fact label="Status">{state}</Fact>
            <Fact label="Sends through">{configured ? (own ? row("host") : "Pawabase mail") : "Nothing yet"}</Fact>
            <Fact label="From">{row("from") || "Not set"}</Fact>
          </div>
          {!configured && <p className="m-0 border-t border-line px-4 py-3 text-ui-sm text-muted">Messages are recorded here but not delivered until a provider is set up.</p>}
        </Card>
      </div>

      <Loading state={stats}>
        {(s) => {
          const most = Math.max(1, ...s.top_templates.map((t) => t.count));
          return (
            <div className="grid gap-5 lg:grid-cols-2">
              <Card flush title="Templates in use" actions={<Button size="sm" variant="ghost" onClick={() => onGo("templates")}>All templates</Button>}>
                {s.top_templates.length === 0
                  ? <p className="m-0 px-4 py-6 text-ui text-muted">No template has been sent yet.</p>
                  : (
                    <div className="flex flex-col divide-y divide-line">
                      {s.top_templates.map((t) => (
                        <div key={t.template} className="relative flex items-center justify-between gap-4 px-4 py-2.5 text-ui">
                          <span className="absolute inset-y-0 left-0 bg-brand-soft" style={{ width: `${(t.count / most) * 100}%` }} aria-hidden="true" />
                          <span className="relative min-w-0 truncate font-medium-plus">{t.template}</span>
                          <span className="relative tabular-nums text-muted">{t.count.toLocaleString()}</span>
                        </div>
                      ))}
                    </div>
                  )}
              </Card>
              <Card flush title="Needs attention" actions={s.errors.length > 0 && <Button size="sm" variant="ghost" onClick={() => onGo("activity")}>Sent mail</Button>}>
                {s.errors.length === 0
                  ? <p className="m-0 px-4 py-6 text-ui text-muted">Nothing has failed in this time.</p>
                  : (
                    <div className="flex flex-col divide-y divide-line">
                      {s.errors.slice(0, 4).map((e) => (
                        <button key={e.id} type="button" onClick={() => onOpenMessage(e.id)} className="flex flex-col gap-0.5 px-4 py-2.5 text-left hover:bg-hover">
                          <span className="truncate text-ui font-medium-plus text-fg">{e.subject || "(no subject)"}</span>
                          <span className="truncate text-xs text-danger">{e.error || "Could not be delivered"}</span>
                        </button>
                      ))}
                    </div>
                  )}
              </Card>
            </div>
          );
        }}
      </Loading>

      <Card flush title="Recent messages" actions={<Button size="sm" variant="ghost" onClick={() => onGo("activity")}>See all</Button>}>
        <Loading state={recent} empty="Nothing sent yet.">
          {(data) => (
            <div className="flex flex-col">
              {data.data.map((m) => (
                <button key={m.id} type="button" className="flex items-center gap-4 border-t border-line px-4 py-2.5 text-left text-ui text-fg first:border-t-0 hover:bg-hover" onClick={() => onOpenMessage(m.id)}>
                  <span className="min-w-0 flex-1">
                    <b className="block truncate font-medium-plus">{m.subject || "(no subject)"}</b>
                    <small className="block truncate text-xs text-muted">{(m.to || []).join(", ")}</small>
                  </span>
                  <span className="hidden w-36 shrink-0 truncate text-ui-sm text-muted md:block">{m.template || ""}</span>
                  <MailStatus value={m.status} />
                  <span className="w-20 shrink-0 text-right text-xs whitespace-nowrap text-faint">{when(m.created_at)}</span>
                </button>
              ))}
            </div>
          )}
        </Loading>
      </Card>
    </div>
  );
}
