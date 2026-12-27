import { useCallback, useEffect, useState } from "react";
import ActivityGrid from "@/features/users/components/ActivityGrid";
import { Icon } from "@/shared/components/icons";
import { Badge, Button, Skeleton, when } from "@/shared/components/ui";
import { get, useApi } from "@/app/core/api";
import { AUTH } from "@/features/users/auth/shared";
import { Ticker } from "@/shared/lib/motion";

const TYPES = [
  { value: "all", label: "Everything", metric: "total", noun: "events", icon: "pulse" },
  { value: "signin", label: "Sign-ins", metric: "signin", noun: "sign-in events", icon: "enter" },
  { value: "account", label: "Account", metric: "account", noun: "account changes", icon: "settings" },
  { value: "request", label: "Requests", metric: "request", noun: "requests", icon: "terminal" },
];
const ICON = { signin: "enter", account: "settings", request: "terminal" };

const hourLabel = (h) => (h == null ? "—" : `${String(h).padStart(2, "0")}:00 UTC`);

/** What a person did in this environment: a year of days, a summary, their most used calls, and one feed of sign-ins,
 *  account changes and requests, filtered by kind. */
export default function UserActivity({ base, id }) {
  const activity = useApi(`${base}/users/${id}/activity`, AUTH);
  const [type, setType] = useState("all");
  const [rows, setRows] = useState([]);
  const [next, setNext] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const load = useCallback(async (kind, before) => {
    setLoading(true);
    try {
      const params = { limit: 30, ...(kind !== "all" ? { type: kind } : {}), ...(before ? { before } : {}) };
      const page = await get(`${base}/users/${id}/timeline`, { ...AUTH, params });
      setRows((current) => (before ? [...current, ...page.data] : page.data));
      setNext(page.next_before);
      setError(null);
    } catch (e) {
      setError(e);
    } finally {
      setLoading(false);
    }
  }, [base, id]);

  useEffect(() => { load(type); }, [type, load]);

  const data = activity.data;
  const picked = TYPES.find((t) => t.value === type);
  const counts = data ? { all: data.total, ...data.by_type } : {};
  const s = data?.summary;

  return (
    <div className="uact grid gap-3.5 [&_h3]:text-xs [&_h3]:tracking-[0.06em] [&_h3]:text-faint [&_h3]:uppercase">
      <div className="flex flex-wrap gap-1.5 [&_button]:inline-flex [&_button]:h-control [&_button]:items-center [&_button]:gap-[7px] [&_button]:rounded-control [&_button]:border [&_button]:border-line-strong [&_button]:bg-transparent [&_button]:px-3 [&_button]:text-ui [&_button]:text-muted [&_button]:transition-colors [&_button:hover]:bg-hover [&_button:hover]:text-fg [&_button.on]:border-line-hover [&_button.on]:bg-press [&_button.on]:text-fg [&_em]:text-caption [&_em]:text-faint [&_em]:not-italic [&_em]:tabular-nums" role="tablist" aria-label="Kind of activity">
        {TYPES.map((t) => (
          <button key={t.value} type="button" role="tab" aria-selected={type === t.value} className={type === t.value ? "on" : ""} onClick={() => setType(t.value)}>
            <Icon name={t.icon} size={14} />{t.label}<em>{(counts[t.value] ?? 0).toLocaleString()}</em>
          </button>
        ))}
      </div>

      {data ? (
        <>
          <ActivityGrid days={data.days} weeks={data.weeks} total={counts[type] ?? 0} noun={picked.noun} metric={picked.metric} />
          <div className="grid grid-cols-[repeat(auto-fit,minmax(120px,1fr))] gap-2">
            <Stat label="Last seen" value={s.last_seen ? when(s.last_seen) : "never"} />
            <Stat label="Active days" value={s.active_days} />
            <Stat label="Failed" value={s.failed} sub={`${s.error_rate}% of activity`} bad={s.error_rate >= 10} />
            <Stat label="Busiest hour" value={hourLabel(s.busiest_hour)} />
            <Stat label="Addresses" value={s.addresses} sub={s.addresses === 1 ? "one IP" : "different IPs"} />
          </div>
          {s.top_routes.length > 0 && (
            <div className="grid gap-[7px] rounded-xl border border-line-strong bg-[color-mix(in_srgb,var(--color-surface)_55%,var(--color-canvas))] px-3.5 py-3">
              <h3>Most used</h3>
              {s.top_routes.map((r) => {
                const max = s.top_routes[0].count;
                return (
                  <div key={r.route} className="grid grid-cols-[minmax(0,1.6fr)_minmax(40px,1fr)_auto] items-center gap-2.5 text-ui-sm [&_code]:truncate [&_i]:h-1.5 [&_i]:w-(--w) [&_i]:origin-left [&_i]:animate-grow [&_i]:rounded-md [&_i]:bg-[linear-gradient(90deg,var(--color-brand),color-mix(in_srgb,var(--color-brand)_40%,transparent))] [&_b]:text-muted [&_b]:tabular-nums"><code title={r.route}>{r.route}</code><i style={{ "--w": `${Math.max(6, (r.count / max) * 100)}%` }} /><b>{r.count}</b></div>
                );
              })}
            </div>
          )}
        </>
      ) : activity.error ? <p className="text-muted">{activity.error.message}</p> : <Skeleton rows={4} />}

      <h3 className="mt-1.5!">Timeline</h3>
      {error && <p className="text-muted">{error.message}</p>}
      {rows.length === 0 && !loading && !error && <p className="text-muted">Nothing here yet. Sign-ins, account changes and the calls this person makes with their token appear as they happen.</p>}
      <ol className="relative grid before:absolute before:top-1.5 before:bottom-1.5 before:left-3.5 before:w-px before:bg-line-strong [&_li]:relative [&_li]:grid [&_li]:animate-fade [&_li]:grid-cols-[30px_minmax(0,1fr)_auto_auto] [&_li]:items-center [&_li]:gap-3 [&_li]:py-2 [&_time]:text-xs [&_time]:whitespace-nowrap [&_time]:text-faint">
        {rows.map((e) => (
          <li key={e.id} className={`${e.type}${e.ok ? "" : " bad"}`}>
            <span className="z-1 grid size-[30px] place-items-center rounded-full border border-line-strong bg-surface text-muted in-[li.signin]:text-info in-[li.account]:text-warn in-[li.request]:text-brand in-[li.bad]:border-danger/45 in-[li.bad]:text-danger" aria-hidden="true"><Icon name={ICON[e.type]} size={14} /></span>
            <div className="grid min-w-0 [&_b]:truncate [&_b]:text-body [&_b]:font-medium-plus [&_b.font-mono]:text-ui-sm [&_span]:truncate [&_span]:text-xs [&_span]:text-faint">
              <b className={e.type === "request" ? "font-mono" : ""}>{e.title}</b>
              <span>{e.detail}{e.detail && e.ip ? " · " : ""}{e.ip}</span>
            </div>
            {!e.ok && <Badge tone="red">failed</Badge>}
            <time dateTime={e.at} title={new Date(e.at).toLocaleString()}>{when(e.at)}</time>
          </li>
        ))}
      </ol>
      {loading && <Skeleton rows={3} />}
      {next && !loading && <div className="flex justify-center pt-1 pb-2.5"><Button size="sm" onClick={() => load(type, next)}>Show older</Button></div>}
    </div>
  );
}

function Stat({ label, value, sub, bad }) {
  return <div className="grid gap-0.5 rounded-xl border border-line-strong bg-[color-mix(in_srgb,var(--color-surface)_55%,var(--color-canvas))] px-3 py-2.5 [&_span]:text-caption [&_span]:text-faint [&_b]:text-title [&_b]:tabular-nums [&_small]:text-caption [&_small]:text-faint [&_small.bad]:text-danger"><span>{label}</span><b><Ticker value={value} /></b>{sub && <small className={bad ? "bad" : ""}>{sub}</small>}</div>;
}
