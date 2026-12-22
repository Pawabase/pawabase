import { useState } from "react";
import Layout, { webhooksSubnav } from "../../components/Layout";
import { Select, Button, Card, Details, Loading, Modal, PageHead, Segmented, Status, Table, useAction, when } from "../../components/ui";
import { envPath, post, useApi } from "../../lib/api";

const STATUSES = [["", "All"], ["accepted", "Accepted"], ["rejected", "Rejected"], ["failed", "Failed"]];

/** Why a call cannot be sent again, or nothing when it can. */
const noReplay = (call) => (call.status === "rejected" ? "It was refused when it arrived, so it was never verified." : call.truncated ? "Only the first 256 KB was kept." : null);

/** One call: what came (headers and body), what it started, and sending it through again. */
function CallSheet({ env, id, onClose, onReplayed }) {
  const call = useApi(envPath(env, `/inbound-calls/${id}`));
  const [run, busy] = useAction();
  const replay = async () => {
    if (await run(() => post(envPath(env, `/inbound-calls/${id}/replay`)), "Sent through again")) { onReplayed(); onClose(); }
  };
  const why = call.data ? noReplay(call.data) : null;
  return (
    <Modal wide title={call.data ? `${call.data.hook} · ${when(call.data.created_at)}` : "Call"} onClose={onClose}
      footer={<>
        {why && <span className="mr-auto text-ui-sm text-muted">{why}</span>}
        <Button onClick={onClose}>Close</Button>
        <Button variant="primary" disabled={busy || !call.data || !!why} onClick={replay}>Replay</Button>
      </>}>
      <Loading state={call}>
        {(c) => (
          <div className="flex flex-col gap-4">
            <Details value={{ status: c.status, http_status: c.http_status, error: c.error, target: c.target ? `${c.target_type}: ${c.target}` : null, result: c.result, from: c.ip, size: `${c.body_bytes} bytes${c.truncated ? " (cut at 256 KB)" : ""}`, replay_of: c.replay_of }} />
            <Details value={c.headers} />
            <pre className="m-0 max-h-[360px] overflow-auto rounded-control border border-line bg-sunken px-3.5 py-3 font-mono text-ui-sm">{pretty(c.body)}</pre>
          </div>
        )}
      </Loading>
    </Modal>
  );
}

function pretty(body) {
  if (!body) return "(empty body)";
  try { return JSON.stringify(JSON.parse(body), null, 2); } catch { return body; }
}

/** Every call to an inbound hook: accepted, refused (and why), or failed to start; open one to read it or send it through again. */
export default function InboundCalls({ env }) {
  const base = envPath(env);
  const [status, setStatus] = useState("");
  const [hook, setHook] = useState("");
  const calls = useApi(`${base}/inbound-calls`, { params: { status: status || undefined, hook: hook || undefined, limit: 200 }, interval: 5000 });
  const hooks = useApi(`${base}/inbound-hooks`);
  const [open, setOpen] = useState(null);
  const [run, busy] = useAction();
  const replay = async (id) => { if (await run(() => post(`${base}/inbound-calls/${id}/replay`), "Sent through again")) calls.reload(); };

  return (
    <Layout title="Received calls" subnav={webhooksSubnav(env, "inbound-calls")}>
      <PageHead
        title="Received"
        description="Every call to your inbound hooks. A refused call says why, so a wrong secret or a missing signature is easy to spot. A call that was let in can be sent through to its event or flow again."
      />
      <Card bleed flush
        title={<Segmented options={STATUSES} value={status} onChange={setStatus} />}
        actions={<Select value={hook} onChange={(e) => setHook(e.target.value)} style={{ width: 200 }}>
          <option value="">Every hook</option>
          {(hooks.data?.data || []).map((h) => <option key={h.slug} value={h.slug}>{h.slug}</option>)}
        </Select>}>
        <Loading state={calls} empty="No calls yet. They appear here when a service calls one of your inbound hooks.">
          {(data) => (
            <Table rows={data.data} onRowClick={(c) => setOpen(c.id)} empty="No calls match." columns={[
              { label: "Hook", render: (c) => <b>{c.hook}</b> },
              { label: "Status", render: (c) => <Status value={c.status} /> },
              { label: "HTTP", render: (c) => c.http_status },
              { label: "Reason", render: (c) => (c.error ? <span className="text-muted">{c.error}</span> : c.replay_of ? <span className="text-muted">Replay</span> : <span className="text-faint">—</span>) },
              { label: "From", render: (c) => (c.ip ? <code>{c.ip}</code> : <span className="text-faint">—</span>) },
              { label: "Received", render: (c) => when(c.created_at) },
              { label: "", render: (c) => <Button size="sm" disabled={busy || !!noReplay(c)} title={noReplay(c) || undefined} onClick={(e) => { e.stopPropagation(); replay(c.id); }}>Replay</Button> },
            ]} />
          )}
        </Loading>
      </Card>
      {open && <CallSheet env={env} id={open} onClose={() => setOpen(null)} onReplayed={() => calls.reload()} />}
    </Layout>
  );
}
