import { Badge, Button, Loading } from "@/shared/components/ui";
import { tw, useTW } from "@/features/traffic/api";
import { Pane, Stack } from "@/features/analytics/Pane";
import { ago } from "@/features/analytics/shared";

const TONE = { critical: "danger", high: "danger", warning: "warn", medium: "warn", info: "info" };

/** What Pawabase noticed without a rule: a route that started failing, traffic that jumped, a service that went quiet. */
export default function Unusual({ env }) {
  const list = useTW(env, "/v1/detections", { minutes: 1440 });
  return (
    <Stack>
      <Pane className="md:col-span-6" title="Noticed lately" description="Found by watching the numbers, with no rule to write. Muted ones stay hidden for a day.">
        <Loading state={list}>
          {(d) => d.data.length === 0 ? <p className="m-0 text-ui text-muted">Nothing unusual in the last day.</p> : (
            <ul className="m-0 flex list-none flex-col divide-y divide-line p-0">
              {d.data.map((x) => (
                <li key={x.id} className="flex items-start justify-between gap-4 py-3">
                  <div className="flex min-w-0 flex-col gap-1">
                    <span className="flex items-center gap-2 text-ui font-medium"><Badge tone={TONE[x.severity] || "neutral"}>{x.closed_at ? "Over" : x.severity}</Badge>{x.title}</span>
                    <span className="text-ui-sm text-muted">Started {ago(x.opened_at)}{x.closed_at ? ` · ended ${ago(x.closed_at)}` : ""}</span>
                  </div>
                  {!x.closed_at && <Button size="sm" onClick={async () => { await tw(env, `/v1/detections/${x.id}/mute`, { method: "POST", body: { hours: 24 } }).catch(() => null); list.reload(); }}>Mute 24 h</Button>}
                </li>
              ))}
            </ul>
          )}
        </Loading>
      </Pane>
    </Stack>
  );
}
