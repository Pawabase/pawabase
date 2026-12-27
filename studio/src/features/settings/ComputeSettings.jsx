import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Button, Card, Loading, Modal, Select, Table, useAction, when } from "@/shared/components/ui";
import { DotProgress } from "@/shared/ui/loader";
import { fn, who } from "@/app/cloud/pawabase";
import { every } from "@/app/core/reads";
import { isManager } from "@/shared/lib/format";
import { monthly, money } from "@/shared/lib/money";

// Settings → Compute (Cloud): the server this project runs on, moving to another size or a bigger disk, and from SQLite to Postgres. The page asks
// Cloud and not the project, so it goes on while the project restarts.

export const DATABASES = { sqlite: "SQLite", postgres: "Postgres" };
export const memory = (gb) => (gb >= 1000 ? `${gb / 1000} TB` : `${gb} GB`);
export const price = (hour) => `${money(monthly(hour))} a month`;

/** Why *size* cannot be chosen now, or null: the server's reason first, then that it is the one in use. */
export const blocked = (size, current) => (size.code === current ? "Current" : size.on_request ? "On request" : size.why_not || null);

function Fact({ label, children }) {
  return (
    <div className="flex min-h-11 items-center justify-between gap-6 border-line py-1.5 text-body [&+&]:border-t">
      <span className="flex-none text-muted">{label}</span>
      <div className="flex min-w-0 items-center justify-end gap-2.5 text-right tabular-nums">{children}</div>
    </div>
  );
}

function Problems({ rows, more }) {
  if (!rows?.length) return null;
  return (
    <ul className="m-0 flex list-none flex-col gap-1 p-0 text-ui-sm">
      {rows.map((p) => <li key={`${p.table}.${p.column}`}><b className="font-medium">{p.table}.{p.column}</b>: {p.problem}</li>)}
      {more > 0 && <li>and {more} more</li>}
    </ul>
  );
}

/** What is happening to the server now, or how the last change ended. */
function Change({ change }) {
  if (!change) return null;
  const move = change.kind === "postgres";
  if (change.state === "running") {
    return (
      <Alert tone="info">
        <div className="flex flex-col gap-2">
          <span><b className="font-medium">{move ? "Moving to Postgres" : "Changing compute"}</b>: {change.step}</span>
          <DotProgress active className="w-full" />
        </div>
      </Alert>
    );
  }
  if (change.state === "failed") {
    return <Alert tone="warn"><div className="flex flex-col gap-2"><span>{change.error}</span><Problems rows={change.problems} more={change.more} /></div></Alert>;
  }
  if (!move) return null;
  return (
    <Alert tone="info">
      Moved to Postgres {when(change.finished_at)}: {Number(change.rows || 0).toLocaleString()} rows, {change.away} seconds away.
      {change.left?.length > 0 && <> Not moved: {change.left.join("; ")}.</>}
      {change.files_until && <> The SQLite files are deleted on {new Date(change.files_until).toLocaleDateString()}.</>}
    </Alert>
  );
}

function ConfirmResize({ now, size, disk, onClose, onSubmit, busy }) {
  const room = disk || size?.disk || now.disk;
  const next = (size || now.size).hour + room.hour;
  return (
    <Modal title={size ? `Move to ${size.name}?` : `Grow the disk to ${memory(disk.gb)}?`} onClose={onClose}
      footer={<><Button onClick={onClose} disabled={busy}>Cancel</Button><Button variant="primary" disabled={busy} onClick={onSubmit}>{size ? "Change compute" : "Grow disk"}</Button></>}>
      <div className="flex flex-col">
        {size && <Fact label="Size">{now.size.name} → {size.name}</Fact>}
        {size && <Fact label="Memory">{memory(now.size.memory_gb)} → {memory(size.memory_gb)}</Fact>}
        {room.gb !== now.disk.gb && <Fact label="Disk">{memory(now.disk.gb)} → {memory(room.gb)}</Fact>}
        <Fact label="Price">{money(monthly(now.size.hour + now.disk.hour))} → {price(next)}</Fact>
      </div>
      <p className="m-0 text-muted">{size ? "Your project restarts and is away for a minute or two. Its address and data stay the same." : "Your project keeps running. A disk can't be made smaller later."}</p>
    </Modal>
  );
}

/** Moving to Postgres: compute first when the server is too small, then a look at the data, then the move. */
function MoveToPostgres({ slug, now, onClose, onUpgrade, onMoving }) {
  const needs = now.postgres.needs_size;
  const [found, setFound] = useState(null);
  const [run, busy] = useAction();
  useEffect(() => {
    if (needs) return undefined;
    let here = true;
    fn("server.postgres.check", { project: slug }).then((answer) => here && setFound(answer), (error) => here && setFound({ ok: false, problem: error.message, problems: [], left: [] }));
    return () => { here = false; };
  }, [slug, needs]);

  if (needs) {
    return (
      <Modal title="Upgrade compute first" onClose={onClose}
        footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" onClick={() => onUpgrade(needs.code)}>Upgrade to {needs.name}</Button></>}>
        <p className="m-0 text-muted">Postgres needs {memory(now.postgres.min_memory_gb)} of memory and this project has {memory(now.size.memory_gb)}. {needs.name} has {memory(needs.memory_gb)}, for {price(needs.hour)}.</p>
      </Modal>
    );
  }
  return (
    <Modal title="Move to Postgres?" onClose={onClose}
      footer={<><Button onClick={onClose} disabled={busy}>Cancel</Button><Button variant="primary" disabled={busy || !found?.ok} onClick={async () => { if (await run(() => fn("server.postgres.move", { project: slug }))) onMoving(); }}>Move to Postgres</Button></>}>
      <p className="m-0 text-muted">Your project is away while its data is copied: about a minute for a small one. Its address, keys, users and files stay the same. If anything fails it stays on SQLite.</p>
      {!found && <div className="flex flex-col gap-2 text-ui text-muted">Checking your data<DotProgress active className="w-full" /></div>}
      {found && !found.ok && <Alert tone="warn"><div className="flex flex-col gap-2"><span>{found.problem || "Postgres would refuse these values. Correct them, then try again."}</span><Problems rows={found.problems} more={found.more} /></div></Alert>}
      {found?.ok && found.update_first && <p className="m-0 text-muted">Your project is updated first.</p>}
      {found?.left?.length > 0 && <Alert tone="info">These stay behind: {found.left.join("; ")}.</Alert>}
    </Modal>
  );
}

