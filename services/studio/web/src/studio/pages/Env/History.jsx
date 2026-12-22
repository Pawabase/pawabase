import { useState } from "react";
import Layout from "../../components/Layout";
import { tablesHref, useDataSubnav } from "../../components/DataNav";
import { Link } from "../../lib/nav";
import { Alert, Badge, Button, Card, Field, Loading, PageHead, Section, Sheet, Table, useAction, when } from "../../components/ui";
import { envPath, get, post, useApi } from "../../lib/api";

/*
 * History. Saving a table changes it straight away, so this is only a record: every change that ran, newest first, with who made it
 * and when, and a way back. Above it, the few things that still need a person (a table altered outside Pawabase, a change to look at).
 */

const label = (row) => (row.kind === "external" ? "Outside change" : row.kind === "rollback" ? "Revert" : row.status === "rolled_back" ? "Reverted" : row.status === "failed" ? "Failed" : "Done");
const tone = (row) => (row.status === "failed" ? "danger" : row.kind === "external" || row.kind === "rollback" || row.status === "rolled_back" ? "warn" : "ok");

/** A long change summary ("Create table x; Add index on a; Add index on b…") as its first step and a count of the rest; the full text stays in the tooltip. */
const brief = (text) => {
  const parts = String(text || "").split(/;\s*/).filter(Boolean);
  return parts.length > 2 ? `${parts[0]} + ${parts.length - 1} more` : parts.join("; ") || "—";
};
/** Who did it, short: an API key's long id becomes "API key". */
const who = (actor) => (!actor ? "" : /^key:/i.test(actor) ? "API key" : /^restore$/i.test(actor) ? "A restore" : actor);
/** The SQL of a migration: one fixed look, a bounded height, scrolling in both directions instead of growing the page. */
const SQL = "m-0 max-h-[240px] overflow-auto rounded-control border border-line bg-sunken px-3.5 py-3 font-mono text-xs leading-relaxed whitespace-pre text-fg";
const day = (iso) => (iso ? new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "—");

/** What needs a person, from the tables' own readings: a change per row, and a row for each table altered outside Pawabase. */
function attention(resources) {
  const rows = [];
  for (const report of resources) {
    if (report.state === "external") {
      rows.push({ id: `external:${report.resource}`, kind: "external", resource: report.resource, table: report.table, summary: report.external.map((e) => e.detail).join("; "), external: report.external, since: report.since });
    }
    for (const change of report.changes || []) {
      rows.push({ id: `pending:${report.resource}:${change.id}`, kind: change.safe ? "ready" : "review", resource: report.resource, table: report.table, summary: change.detail, changes: [change] });
    }
  }
  return rows;
}

const STATE = { ready: ["Ready to run", "info"], review: ["Needs a careful look", "warn"], external: ["Changed outside Pawabase", "warn"] };

