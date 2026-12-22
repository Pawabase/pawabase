// One event, opened from the event log: what it was, what it carried, and what handled it.
import { Link } from "../../../lib/nav";
import { envHref } from "../../../components/Layout";
import { Alert, Badge, Card, Details, IdChip, Sheet, Status, when } from "../../../components/ui";
import { dateText } from "../../../../ui/details";

/** What each kind of listener is called. */
const LISTENER = { flow: "Flow", webhook: "Webhook", subscription: "Subscription", realtime: "Realtime channel", function: "Function" };

/** A short line for the event log: how many listeners an event had and whether any failed. */
export function listenerSummary(event) {
  const listeners = event.consumers || [];
  if (listeners.length === 0) return { text: "Nobody listening", failed: 0 };
  const failed = listeners.filter((listener) => listener.status === "failed").length;
  return { text: `${listeners.length} listener${listeners.length === 1 ? "" : "s"}`, failed };
}

/** Where a listener lives in Studio, when it has a page. */
function listenerHref(env, listener) {
  if (listener.type === "flow") return envHref(env, "flows", listener.target);
  if (listener.type === "webhook") return envHref(env, "webhook-deliveries");
  return null;
}

const label = "text-xs text-muted";

export default function EventDetail({ env, event, onClose }) {
  const listeners = event.consumers || [];
  const when_ = event.occurred_at || event.created_at;
  return (
    <Sheet title={<code>{event.name}</code>} subtitle={`${dateText(when_)} · ${when(when_)}`} icon="events" onClose={onClose}>
      <Card title="About this event" actions={<IdChip label="Event ID" value={event.event_id} />}>
        <div className="grid grid-cols-4 gap-x-6 gap-y-3 max-layout:grid-cols-2 max-phone:grid-cols-1">
          <div><div className={label}>Came from</div><div className="text-ui text-fg">{event.source || "—"}</div></div>
          <div><div className={label}>Caused by</div><div className="text-ui text-fg">{event.actor || "—"}</div></div>
          <div><div className={label}>Handed to listeners</div><div className="text-ui text-fg">{event.routed_at ? when(event.routed_at) : "Still being handed out"}</div></div>
          <div><div className={label}>Request</div><div className="text-ui text-fg">{event.request_id ? <Link className="underline decoration-line-strong underline-offset-2" href={`${envHref(env, "logs")}?request=${encodeURIComponent(event.request_id)}`}>Open the request</Link> : "Not from a request"}</div></div>
        </div>
      </Card>

      <Card title="What handled it" description="Every flow, webhook and subscription it was handed to.">
          {listeners.length === 0 ? (
            <p className="m-0 text-ui-sm text-muted">Nothing listens for this event yet. Add a subscription, or start a flow with an event trigger, to act on it.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {listeners.map((listener, index) => {
                const href = listenerHref(env, listener);
                return (
                  <li key={`${listener.type}-${listener.target}-${index}`} className="rounded-control border border-line px-3 py-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge>{LISTENER[listener.type] || listener.type}</Badge>
                      {href ? <Link href={href} className="min-w-0 truncate font-medium text-fg underline decoration-line-strong underline-offset-2">{listener.target}</Link> : <b className="min-w-0 truncate font-medium text-fg">{listener.target}</b>}
                      {listener.node && <span className="text-xs text-faint">at {listener.node}</span>}
                      <span className="ml-auto"><Status value={listener.status} /></span>
                    </div>
                    {listener.error && <Alert tone="error" className="mt-2">{listener.error}</Alert>}
                  </li>
                );
              })}
            </ul>
          )}
      </Card>

      <Card title="What it carried" description="The event's payload.">
        <Details value={event.payload} />
      </Card>
    </Sheet>
  );
}
