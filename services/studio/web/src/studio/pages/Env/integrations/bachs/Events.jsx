import { useState } from "react";
import { Badge, Button, Card, CopyText, Details, EmptyState, Loading, Modal, Table, when } from "../../../../components/ui";
import { envPath, useApi } from "../../../../lib/api";

const OUTCOME_TONE = { paid: "ok", ignored: "neutral", flagged: "danger", expired: "warn", cancelled: "warn", pending: "neutral", unknown: "neutral" };

/** What Bachs has told Pawabase: every delivery that was handled, and what was done about it. */
export default function Events({ env }) {
  const events = useApi(envPath(env, "/resources/bachs_events/records"), { params: { limit: 100, sort: "-created_at" }, interval: 15000 });
  const [open, setOpen] = useState(null);
  const rows = events.data?.data || [];
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <p className="m-0 text-ui-sm text-muted">Each Bachs event is handled once. A repeat delivery is acknowledged and not listed again. Deliveries that fail the signature check are refused before this point and never appear here.</p>
        <Button size="sm" onClick={events.reload}>Refresh</Button>
      </div>
      <Card flush>
        <Loading state={events}>
          {() => rows.length === 0 ? (
            <EmptyState art="activity" icon="events" title="No deliveries yet">Once Bachs delivers an event, it is listed here with what was done about it.</EmptyState>
          ) : (
            <Table
              rows={rows}
              onRowClick={setOpen}
              columns={[
                { label: "When", render: (r) => <span className="whitespace-nowrap" title={r.created_at}>{when(r.created_at)}</span> },
                { label: "Event", render: (r) => <code>{r.type}</code> },
                { label: "Outcome", render: (r) => <Badge tone={OUTCOME_TONE[r.outcome] || "neutral"} dot>{r.outcome}</Badge> },
                { label: "Reference", render: (r) => (r.reference ? <code>{r.reference}</code> : <span className="text-faint">—</span>) },
                { label: "Event id", render: (r) => <span className="font-mono text-ui-sm text-muted">{r.event_id}</span> },
              ]}
            />
          )}
        </Loading>
      </Card>
      {open && (
        <Modal title={open.type} subtitle={open.event_id} width="lg" onClose={() => setOpen(null)} footer={<Button variant="primary" onClick={() => setOpen(null)}>Done</Button>}>
          <Details value={open.payload} />
          <CopyText text={open.event_id} label="Event id" className="font-mono text-ui-sm" />
        </Modal>
      )}
    </div>
  );
}