/** The small sizes share their processors, so a number would promise too much. */
const cpuText = (size) => (size.shared_cpu ? "Shared" : `${size.vcpus} vCPU`);

export default function ComputeSettings({ slug }) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const [dialog, setDialog] = useState(null);
  const [run, busy] = useAction();
  const moving = useRef(false);
  const load = useCallback(async () => {
    try {
      const data = await fn("server.overview", { project: slug });
      setState({ data, error: null, loading: false });
      const change = data.change;
      if (moving.current && change?.kind === "postgres" && change.state === "done") window.location.reload(); // Studio opens again, knowing the new database
      moving.current = change?.kind === "postgres" && change.state === "running";
    } catch (error) { setState((was) => ({ ...was, error: was.data ? null : error, loading: false })); }
  }, [slug]);
  useEffect(() => { load(); }, [load]);
  const running = state.data?.change?.state === "running";
  useEffect(() => (running ? every(4000, load) : undefined), [running, load]);

  const resize = async (input) => { if (await run(() => fn("server.resize", { project: slug, ...input }))) { setDialog(null); load(); } };
  return (
    <Loading state={state}>
      {() => {
        const now = state.data;
        if (!now?.managed) return <Alert tone="info">This project's server is not managed here.</Alert>;
        const manager = isManager(who()?.role) && !running;
        const pick = (code) => setDialog({ size: now.sizes.find((s) => s.code === code) });
        const families = Object.fromEntries(now.families.map((f) => [f.code, f.name]));
        return (
          <div className="mx-auto flex w-full max-w-[860px] flex-col gap-5">
            <Change change={now.change} />
            <Card title="This project">
              <Fact label="Size">{now.size.name}</Fact>
              <Fact label="CPU">{cpuText(now.size)}</Fact>
              <Fact label="Memory">{memory(now.size.memory_gb)}</Fact>
              <Fact label="Disk">
                {manager && now.state === "active" && now.disks.length > 1 ? (
                  <Select aria-label="Disk" value={now.disk.gb} onChange={(e) => setDialog({ disk: now.disks.find((d) => d.gb === Number(e.target.value)) })}>
                    {now.disks.map((d) => <option key={d.gb} value={d.gb}>{memory(d.gb)}</option>)}
                  </Select>
                ) : memory(now.disk.gb)}
              </Fact>
              <Fact label="Database">
                {DATABASES[now.database]}
                {manager && now.postgres?.ready && <Button size="sm" onClick={() => setDialog({ move: true })}>Move to Postgres</Button>}
              </Fact>
              <Fact label="Price">{price(now.size.hour + now.disk.hour)}</Fact>
            </Card>
            <Table
              framed rows={now.sizes.map((s) => ({ ...s, id: s.code }))} search="sizes" text={(s) => `${s.name} ${cpuText(s)} ${s.memory_gb} GB`}
              filters={[{ any: "Any kind", of: (s) => s.family, options: Object.entries(families) }, { any: "Any memory", of: (s) => (s.memory_gb <= 4 ? "small" : s.memory_gb <= 16 ? "medium" : "large"), options: [["small", "Up to 4 GB"], ["medium", "8 to 16 GB"], ["large", "Over 16 GB"]] }]}
              columns={[
                { label: "Size", key: "name", render: (s) => <span className="font-medium">{s.name}</span> },
                { label: "CPU", key: "vcpus", render: cpuText },
                { label: "Memory", key: "memory_gb", render: (s) => memory(s.memory_gb) },
                { label: "A month", key: "hour", align: "right", render: (s) => money(monthly(s.hour)) },
                { label: "", align: "right", render: (s) => (blocked(s, now.size.code)
                  ? <span className="text-ui-sm text-muted">{blocked(s, now.size.code)}</span>
                  : <Button size="sm" disabled={!manager} onClick={() => pick(s.code)}>Choose</Button>) },
              ]}
            />
            {now.sizes.some((s) => s.shared_cpu) && <p className="m-0 text-ui-sm text-muted">Shared CPU speeds up for short bursts. For steady heavy work, pick a size with its own CPU.</p>}
            {dialog?.move && <MoveToPostgres slug={slug} now={now} onClose={() => setDialog(null)} onUpgrade={pick} onMoving={() => { setDialog(null); load(); }} />}
            {(dialog?.size || dialog?.disk) && <ConfirmResize now={now} size={dialog.size} disk={dialog.disk} busy={busy} onClose={() => setDialog(null)} onSubmit={() => resize(dialog.size ? { size: dialog.size.code } : { disk_gb: dialog.disk.gb })} />}
          </div>
        );
      }}
    </Loading>
  );
}
