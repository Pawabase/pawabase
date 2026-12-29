import { useState } from "react";
import { Badge, Button, Code, ErrorNote, Modal, Select, Skeleton, Table, useAction, when } from "@/shared/components/ui";
import { post, useApi } from "@/app/core/api";
import { MAIN } from "@/features/functions/Files";

const DAY = 86_400_000;

/** Every deploy that is kept. An earlier one can be read, and deployed again. */
export default function Versions({ fn, edited, onRestored }) {
  const versions = useApi(`/functions/${fn.name}/versions`);
  const [open, setOpen] = useState(null);
  const [run, busy] = useAction();
  const restore = async (version) => {
    if (!confirm(`Deploy version ${version} again?${edited ? " What you typed and did not deploy is lost." : ""}`)) return;
    const live = await run(() => post(`/functions/${fn.name}/versions/${version}/restore`), `Version ${version} is deployed again`);
    if (live) { setOpen(null); versions.reload(); onRestored(live); }
  };
  return <>
    <Table
      framed
      state={versions}
      rows={versions.data?.data}
      search="versions"
      text={(v) => `${v.version} ${Object.keys(v.packages).join(" ")}`}
      filters={[{ any: "Any time", of: (v) => (Date.now() - new Date(v.at) < 7 * DAY ? "week" : "older"), options: [["week", "In the last week"], ["older", "Before that"]] }]}
      onRowClick={(v) => setOpen(v.version)}
      columns={[
        { label: "Version", sort: (v) => v.version, render: (v) => <span className="inline-flex items-center gap-2"><span className="font-medium-plus tabular-nums">{v.version}</span>{v.version === fn.version && <Badge tone="ok">Live</Badge>}{v.back_to && <span className="text-muted">from version {v.back_to}</span>}</span> },
        { label: "Deployed", sort: (v) => v.at, render: (v) => when(v.at) },
        { label: "Packages", render: (v) => <span className="block max-w-[320px] truncate text-muted">{Object.entries(v.packages).map(([name, version]) => `${name} ${version}`).join(", ") || "—"}</span> },
        { label: "Size", sort: (v) => v.size, align: "right", render: (v) => (v.size < 1000 ? `${v.size} B` : `${(v.size / 1000).toFixed(1)} KB`) },
        { label: "", key: "restore", align: "right", render: (v) => v.version !== fn.version && <span onClick={(e) => e.stopPropagation()}><Button size="sm" disabled={busy} onClick={() => restore(v.version)}>Restore</Button></span> },
      ]}
    />
    {open && <One name={fn.name} version={open} live={open === fn.version} busy={busy} onRestore={() => restore(open)} onClose={() => setOpen(null)} />}
  </>;
}

function One({ name, version, live, busy, onRestore, onClose }) {
  const got = useApi(`/functions/${name}/versions/${version}`);
  const [path, setPath] = useState(MAIN);
  const files = got.data?.files ?? {};
  const paths = Object.keys(files).sort();
  return (
    <Modal title={`Version ${version}`} subtitle={got.data && `Deployed ${when(got.data.at)}`} onClose={onClose} footer={<><Button onClick={onClose}>Close</Button>{!live && <Button variant="primary" busy={busy} disabled={busy} onClick={onRestore}>Restore</Button>}</>}>
      {got.error ? <ErrorNote error={got.error} /> : !got.data ? <Skeleton /> : <>
        {paths.length > 0 && <Select aria-label="File" value={path} onChange={(e) => setPath(e.target.value)} className="mb-3 font-mono">{[MAIN, ...paths].map((file) => <option key={file}>{file}</option>)}</Select>}
        <Code code={files[path] ?? got.data.source} />
      </>}
    </Modal>
  );
}
