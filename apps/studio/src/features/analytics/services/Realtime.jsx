import { useMemo } from "react";
import Chart from "@/shared/components/Chart";
import { Loading, Table } from "@/shared/components/ui";
import { useTW } from "@/features/traffic/api";
import { useApi } from "@/app/core/api";
import { Pane } from "@/features/analytics/Pane";
import { ago, number } from "@/features/analytics/shared";
import { Fact, Key, Ranked, shade } from "@/features/analytics/services/visuals";

const OPEN = [{ key: "avg", label: "Connected", color: "var(--color-brand)", type: "area" }];
const SENT = [{ key: "delivered", label: "Delivered", color: "var(--color-brand)", type: "bar" }, { key: "dropped", label: "Not delivered", color: "var(--color-danger)", type: "bar" }, { key: "denied", label: "Refused", color: shade(3), type: "bar" }];
const LIVE = { service: "realtime", interval: 10000 };
const total = (data, name) => data.reduce((n, p) => n + (p[name] || 0), 0);
const second = (at) => new Date(typeof at === "number" ? at * 1000 : at).toISOString();

/** Several of realtime's numbers over time as one series, one point per moment. */
function useNumbers(env, minutes, names) {
  const [a, b, c, d] = names.map((name) => useTW(env, "/v1/metrics", { minutes, name: `realtime_${name}` })); // eslint-disable-line react-hooks/rules-of-hooks -- always the same four
  return useMemo(() => {
    const at = new Map();
    [a, b, c, d].forEach((state, i) => (state.data?.lines[0]?.points || []).forEach((p) => at.set(p.t, { ...(at.get(p.t) || { t: p.t }), [names[i]]: p.sum })));
    return [...at.values()].map((p) => ({ ...p, dropped: (p.dropped || 0) + (p.failed || 0) })).sort((x, y) => (x.t < y.t ? -1 : 1));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [a.data, b.data, c.data, d.data]);
}

/** *points* over the whole window in at most 60 stretches. A stretch keeps its highest ``avg`` and adds the counts up; one nothing was noted in is a gap. */
function whole(points, minutes, step, names) {
  if (!points.length || !step) return { data: points, step };
  const wide = step * Math.ceil((minutes * 60) / step / 60);
  const last = Math.floor(Date.now() / 1000 / wide), first = last - Math.floor((minutes * 60) / wide);
  const data = Array.from({ length: last - first + 1 }, (_, i) => ({ t: new Date((first + i) * wide * 1000).toISOString() }));
  for (const point of points) {
    const at = data[Math.floor(new Date(point.t) / 1000 / wide) - first];
    if (at) for (const name of names) at[name] = name === "avg" ? Math.max(at.avg || 0, point.avg) : (at[name] || 0) + (point[name] || 0);
  }
  return { data, step: wide };
}

/** Realtime: who is connected this second, what is being said, and whether it arrives. */
export default function Realtime({ env, minutes }) {
  const now = useApi("/summary", LIVE);
  const channels = useApi("/channels", LIVE);
  const people = useApi("/connections", LIVE);
  const activity = useApi("/activity", LIVE);
  const open = useTW(env, "/v1/metrics", { minutes, name: "realtime_connections" });
  const sent = useNumbers(env, minutes, ["delivered", "dropped", "failed", "denied"]);
  const points = open.data?.lines[0]?.points || [];
  const step = open.data?.step_seconds;
  const line = whole(points, minutes, step, ["avg"]), messages = whole(sent, minutes, step, ["delivered", "dropped", "denied"]);
  const delivered = total(sent, "delivered"), lost = total(sent, "dropped");
  const busy = (channels.data?.data || []).filter((c) => c.subscribers).sort((x, y) => y.subscribers - x.subscribers).slice(0, 8);
  const inUse = (channels.data?.data || []).filter((c) => c.subscribers).length; // the summary adds up processes, and two may hold the same channel
  const connected = people.data?.data || [];
  const signed = connected.filter((c) => c.user_id).length;
  const problems = [...(activity.data?.errors || [])].reverse();
  return (
    <Loading state={now}>
      {(d) => (
        <>
          <Pane className="md:col-span-6" bodyClass="grid gap-6 pt-5 pb-5 md:grid-cols-[minmax(0,1.3fr)_repeat(3,minmax(0,1fr))]">
            <Fact label="Connected now" count={d.connections} big note={signed ? `${number(signed)} signed in` : undefined} />
            <Fact label="Channels in use" count={inUse} />
            <Fact label="Subscriptions" count={d.subscriptions} />
            <Fact label="Live queries" count={d.live_queries} />
          </Pane>
          <Pane className="md:col-span-6" title="Connections over time" description={points.length ? `At most ${number(Math.max(...points.map((p) => p.max)))} at once` : undefined}>
            <Chart data={line.data} series={OPEN} stepSeconds={line.step} height={200} empty={points.length ? "Nobody was connected in this period." : "Noted twice a minute. The first point appears soon."} />
          </Pane>
          <Pane className="md:col-span-4" title="Messages" actions={<Key items={SENT} />}>
            <Chart data={messages.data} series={SENT} stepSeconds={messages.step} height={230} bare timeAxis empty="No messages in this period." />
          </Pane>
          <Pane className="md:col-span-2" title="Did they arrive?" bodyClass="flex flex-col gap-5">
            <Fact label="Delivered" count={delivered} note={delivered + lost ? `${((delivered / (delivered + lost)) * 100).toFixed(1)}% arrived` : undefined} />
            <Fact label="Not delivered" count={lost} note="the connection was too slow or gone" />
            <Fact label="Refused by a policy" count={total(sent, "denied")} />
          </Pane>
          <Pane className="md:col-span-3" title="Busiest channels">
            <Ranked empty="No channel has anyone in it right now." items={busy.map((c) => ({ key: c.channel, label: c.channel, mono: true, value: c.subscribers, note: c.presence ? `${number(c.presence)} present` : undefined }))} />
          </Pane>
          <Pane className="md:col-span-3" title="Errors lately">
            {problems.length ? <Ranked tone="danger" items={Object.values(problems.reduce((all, p) => { const key = `${p.channel} ${p.error}`; all[key] = { key, label: `${p.channel}: ${p.error}`, value: (all[key]?.value || 0) + 1 }; return all; }, {})).sort((x, y) => y.value - x.value).slice(0, 8)} /> : <p className="m-0 py-6 text-center text-ui text-muted">No errors.</p>}
          </Pane>
          <Pane className="md:col-span-6" title="Who is connected" flush>
            <Table rows={connected} search="connections" text={(c) => `${c.user_id || ""} ${c.ip || ""} ${(c.channels || []).join(" ")}`} empty="Nobody is connected right now."
              filters={[{ any: "Anyone", options: [["user", "Signed in"], ["guest", "Not signed in"]], of: (c) => (c.user_id ? "user" : "guest") }]}
              columns={[
                { label: "Person", render: (c) => (c.user_id ? <span className="font-mono text-ui-sm">{c.user_id}</span> : <span className="text-muted">Not signed in</span>) },
                { label: "Channels", render: (c) => <span className="block max-w-[300px] truncate font-mono text-ui-sm">{(c.channels || []).join(", ") || "–"}</span> },
                { label: "Address", render: (c) => c.ip || "–" },
                { label: "Messages sent", align: "right", render: (c) => number(c.received || 0) },
                { label: "Connected", align: "right", render: (c) => (c.connected_at ? ago(second(c.connected_at)) : "–") },
              ]} />
          </Pane>
        </>
      )}
    </Loading>
  );
}
