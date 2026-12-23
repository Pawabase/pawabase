import { useEffect, useState } from "react";
import Layout from "@/app/shell/Layout";
import { Badge, Button, buttonClass, Card, CopyText, copyToClipboard, DotSpinner, EmptyState, Field, Loading, PageHead, Section, Segmented, Sheet, Table, useAction, useToast, when } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import { DefinitionSheet } from "@/features/definitions/DefinitionSheet";
import { DockedPanel } from "@/shared/components/DockedTable";
import { KINDS, editable } from "@/app/core/kinds";
import { del, envPath, post, put, studioObjectUrl, uploadObject, useApi } from "@/app/core/api";

export default function Storage({ env }) {
  const base = envPath(env, "/buckets");
  const buckets = useApi(base);
  const [bucket, setBucket] = useState(null);
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState(null);
  // The open object lives here, beside the files like a person beside the users; `tick` makes the file list read again after a change.
  const [selected, setSelected] = useState(null);
  const [tick, setTick] = useState(0);
  const list = buckets.data?.data || [];
  // Keep the selection on the same bucket across reloads (so a saved edit shows its new settings), and fall back to the first when it is gone.
  useEffect(() => {
    const current = list.find((b) => b.name === bucket?.name);
    if (current !== bucket) setBucket(current || list.find((b) => b.name === new URLSearchParams(window.location.search).get("bucket")) || list[0] || null);
  }, [buckets.data]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!new URLSearchParams(window.location.search).has("new")) return;
    setEditing({ isNew: true, body: KINDS.buckets.blank });
    window.history.replaceState({}, "", window.location.pathname);
  }, []);
  const create = () => setEditing({ isNew: true, body: KINDS.buckets.blank });
  const selectBucket = (item) => {
    setBucket(item);
    setSelected(null);
    const url = new URL(window.location.href); url.searchParams.set("bucket", item.name);
    window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}`);
  };
  const shown = list.filter((item) => item.name.toLowerCase().includes(search.trim().toLowerCase()));
  return (
    <Layout title="Storage" full>
      <div className="storage-workspace flex h-full min-h-0 w-full flex-col [&_button:focus-visible]:outline-2 [&_button:focus-visible]:-outline-offset-2 [&_button:focus-visible]:outline-brand">
        <header className="flex shrink-0 animate-fade items-center justify-between gap-4 border-b border-line px-6 py-[18px] max-phone:flex-wrap max-phone:items-start max-phone:p-4 [&_h1]:mb-[5px] [&_h1]:text-display-sm [&_h1]:tracking-[-0.035em] [&_p]:text-xs [&_p]:leading-relaxed [&_p]:text-muted"><div><h1>Storage</h1><p>Manage buckets, browse files, and control access.</p></div><Button onClick={create}><Icon name="plus" size={15} />New bucket</Button></header>
        <div className="grid min-h-0 flex-1 grid-cols-[240px_minmax(0,1fr)] max-phone:flex max-phone:flex-col max-phone:overflow-auto">
          <aside className="flex min-h-0 flex-col border-r border-line bg-canvas max-phone:max-h-[260px] max-phone:min-h-[180px] max-phone:shrink-0 max-phone:border-r-0 max-phone:border-b" aria-label="Storage buckets">
            <div className="flex items-center justify-between border-b border-line px-4 pt-[18px] pb-3 [&_h2]:text-xs [&_h2]:font-semibold [&>span]:text-2xs [&>span]:text-faint"><h2>Buckets</h2><span>{list.length}</span></div>
            <label className="mx-3 mb-3 flex items-center gap-2 rounded-chip border border-line bg-surface px-2.5 text-faint focus-within:border-brand [&_input]:min-h-0 [&_input]:w-full [&_input]:min-w-0 [&_input]:border-0 [&_input]:bg-transparent [&_input]:px-0 [&_input]:py-2 [&_input]:text-xs [&_input]:shadow-none [&_input:focus]:ring-0"><Icon name="search" size={15} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search buckets…" aria-label="Search buckets" /></label>
            <div className="min-h-0 flex-1 overflow-auto px-2 pb-4 [&>button]:flex [&>button]:w-full [&>button]:items-center [&>button]:gap-2.5 [&>button]:rounded-chip [&>button]:px-2.5 [&>button]:py-3 [&>button]:text-left [&>button]:text-muted [&>button]:transition-colors [&>button:hover]:bg-hover [&>button.active]:bg-sunken [&>button.active]:text-fg [&>button>span]:flex [&>button>span]:min-w-0 [&>button>span]:flex-1 [&>button>span]:flex-col [&>button>span]:gap-1 [&_b]:truncate [&_b]:text-xs [&_b]:font-medium [&_small]:text-3xs [&_small]:text-faint [&>p]:p-2.5 [&>p]:text-xs [&>p]:text-muted">{buckets.loading ? <p role="status">Loading buckets…</p> : buckets.error ? <p role="alert">Could not load buckets. <button type="button" onClick={buckets.reload}>Retry</button></p> : shown.length ? shown.map((item) => <button type="button" key={item.name} aria-current={bucket?.name === item.name ? "true" : undefined} className={bucket?.name === item.name ? "active" : ""} onClick={() => selectBucket(item)}><Icon name="storage" size={17} /><span><b>{item.name}</b><small>{item.public ? "Public bucket" : "Private bucket"}</small></span><Icon name="chevronRight" size={13} /></button>) : <p>{search ? "No matching buckets." : "No buckets yet."}</p>}</div>
          </aside>
          <section className="relative min-h-0 min-w-0 max-phone:flex-1" aria-label="Bucket files">
            <div className="h-full overflow-auto max-phone:overflow-visible [&>section]:min-h-full [&>section]:rounded-none [&>section]:border-0">
            {bucket ? <Objects key={bucket.name} base={base} bucket={bucket} env={env} selected={selected} onSelect={setSelected} tick={tick} onEdit={() => setEditing({ isNew: false, body: editable(bucket) })} /> : <EmptyState art="storage" guide={!buckets.loading && !buckets.data?.data?.length} title={buckets.loading ? "Loading storage…" : buckets.data?.data?.length ? "Choose a bucket" : "Create your first bucket"} action={!buckets.loading && <Button variant="primary" onClick={create}>Create bucket</Button>}>Store images, videos, documents and any other files. Decide who can reach them, and serve them anywhere.</EmptyState>}</div>
            {bucket && selected && <div className="absolute inset-y-0 right-0 z-10 flex w-[520px] max-w-[70%] max-phone:max-w-full"><ObjectPanel key={`${bucket.name}/${selected}`} base={base} env={env} bucket={bucket} objectKey={selected} onClose={(changed) => { setSelected(null); if (changed) setTick((n) => n + 1); }} /></div>}
          </section>
        </div>
      </div>
      {editing && (
        <DefinitionSheet
          kind="buckets"
          env={env}
          editing={{ ...editing, key: editing.body.name }}
          onSave={(body) => (editing.isNew ? post(base, body) : put(`${base}/${editing.body.name}`, body))}
          onDelete={() => del(`${base}/${editing.body.name}`)}
          onClose={(result) => { setEditing(null); if (result !== undefined) buckets.reload(); }}
        />
      )}
    </Layout>
  );
}

function Objects({ base, bucket, env, selected, onSelect, tick, onEdit }) {
  const [prefix, setPrefix] = useState("");
  const objects = useApi(`${base}/${bucket.name}/objects`, { params: { prefix } });
  const [run] = useAction();
  useEffect(() => { if (tick) objects.reload(); }, [tick]); // eslint-disable-line react-hooks/exhaustive-deps
  const [uploading, setUploading] = useState(0);
  // Each file is its own task in the tray, with how much of it has gone; several files go up side by side.
  const upload = async (files) => {
    setUploading((n) => n + files.length);
    await Promise.all(files.map(async (file) => {
      await run((progress) => uploadObject(env, bucket.name, prefix + file.name, file, { onProgress: progress }), `Uploaded ${file.name}`, { label: `Uploading ${file.name}`, guard: true, progress: true });
      setUploading((n) => n - 1);
    }));
    objects.reload();
  };
  const up = () => setPrefix(prefix.split("/").slice(0, -2).join("/") + (prefix.split("/").length > 2 ? "/" : ""));
  const newFolder = async () => {
    const name = (window.prompt("Folder name") || "").trim().replace(/^\/+|\/+$/g, "");
    if (!name) return;
    if (await run(() => post(`${base}/${bucket.name}/folders`, { prefix: `${prefix}${name}` }), `Created ${name}/`)) objects.reload();
  };
  const removeFolder = async (key) => {
    const name = key.replace(/\/+$/, "");
    if (confirm(`Delete the folder ${name}/? It must be empty.`) && await run(() => del(`${base}/${bucket.name}/folders/${name}`), "Folder deleted")) objects.reload();
  };
  return (
    <Card bleed icon="buckets" flush title={<span>{bucket.name} <span className="text-faint" style={{ fontWeight: 400 }}>/{prefix}</span></span>} actions={<>
      {prefix && <Button size="sm" onClick={up}><Icon name="arrowUp" size={14} /> Up</Button>}
      <Button size="sm" onClick={newFolder}><Icon name="plus" size={14} /> New folder</Button>
      <label className={buttonClass("primary", "sm")}>{uploading ? <DotSpinner label={null} className="text-current" /> : <Icon name="upload" size={14} />} {uploading ? `Uploading ${uploading}…` : "Upload"}<input type="file" multiple hidden onChange={(e) => { const files = [...e.target.files]; e.target.value = ""; if (files.length) upload(files); }} /></label>
      <Button size="sm" onClick={onEdit}><Icon name="settings" size={14} /> Settings</Button>
    </>}>
      <Loading state={objects}>
        {(data) => (
          <Table
            rows={[...data.prefixes.map((p) => ({ key: p, folder: true })), ...data.files]}
            empty="No objects here."
            onRowClick={(o) => (o.folder ? setPrefix(o.key) : onSelect(o.key))}
            columns={[
              { label: "Name", render: (o) => (
                <span className="inline-flex items-center gap-2 min-w-0" style={{ color: "var(--color-brand)" }}>
                  <Icon name={o.folder ? "storage" : "link"} size={14} className="shrink-0" />
                  <span className="truncate min-w-0">{o.key.slice(prefix.length)}</span>
                </span>
              ) },
              { label: "Type", render: (o) => (o.folder ? "" : o.content_type) },
              { label: "Size", render: (o) => (o.folder ? "" : bytes(o.size)) },
              { label: "Modified", render: (o) => (o.folder || !o.modified ? "" : when(new Date(o.modified * 1000).toISOString())) },
              { label: "", render: (o) => o.folder && <Button size="icon-sm" variant="ghost" aria-label={`Delete folder ${o.key}`} title="Delete folder" onClick={(e) => { e.stopPropagation(); removeFolder(o.key); }}><Icon name="trash" size={14} /></Button> },
            ]}
          />
        )}
      </Loading>
    </Card>
  );
}

const DURATIONS = [
  [900, "15 minutes"],
  [3600, "1 hour"],
  [86400, "24 hours"],
  [604800, "7 days"],
  ["custom", "Custom"],
];
const UNITS = { minutes: 60, hours: 3600, days: 86400 };

function ObjectPanel({ base, env, bucket, objectKey, onClose }) {
  const details = useApi(`${base}/${bucket.name}/object`, { params: { key: objectKey } });
  const [tab, setTab] = useState("overview");
  const [changed, setChanged] = useState(false);
  const [run, busy] = useAction();
  const object = details.data;
  const name = objectKey.split("/").pop();
  const close = () => onClose(changed);
  return (
    <DockedPanel
      title={name}
      subtitle={`${bucket.name} / ${objectKey}`}
      tabs={[{ value: "overview", label: "Overview" }, { value: "sharing", label: "Sharing" }, { value: "transform", label: "Transform" }, { value: "metadata", label: "Metadata" }]}
      tab={tab}
      onTab={setTab}
      onClose={close}
    >
      <Loading state={details}>
        {() => (
          <>
            {tab === "overview" && <Overview {...{ base, env, bucket, object, run, busy, onChanged: () => { setChanged(true); details.reload(); }, onDeleted: () => onClose(true) }} />}
            {tab === "sharing" && <Sharing {...{ base, bucket, object, run }} />}
            {tab === "transform" && <Transform {...{ env, bucket, object }} />}
            {tab === "metadata" && <Metadata object={object} />}
          </>
        )}
      </Loading>
    </DockedPanel>
  );
}

function Overview({ base, env, bucket, object, run, busy, onChanged, onDeleted }) {
  const [renaming, setRenaming] = useState(null);
  const view = studioObjectUrl(env, bucket.name, object.key);
  const replace = async (file) => {
    if (await run((progress) => uploadObject(env, bucket.name, object.key, file, { onProgress: progress }), "Replaced", { label: `Replacing ${object.name}`, guard: true, progress: true })) onChanged();
  };
  const move = async () => {
    const result = await run(() => post(`${base}/${bucket.name}/object/move`, { source: object.key, target: renaming }), "Moved");
    if (result) onDeleted();
  };
  const remove = async () => {
    if (confirm(`Delete ${object.key}? Share links to it stop working.`) && await run(() => del(`${base}/${bucket.name}/objects/${object.key}`), "Deleted")) onDeleted();
  };
  return (
    <>
      <Preview url={view} object={object} />
      <Section icon="resources" title="Object">
        <dl className="kv grid grid-cols-[160px_minmax(0,_1fr)] gap-0 text-ui [&_dt]:text-muted [&_dd]:m-0 [&_dd]:min-w-0 [&_dd]:wrap-anywhere border-t border-t-line [&_dt]:p-[10px_0] [&_dt]:border-b [&_dt]:border-b-line [&_dd]:p-[10px_0] [&_dd]:border-b [&_dd]:border-b-line">
          <Row label="File name" value={object.name} />
          <Row label="Key" value={<span className="font-mono text-ui-sm">{object.key}</span>} />
          <Row label="Type" value={object.content_type} />
          <Row label="Extension" value={object.extension || "—"} />
          <Row label="Size" value={`${bytes(object.size)} (${object.size.toLocaleString()} bytes)`} />
          <Row label="Bucket" value={object.bucket} />
          <Row label="Created" value={object.created ? new Date(object.created * 1000).toLocaleString() : "Not recorded by this storage provider"} />
          <Row label="Last modified" value={object.modified ? new Date(object.modified * 1000).toLocaleString() : "—"} />
          <Row label="Visibility" value={object.visibility === "public" ? <Badge tone="green">Public</Badge> : <Badge>Restricted by policy</Badge>} />
        </dl>
      </Section>
      <Section icon="link" title="Address" description={object.visibility === "public" ? "Works directly in <img>, <video> and links." : "Readable only by requests that satisfy the bucket's read policy."}>
        <Field label="Gateway URL"><CopyText text={object.url} /></Field>
      </Section>
      <Section icon="bolt" title="Actions">
        <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ flexWrap: "wrap", gap: 8 }}>
          <a className={buttonClass("secondary", "sm")} href={studioObjectUrl(env, bucket.name, object.key, "?download=1")}>Download</a>
          <label className={buttonClass("secondary", "sm")} style={{ opacity: busy ? 0.55 : 1 }}>Replace<input type="file" hidden onChange={(e) => { const f = e.target.files[0]; e.target.value = ""; if (f) replace(f); }} /></label>
          <Button size="sm" onClick={() => setRenaming(renaming === null ? object.key : null)}>Rename or move</Button>
          <Button size="sm" variant="danger" onClick={remove}>Delete</Button>
        </div>
        {renaming !== null && (
          <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ marginTop: 12 }}>
            <input className="font-mono text-ui-sm flex-1 min-w-0" value={renaming} onChange={(e) => setRenaming(e.target.value)} />
            <Button size="sm" variant="primary" disabled={!renaming || renaming === object.key} onClick={move}>Move</Button>
          </div>
        )}
      </Section>
    </>
  );
}

function Preview({ url, object }) {
  const type = object.content_type || "";
  const asText = /^text\//.test(type) || type === "application/json";
  const [body, setBody] = useState(null);
  useEffect(() => {
    if (!asText || object.size > 512 * 1024) return undefined;
    let live = true;
    fetch(url, { credentials: "same-origin" }).then((r) => r.text()).then((t) => { if (live) setBody(t); }).catch(() => { if (live) setBody(""); });
    return () => { live = false; };
  }, [url, asText, object.size]);
  const frame = { display: "block", width: "100%", maxHeight: "50vh", borderRadius: "var(--radius-control)", background: "var(--color-sunken)" };
  let content;
  if (type.startsWith("image/") && type !== "image/svg+xml") content = <img src={url} alt={object.name} style={{ ...frame, objectFit: "contain" }} />;
  else if (type.startsWith("video/")) content = <video src={url} controls preload="metadata" style={frame} />;
  else if (type.startsWith("audio/")) content = <audio src={url} controls preload="metadata" style={{ width: "100%" }} />;
  else if (type === "application/pdf") content = <iframe title={object.name} src={url} style={{ ...frame, height: "50vh", border: 0 }} />;
  else if (asText) content = <pre style={{ ...frame, overflow: "auto", whiteSpace: "pre-wrap", margin: 0, padding: 12 }}>{object.size > 512 * 1024 ? "Too large to preview. Download it instead." : body ?? "Loading…"}</pre>;
  else content = (
    <div style={{ ...frame, padding: 28, textAlign: "center" }}>
      <Icon name="audit" size={36} />
      <p className="text-xs font-book text-muted leading-[1.45]">No preview for {type || "this type"}. Use Download.</p>
    </div>
  );
  return <Section>{content}</Section>;
}

function Row({ label, value }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </>
  );
}

function Sharing({ base, bucket, object, run }) {
  const toast = useToast();
  const copy = async (url) => {
    if (await copyToClipboard(url)) toast("Link copied");
    else toast("Could not copy. Select the link and copy it by hand.", "error");
  };
  const shares = useApi(`${base}/${bucket.name}/shares`, { params: { key: object.key } });
  const [duration, setDuration] = useState(3600);
  const [custom, setCustom] = useState({ amount: 2, unit: "hours" });
  const [permissions, setPermissions] = useState("both");
  const [fresh, setFresh] = useState(null);
  const seconds = duration === "custom" ? Math.max(1, Number(custom.amount) || 1) * UNITS[custom.unit] : duration;
  const create = async () => {
    const result = await run(() => post(`${base}/${bucket.name}/shares`, { key: object.key, expires_in: seconds, permissions }), "Link created");
    if (result) { setFresh(result); shares.reload(); }
  };
  const revoke = async (share) => {
    if (await run(() => del(`${base}/${bucket.name}/shares/${share.id}`), "Link revoked")) { if (fresh?.id === share.id) setFresh(null); shares.reload(); }
  };
  return (
    <>
      <Section icon="link" title="New temporary link" description="Anyone with the link can open this object until it expires or you revoke it. It never grants access to anything else.">
        <Field label="Expires after">
          <Segmented options={DURATIONS} value={duration} onChange={setDuration} />
        </Field>
        {duration === "custom" && (
          <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">
            <input type="number" min="1" style={{ width: 100 }} value={custom.amount} onChange={(e) => setCustom({ ...custom, amount: e.target.value })} />
            <Segmented options={Object.keys(UNITS)} value={custom.unit} onChange={(unit) => setCustom({ ...custom, unit })} />
          </div>
        )}
        <Field label="Allows">
          <Segmented options={[["both", "View and download"], ["view", "View only"], ["download", "Download only"]]} value={permissions} onChange={setPermissions} />
        </Field>
        <div><Button variant="primary" size="sm" onClick={create}>Create link</Button></div>
        {fresh && <Field label={`Expires ${new Date(fresh.expires_at).toLocaleString()}`}><CopyText text={fresh.url} /></Field>}
      </Section>
      <Section icon="link" title="Links for this object">
        <Loading state={shares}>
          {(data) => (
            <Table
              rows={data.data}
              empty="No links yet."
              columns={[
                { label: "Status", render: (s) => <Badge tone={s.status === "active" ? "green" : undefined}>{s.status}</Badge> },
                { label: "Allows", render: (s) => ({ both: "View and download", view: "View only", download: "Download only" })[s.permissions] },
                { label: "Created", render: (s) => when(s.created_at) },
                { label: "Expires", render: (s) => new Date(s.expires_at).toLocaleString() },
                { label: "Opened", key: "hits" },
                { label: "", render: (s) => s.status === "active" && (
                  <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">
                    {s.url && <Button size="sm" onClick={(e) => { e.stopPropagation(); copy(s.url); }}><Icon name="copy" /> Copy</Button>}
                    <Button size="sm" variant="danger" onClick={() => revoke(s)}>Revoke</Button>
                  </div>
                ) },
              ]}
            />
          )}
        </Loading>
      </Section>
    </>
  );
}

function Transform({ env, bucket, object }) {
  const [opts, setOpts] = useState({ width: 400, height: 400, fit: "cover", format: "webp", quality: 80, rotate: 0 });
  const cfg = object.transforms || {};
  if (!object.transformable) {
    return <Section icon="sparkle" title="Transformations"><p className="text-xs font-book text-muted leading-[1.45]">Only PNG, JPEG, WebP, GIF, AVIF and BMP images can be transformed. This object is {object.content_type}.</p></Section>;
  }
  if (cfg.enabled === false) {
    return <Section icon="sparkle" title="Transformations"><p className="text-xs font-book text-muted leading-[1.45]">Transformations are turned off for this bucket. Enable them in the bucket's settings.</p></Section>;
  }
  const query = new URLSearchParams(Object.entries(opts).filter(([, v]) => v !== "" && v !== 0 && v !== null)).toString();
  const preview = studioObjectUrl(env, bucket.name, object.key, `?${query}`);
  const gateway = `${object.url}?${query}`;
  const set = (change) => setOpts({ ...opts, ...change });
  const numeric = (name) => (e) => set({ [name]: e.target.value === "" ? "" : Number(e.target.value) });
  return (
    <>
      <Section icon="sparkle" title="Try a transformation" description="The stored original is never changed. Settings here only build a URL.">
        <div className="form-grid grid grid-cols-2 gap-[14px_16px] [&_.span]:col-span-full max-navigation:grid-cols-1">
          <Field label="Width"><input type="number" min="1" value={opts.width} onChange={numeric("width")} /></Field>
          <Field label="Height"><input type="number" min="1" value={opts.height} onChange={numeric("height")} /></Field>
          <Field label="Fit"><Segmented options={(cfg.fits || ["contain", "cover", "fill"]).map((f) => [f, f])} value={opts.fit} onChange={(fit) => set({ fit })} /></Field>
          <Field label="Format"><Segmented options={[["", "original"], ...(cfg.auto_format === false ? [] : [["auto", "auto"]]), ...(cfg.formats || ["webp", "avif", "jpeg", "png"]).map((f) => [f, f])]} value={opts.format} onChange={(format) => set({ format })} /></Field>
          <Field label="Quality"><input type="number" min="1" max="100" value={opts.quality} onChange={numeric("quality")} /></Field>
          <Field label="Rotate"><Segmented options={[[0, "0°"], [90, "90°"], [180, "180°"], [270, "270°"]]} value={opts.rotate} onChange={(rotate) => set({ rotate })} /></Field>
        </div>
      </Section>
      <Section icon="eye" title="Result">
        <img src={preview} alt="Transformed preview" style={{ maxWidth: "100%", maxHeight: "40vh", borderRadius: "var(--radius-control)", background: "var(--color-sunken)" }} />
        <Field label="URL"><CopyText text={gateway} /></Field>
      </Section>
    </>
  );
}

function Metadata({ object }) {
  const rows = {
    bucket: object.bucket,
    key: object.key,
    content_type: object.content_type,
    declared_type: object.declared_type || null,
    size: object.size,
    etag: object.etag || null,
    modified: object.modified ? new Date(object.modified * 1000).toISOString() : null,
    provider: object.provider,
    visibility: object.visibility,
    url: object.url,
    active_share_links: object.shares,
  };
  return (
    <Section icon="database" title="Metadata" description="What the storage provider and the platform know about this object.">
      <Table rows={Object.entries(rows).map(([k, v]) => ({ k, v: v === null ? "—" : String(v) }))} columns={[{ label: "Field", key: "k" }, { label: "Value", render: (r) => <span className="font-mono text-ui-sm" style={{ wordBreak: "break-all" }}>{r.v}</span> }]} />
    </Section>
  );
}

function bytes(n) {
  if (n == null) return "—";
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
  return `${n.toFixed(i ? 1 : 0)} ${units[i]}`;
}
