import Chart from "@/shared/components/Chart";
import { Loading, Table } from "@/shared/components/ui";
import { term, useTW } from "@/features/traffic/api";
import { useApi } from "@/app/core/api";
import { Pane } from "@/features/analytics/Pane";
import { ago, bytes, number, ShareBar } from "@/features/analytics/shared";
import { fileCall, gather, sum } from "@/features/analytics/lib/services";
import { Fact, Key, shade, Split } from "@/features/analytics/services/visuals";

const FLOW = [{ key: "down", label: "Downloaded", color: "var(--color-brand)", type: "bar" }, { key: "up", label: "Uploaded", color: shade(2), type: "bar" }];
const ADDED = [{ key: "bytes", label: "Added", color: "var(--color-brand)", type: "bar" }];

/** Files: what fills the space, which buckets are used, and what goes in and out. */
export default function Storage({ env, minutes, onFind }) {
  const held = useApi("/storage-insights", { interval: 60000 });
  const over = useTW(env, "/v1/breakdown/routes", { minutes, service: "storage_api" });
  const routes = over.data?.routes || [], times = over.data?.times || [];
  const act = (action) => gather(routes, (name) => fileCall(name)?.action === action && action)[0];
  const down = act("download"), up = act("upload");
  const moving = times.map((t, i) => ({ t, down: down?.bytes_out[i] || 0, up: up?.bytes_in[i] || 0 }));
  const used = Object.fromEntries(gather(routes, (name) => { const call = fileCall(name); return call?.action === "download" && call.bucket; }).map((b) => [b.key, sum(b.n)]));
  return (
    <Loading state={held}>
      {(d) => (
        <>
          <Pane className="md:col-span-6" bodyClass="flex flex-col gap-6 pt-5 pb-5">
            <div className="flex flex-wrap items-end justify-between gap-6">
              <Fact label="Space used" value={bytes(d.bytes)} big />
              <div className="flex flex-wrap gap-8">
                <Fact label="Files" value={`${number(d.files)}${d.complete ? "" : "+"}`} />
                <Fact label="Buckets" value={number(d.buckets.length)} />
                <Fact label="Average file" value={d.files ? bytes(d.bytes / d.files) : "–"} />
              </div>
            </div>
            {d.files > 0 ? <Split height="h-7" format={bytes} items={d.kinds.map((k) => ({ key: k.kind, label: k.kind, value: k.bytes, note: `${number(k.files)} ${k.files === 1 ? "file" : "files"}` }))} /> : <p className="m-0 text-ui text-muted">No files yet. What you upload is sorted by kind here.</p>}
            {!d.complete && <p className="m-0 text-ui-sm text-muted">Counted the first {number(d.files)} files. The rest are not in these figures.</p>}
          </Pane>
          <Pane className="md:col-span-6" title="Buckets" flush>
            <Table rows={d.buckets} search="buckets" text={(b) => b.name} empty="No buckets yet." onRowClick={(b) => onFind(term("path", `/${b.name}/`))}
              filters={[{ any: "Any access", options: [["public", "Public"], ["private", "Private"]], of: (b) => (b.public ? "public" : "private") }]}
              columns={[
                { label: "Bucket", render: (b) => <span className="font-medium">{b.name}</span>, csv: (b) => b.name },
                { label: "Access", render: (b) => (b.public ? "Public" : "Private") },
                { label: "Space", render: (b) => <ShareBar share={d.bytes ? b.bytes / d.bytes : 0}>{bytes(b.bytes)}</ShareBar>, csv: (b) => b.bytes },
                { label: "Files", align: "right", render: (b) => number(b.files), csv: (b) => b.files },
                { label: "Downloads", align: "right", render: (b) => number(used[b.name] || 0), csv: (b) => used[b.name] || 0 },
                { label: "Last added", align: "right", render: (b) => (b.last_added ? ago(b.last_added) : "–"), csv: (b) => b.last_added },
              ]} />
          </Pane>
          <Pane className="md:col-span-3" title="In and out" actions={<Key items={FLOW} />}>
            <Chart data={moving} series={FLOW} stepSeconds={over.data?.step_seconds} format={bytes} height={190} bare timeAxis empty="No files moved in this period." />
          </Pane>
          <Pane className="md:col-span-3" title="Added, last 30 days">
            <Chart data={d.added} series={ADDED} stepSeconds={86400} format={bytes} height={190} bare timeAxis empty="No files were added." />
          </Pane>
          <Pane className="md:col-span-6" title="Largest files" flush>
            <Table rows={d.largest.map((f) => ({ ...f, id: `${f.bucket}/${f.key}` }))} search="files" text={(f) => f.key} empty="No files yet."
              filters={[{ any: "Any bucket", options: d.buckets.map((b) => [b.name, b.name]), of: (f) => f.bucket }]}
              columns={[
                { label: "File", render: (f) => <span className="block max-w-[420px] truncate font-mono text-ui-sm" title={f.key}>{f.key}</span> },
                { label: "Bucket", key: "bucket" },
                { label: "Size", render: (f) => <ShareBar share={f.bytes / (d.largest[0]?.bytes || 1)}>{bytes(f.bytes)}</ShareBar> },
              ]} />
          </Pane>
        </>
      )}
    </Loading>
  );
}