/** Every table against its definition, the changes waiting, and the history of every change that ran. */
export default function History({ env }) {
  const { subnav } = useDataSubnav(env, "history");
  const overview = useApi(envPath(env, "/schema"), { interval: 30000 });
  const migrations = useApi(envPath(env, "/schema/migrations"));
  const [open, setOpen] = useState(null);
  const [pendingOpen, setPendingOpen] = useState(null);
  const [externalOpen, setExternalOpen] = useState(null);
  const [confirmation, setConfirmation] = useState("");
  const rows = migrations.data?.data || [];
  const waiting = attention(overview.data?.resources || []);
  const selected = rows.find((row) => row.id === open);
  // The all-table feed is intentionally read-only. Load the resource's own history for the selected entry so rollback
  // eligibility is calculated from its current table state, rather than from a stale list row.
  const resourceHistory = useApi(selected ? envPath(env, `/resources/${selected.resource}/migrations`) : null);
  const detail = resourceHistory.data?.data?.find((row) => row.id === selected?.id);
  const pendingPlan = useApi(pendingOpen ? envPath(env, `/resources/${pendingOpen.resource}/schema`) : null);
  const pendingChange = pendingPlan.data?.changes?.find((change) => change.id === pendingOpen?.changes?.[0]?.id) || pendingOpen?.changes?.[0];
  const [run, busy] = useAction();
  const reload = () => {
    migrations.reload();
    overview.reload();
    get(envPath(env, "/schema/drift"), { params: { fresh: 1 } }).catch(() => {}); // so the sidebar's dot and the notifications follow
  };
  const revert = async () => {
    if (!detail || !confirm(`Undo change #${detail.number} on ${detail.table || selected.table}?${detail.restores_definition ? " The table's columns and settings go back as they were." : ""}`)) return;
    const result = await run(() => post(envPath(env, `/resources/${selected.resource}/migrations/${detail.id}/rollback`)), "Change undone");
    if (result) { setOpen(null); reload(); resourceHistory.reload(); }
  };
  const applyPending = async () => {
    if (!pendingOpen || !pendingChange) return;
    const result = await run(
      () => post(envPath(env, `/resources/${pendingOpen.resource}/schema/apply`), { changes: [pendingChange.id], ...(!pendingChange.safe ? { confirm: confirmation } : {}) }),
      "Change applied to the table",
    );
    if (result) { setPendingOpen(null); setConfirmation(""); reload(); pendingPlan.reload(); }
  };
  const accept = async () => {
    const done = await run(() => post(envPath(env, `/resources/${externalOpen.resource}/schema/acknowledge`), { note: "" }), "Taken as the new starting point");
    if (done) { setExternalOpen(null); reload(); }
  };

  return (
    <Layout title="History" subnav={subnav}>
      <PageHead
        title="History"
        description="Every change to your tables. Saving a table changes it straight away; open a change to see what it did or to undo it."
      />
      <Loading state={overview}>
        {() => <>
          {waiting.length > 0 && (
            <Card flush title="Needs a look" icon="status" description="These are not applied by saving. Pick one to see what it does.">
              <Table
                pageSize={50}
                rows={waiting}
                onRowClick={(row) => { setConfirmation(""); row.kind === "external" ? setExternalOpen(row) : setPendingOpen(row); }}
                columns={[
                  { label: "Table", render: (row) => <Link href={`${tablesHref(env, row.table)}&tab=columns`} onClick={(event) => event.stopPropagation()}><code>{row.table}</code></Link> },
                  { label: "What changed", render: (row) => <span title={row.summary}>{brief(row.summary)}</span> },
                  { label: "State", render: (row) => <Badge tone={STATE[row.kind][1]} dot>{STATE[row.kind][0]}</Badge> },
                ]}
              />
            </Card>
          )}
        </>}
      </Loading>
      <Loading state={migrations}>
        {() => (
          <Card flush title="History" icon="clock" description={`${rows.length} ${rows.length === 1 ? "change" : "changes"} on record, newest first.`} actions={<Button size="sm" onClick={reload}>Refresh</Button>}>
            <Table
              pageSize={50}
              rows={rows}
              empty="Nothing has changed yet. Changes appear here as they are saved."
              onRowClick={(row) => setOpen(row.id)}
              columns={[
                { label: "When", render: (row) => <span className="flex flex-col whitespace-nowrap" title={row.created_at}><b className="font-medium-plus">{day(row.created_at)}</b><span className="text-ui-sm text-muted">{when(row.created_at)}</span></span> },
                { label: "Table", render: (row) => <Link href={tablesHref(env, row.table)} onClick={(event) => event.stopPropagation()}><code>{row.table}</code></Link> },
                { label: "Change", render: (row) => <span className="flex min-w-0 flex-col"><span title={row.summary || undefined}>{brief(row.summary)}</span><span className="text-ui-sm text-muted">#{row.number}</span></span> },
                { label: "By", render: (row) => <span className="text-muted">{who(row.actor) || "—"}</span> },
                { label: "Result", render: (row) => <Badge tone={tone(row)} dot>{label(row)}</Badge> },
              ]}
            />
          </Card>
        )}
      </Loading>
      {selected && <MigrationSheet row={selected} detail={detail} loading={resourceHistory.loading} busy={busy} onClose={() => setOpen(null)} onRevert={revert} />}
      {pendingOpen && <PendingMigrationSheet row={pendingOpen} change={pendingChange} loading={pendingPlan.loading} busy={busy} confirmation={confirmation} onConfirmation={setConfirmation} onClose={() => { setPendingOpen(null); setConfirmation(""); }} onApply={applyPending} />}
      {externalOpen && <ExternalSheet env={env} row={externalOpen} busy={busy} onClose={() => setExternalOpen(null)} onAccept={accept} />}
    </Layout>
  );
}

/** A table that was altered in the database itself: what changed, and the two honest answers (accept it, or go and undo it). */
function ExternalSheet({ env, row, busy, onClose, onAccept }) {
  return (
    <Sheet size="small" icon="status" title="Changed outside Pawabase" subtitle={`${row.table} · ${row.resource}`} onClose={onClose}
      footer={<>
        <Link href={`${tablesHref(env, row.table)}&tab=columns`} className="mr-auto text-ui-sm text-brand-fg">Open the table</Link>
        <Button variant="primary" disabled={busy} onClick={onAccept}>{busy ? "Saving…" : "Accept this change"}</Button>
      </>}>
      <p className="m-0 text-ui text-muted">The columns of this table changed in the database, not through Pawabase{row.since ? ` (the last migration was #${row.since.number})` : ""}.</p>
      <ul className="m-0 flex flex-col gap-1.5 pl-4 text-ui">{(row.external || []).map((item) => <li key={`${item.kind}:${item.column}`}>{item.detail}</li>)}</ul>
      <Alert tone="info">Accepting puts the change on the record and takes the table as it is now as the starting point. To undo it instead, change the table back in the database, or edit its definition.</Alert>
    </Sheet>
  );
}

function PendingMigrationSheet({ row, change, loading, busy, confirmation, onConfirmation, onClose, onApply }) {
  const requiresConfirmation = change && !change.safe;
  const ready = change && (!requiresConfirmation || confirmation === row.resource);
  return (
    <Sheet wide
      title="A change that has not run"
      subtitle={`${row.table} · ${row.resource}`}
      icon="clock"
      onClose={onClose}
      footer={<>
        <span className="min-w-0 flex-1" />
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" disabled={busy || !ready} onClick={onApply}>{busy ? "Applying…" : "Apply change"}</Button>
      </>}
    >
      {loading || !change ? <p className="m-0 text-ui-sm text-muted">Loading migration details…</p> : <>
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <Badge tone={change.safe ? "warn" : "danger"}>{change.safe ? "Ready to apply" : "Needs confirmation"}</Badge>
          <b>{change.detail}</b>
        </div>
        <p className="m-0 text-ui-sm text-muted">Applying this creates a migration record, so the schema change can be reviewed and reverted later when it is safe to do so.</p>
        {change.sql?.length > 0 && <Section icon="terminal" title="Will run" description="The SQL this change runs."><pre className={SQL}>{change.sql.join(";\n")};</pre></Section>}
        {requiresConfirmation && <Section icon="status" title="Confirm" description="This change can retire, rewrite, or rebuild existing database structures."><Field label={`Type ${row.resource} to confirm`} hint="This change can retire, rewrite, or rebuild existing database structures."><input value={confirmation} onChange={(event) => onConfirmation(event.target.value)} placeholder={row.resource} /></Field></Section>}
      </>}
    </Sheet>
  );
}

function MigrationSheet({ row, detail, loading, busy, onClose, onRevert }) {
  const migration = { ...row, ...(detail || {}) };
  return (
    <Sheet wide
      title={`Change #${migration.number}`}
      subtitle={`${migration.table} · ${migration.resource}`}
      icon="clock"
      onClose={onClose}
      footer={<>
        <span className="min-w-0 flex-1" />
        <Button onClick={onClose}>Close</Button>
        {detail?.can_roll_back && <Button variant="primary" disabled={busy} onClick={onRevert}>{busy ? "Undoing…" : "Undo this change"}</Button>}
      </>}
    >
      {loading ? <p className="m-0 text-ui-sm text-muted">Loading migration details…</p> : <>
        <div className="flex min-w-0 flex-wrap items-center gap-2"><Badge tone={tone(migration)} dot>{label(migration)}</Badge><span title={migration.summary || undefined}>{brief(migration.summary)}</span></div>
        <p className="m-0 text-ui-sm text-muted">{when(migration.created_at)}{who(migration.actor) ? ` · ${who(migration.actor)}` : ""} · from {migration.source}</p>
        {migration.error && <Alert tone="error">{migration.error}</Alert>}
        {detail && !detail.can_roll_back && detail.cannot_roll_back && <Alert tone="info">This change cannot be undone: {detail.cannot_roll_back}.</Alert>}
        {migration.up?.length > 0 && <Section icon="terminal" title="Ran"><pre className={SQL}>{migration.up.join(";\n")};</pre></Section>}
        {detail?.down?.length > 0 && <Section icon="undo" title="To undo it"><pre className={SQL}>{detail.down.join(";\n")};</pre></Section>}
        {migration.up?.length === 0 && <span className="m-0 text-ui-sm text-muted">This entry records a schema observation and did not run SQL.</span>}
      </>}
    </Sheet>
  );
}
