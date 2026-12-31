import { every } from "@/app/core/reads";
import { cloudOnly, WHY } from "@/shared/components/CloudOnly";
import { useCallback, useEffect, useState } from "react";
import { fn } from "@/app/cloud/pawabase";
import Layout from "@/app/shell/Layout";
import GoBack from "@/features/backups/GoBack";
import { Alert, Badge, Button, Loading, Modal, PageHead, Table, useAction, when, EmptyState } from "@/shared/components/ui";

/*
 * Backups. The project's server makes them, of its database and files, and Pawabase Cloud keeps them for you: if the project's server is lost, they are
 * not. Above them, going back to a moment (GoBack). The rest is one list. Back up now starts one in the background; Restore puts one back (a backup of today's data is taken first).
 */

const size = (bytes) => (bytes > 1073741824 ? `${(bytes / 1073741824).toFixed(1)} GB` : bytes > 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);
const KIND = { manual: "By hand", scheduled: "Automatic", "before-restore": "Before a restore" };
const STATUS = { running: ["Running", "info"], complete: ["Complete", "green"], failed: ["Failed", "red"] };

function ConfirmRestore({ row, onClose, onDone, project }) {
  const [run, busy] = useAction();
  return (
    <Modal
      title="Restore this backup?"
      onClose={onClose}
      footer={<><Button onClick={onClose} disabled={busy}>Cancel</Button><Button variant="danger" disabled={busy} onClick={async () => { if (await run(() => fn("backups.restore", { project, backup: row.id }), "Restored")) onDone(); }}>Restore</Button></>}
    >
      <Alert tone="warn">
        This project's database and files go back to how they were on <b>{when(row.created_at)}</b>. Changes made since are replaced, and the project is away for a few seconds. A backup of the data as it is now is taken first, so you can undo this.
      </Alert>
    </Modal>
  );
}

function Backups({ env }) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const [dialog, setDialog] = useState(null);
  const [run, busy] = useAction();
  const load = useCallback(async () => {
    try {
      setState({ data: await fn("backups.list", { project: env }), error: null, loading: false });
    } catch (error) {
      setState((now) => ({ ...now, error, loading: false }));
    }
  }, [env]);
  useEffect(() => { load(); }, [load]);
  const running = state.data?.backups.some((b) => b.status === "running");
  useEffect(() => {
    if (!running) return undefined;
    return every(3000, load);
  }, [running, load]);

  const rows = state.data?.backups || [];
  const last = rows.find((b) => b.status === "complete");
  return (
    <Layout title="Backups">
      <PageHead
        title="Backups"
        description={[last && `Last backup ${when(last.created_at)}, ${size(last.size_bytes)}.`, state.data?.keep.days ? `One a day, kept ${state.data.keep.days} days.` : null].filter(Boolean).join(" ") || "Copies of this project's database and files, kept apart from its server."}
        actions={<Button variant="primary" disabled={busy || running} onClick={async () => { if (await run(() => fn("backups.take", { project: env }), "Backup started")) load(); }}>Back up now</Button>}
      />
      <Loading state={state}>
        {() => (
        <div className="flex flex-col gap-5">
        <GoBack project={env} />
            <Table
              framed
              rows={rows}
              search="backups"
              text={(b) => `${when(b.created_at)} ${KIND[b.kind] || b.kind} ${b.error || ""}`}
              filters={[{ any: "Any status", of: (b) => b.status, options: Object.entries(STATUS).map(([value, [label]]) => [value, label]) }, { any: "Any kind", of: (b) => b.kind, options: Object.entries(KIND) }]}
              empty={<EmptyState title="No backups yet">Back up now to make the first.</EmptyState>}
              columns={[
                { label: "Taken", render: (b) => when(b.created_at) },
                { label: "How", render: (b) => KIND[b.kind] || b.kind },
                { label: "Status", render: (b) => <Badge tone={STATUS[b.status]?.[1]}>{STATUS[b.status]?.[0] || b.status}</Badge> },
                { label: "Size", render: (b) => (b.status === "complete" ? size(b.size_bytes) : "") },
                { label: "Kept in", render: (b) => (b.status === "complete" ? (b.stored_in === "bucket" ? "Cloud storage" : "Cloud") : (b.error ? <span className="text-muted" title={b.error}>{b.error.slice(0, 60)}</span> : "")) },
                { label: "", align: "right", render: (b) => (
                  <span className="flex justify-end gap-2">
                    {b.status === "complete" && <Button size="sm" onClick={() => setDialog({ restore: b })}>Restore</Button>}
                    {b.status !== "running" && <Button size="sm" disabled={busy} onClick={async () => { if (await run(() => fn("backups.delete", { project: env, backup: b.id }), "Deleted")) load(); }}>Delete</Button>}
                  </span>
                ) },
              ]}
            />
        </div>
        )}
      </Loading>
      {dialog?.restore && <ConfirmRestore project={env} row={dialog.restore} onClose={() => setDialog(null)} onDone={() => { setDialog(null); load(); }} />}
    </Layout>
  );
}

export default cloudOnly(Backups, { title: "Backups", why: WHY.backups });
