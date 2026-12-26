import { Badge, Card, Loading, Table, when } from "@/shared/components/ui";
import { useApi } from "@/app/core/api";

/** A small card's empty state: one quiet line, centred, no picture. */
function Quiet({ children }) {
  return <p className="m-0 px-5 py-10 text-center text-ui text-muted">{children}</p>;
}

// Live state for this environment: its busiest channels, who is connected, and what failed lately.
export default function RealtimeHealth({ env }) {
  const channels = useApi(`/channels`, { service: "realtime", interval: 10000 });
  const connections = useApi(`/connections`, { service: "realtime", interval: 10000 });
  const activity = useApi(`/activity`, { service: "realtime", interval: 10000 });
  const mine = connections.data?.data?.length;
  const errors = activity.data?.errors || [];
  return (
    <div className="flex flex-col gap-4">
      <div className="grid grid-cols-2 gap-4 max-tablet:grid-cols-1">
        <Card icon="realtime" flush title="Busiest channels">
          <Loading state={channels}>
            {(d) => {
              const busy = [...(d.data || [])].filter((c) => c.subscribers).sort((a, b) => b.subscribers - a.subscribers).slice(0, 10);
              return busy.length ? <Table rows={busy.map((c) => ({ ...c, id: c.channel }))} columns={[
                { label: "Channel", render: (c) => <code>{c.channel}</code> }, { label: "Subscribers", key: "subscribers" }, { label: "Present", key: "presence" },
              ]} /> : <Quiet>No channel has subscribers right now.</Quiet>;
            }}
          </Loading>
        </Card>
        <Card icon="policies" flush title="Policy errors">
          {errors.length === 0 ? <Quiet>Nothing refused lately.</Quiet> : <Table rows={errors.slice(0, 10).map((e, i) => ({ ...e, id: i }))} columns={[
            { label: "Channel", render: (e) => <code>{e.channel}</code> }, { label: "Action", render: (e) => <Badge>{e.type}</Badge> }, { label: "Reason", render: (e) => <span className="text-danger text-ui-sm font-medium">{e.error}</span> },
          ]} />}
        </Card>
      </div>
      <Card icon="send" flush title="Latest deliveries">
        <Table rows={(activity.data?.deliveries || []).slice(0, 15)} empty="Nothing has been delivered recently." columns={[
          { label: "When", render: (d) => d.at ? when(d.at) : "—" }, { label: "Channel", render: (d) => <code>{d.channel}</code> }, { label: "Event", key: "event" }, { label: "Delivered", key: "delivered" },
          { label: "Dropped", render: (d) => d.dropped ? <Badge tone="yellow">{d.dropped}</Badge> : 0 }, { label: "Failed", render: (d) => d.failed ? <Badge tone="red">{d.failed}</Badge> : 0 },
        ]} />
      </Card>
    </div>
  );
}
