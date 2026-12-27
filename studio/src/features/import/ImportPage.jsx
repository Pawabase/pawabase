// Import: bring a Supabase or Appwrite project into this environment. Reading a project plans the move and changes
// nothing; starting it takes a backup, deploys the generated code, then copies people, rows, files and sign-in secrets.
import { useState } from "react";
import Layout from "@/app/shell/Layout";
import { ProviderLogo } from "@/shared/components/ProviderLogo";
import { Alert, Button, Card, Choices, Code, EmptyState, Field, Figure, Figures, Loading, PageHead, PasswordField, Sheet, Status, Switch, Table, useAction, when } from "@/shared/components/ui";
import { del, envPath, post, useApi } from "@/app/core/api";

const SOURCES = {
  supabase: {
    label: "Supabase",
    hint: "Tables, row level security, auth users, storage and auth settings.",
    fields: [
      ["database_url", "Database connection string", "Project settings → Database → Connection string (session mode). Needs the postgres user.", true, "postgresql://postgres:…@db.<ref>.supabase.co:5432/postgres"],
      ["project_url", "Project URL", "Needed to copy files.", false, "https://<ref>.supabase.co"],
      ["service_role_key", "Service role key", "Needed to copy files. Project settings → API.", false, "", true],
      ["access_token", "Personal access token", "Optional: reads sign-in settings and provider secrets from the Management API.", false, "sbp_…", true],
    ],
  },
  appwrite: {
    label: "Appwrite",
    hint: "Databases, permissions, users, teams, buckets and files.",
    fields: [
      ["endpoint", "API endpoint", "", true, "https://cloud.appwrite.io/v1"],
      ["project_id", "Project ID", "", true, ""],
      ["api_key", "API key", "Give it read access to databases, users, teams and storage.", true, "", true],
    ],
  },
};

const PARTS = [
  ["definitions", "Tables, rules and buckets", "Deployed as code you can read below."],
  ["users", "Users and teams", "Passwords keep working; old formats are upgraded at the next sign-in."],
  ["data", "Rows", "Copied in batches; a row already here is left alone."],
  ["files", "Files", "Copied into the matching buckets."],
  ["settings", "Sign-in secrets", "OAuth client secrets, kept as environment secrets."],
];

const STATE_LABEL = { ready: "planned", queued: "queued", running: "running", done: "completed", failed: "failed", cancelled: "cancelled" };

export default function Import({ env }) {
  const base = envPath(env, "/imports");
  const list = useApi(base, { interval: 4000 });
  const [creating, setCreating] = useState(false);
  const [open, setOpen] = useState(null);
  const start = <Button variant="primary" onClick={() => setCreating(true)}>New import</Button>;
  return (
    <Layout title="Import">
      <PageHead title="Import" description="Bring a Supabase or Appwrite project into this environment: tables, access rules, users, files and sign-in settings." actions={start} />
            <Table
              framed
              state={list}
              rows={list.data?.imports}
              search="imports"
              filters={[
                { any: "Any source", of: (r) => r.source, options: Object.entries(SOURCES).map(([value, source]) => [value, source.label]) },
                { any: "Any state", of: (r) => r.state, options: Object.entries(STATE_LABEL).map(([value, label]) => [value, label[0].toUpperCase() + label.slice(1)]) },
              ]}
              empty={<EmptyState title="No imports yet" action={<Button onClick={() => setCreating(true)}>New import</Button>}>You see the full plan before a single row is copied.</EmptyState>}
              onRowClick={(r) => setOpen(r.id)}
              columns={[
                { label: "From", render: (r) => <span className="flex items-center gap-2"><b>{SOURCES[r.source]?.label || r.source}</b><span className="text-muted">{r.project}</span></span> },
                { label: "State", render: (r) => <Status value={STATE_LABEL[r.state] || r.state} /> },
                { label: "Holds", render: (r) => <span className="text-muted">{count(r.summary.tables, "table")}, {count(r.summary.users, "user")}, {count(r.summary.files, "file")}</span> },
                { label: "Created", render: (r) => when(r.created_at) },
                { label: "", render: (r) => <Button size="sm" onClick={() => setOpen(r.id)}>Open</Button> },
              ]}
            />
      {creating && <NewImport base={base} onClose={() => setCreating(false)} onCreated={(run) => { setCreating(false); list.reload(); setOpen(run.id); }} />}
      {open && <ImportRun base={base} id={open} onClose={() => { setOpen(null); list.reload(); }} />}
    </Layout>
  );
}

function count(n, word) {
  return `${(n || 0).toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
}

function NewImport({ base, onClose, onCreated }) {
  const [source, setSource] = useState("supabase");
  const [values, setValues] = useState({});
  const [run, busy] = useAction();
  const spec = SOURCES[source];
  const ready = spec.fields.every(([name, , , required]) => !required || (values[name] || "").trim());
  const read = async () => {
    const credentials = Object.fromEntries(spec.fields.map(([name]) => [name, (values[name] || "").trim()]).filter(([, v]) => v));
    if (source === "supabase" && values.schemas) credentials.schemas = values.schemas.split(",").map((s) => s.trim()).filter(Boolean);
    const created = await run(() => post(base, { source, credentials }), null, { label: `Reading the ${spec.label} project` });
    if (created && created !== true) onCreated(created);
  };
  return (
    <Sheet title="New import" subtitle="Nothing changes here until you start the move." onClose={onClose}
      footer={<Button variant="primary" disabled={!ready || busy} onClick={read}>{busy ? "Reading…" : "Read project"}</Button>}>
      <div className="flex flex-col gap-6 pt-1 pb-4">
        <Choices label="Source" value={source} onChange={(v) => { setSource(v); setValues({}); }}
          options={Object.entries(SOURCES).map(([key, s]) => [key, <span key={key} className="flex items-center gap-3">{key === "supabase" && <ProviderLogo name="supabase" size={18} />}<span className="flex flex-col"><b>{s.label}</b><span className="text-ui-sm text-muted">{s.hint}</span></span></span>])} />
        {spec.fields.map(([name, label, hint, required, placeholder, secret]) => (
          <Field key={`${source}-${name}`} label={required ? label : `${label} (optional)`} hint={hint}>
            {secret
              ? <PasswordField value={values[name] || ""} placeholder={placeholder} autoComplete="off" onChange={(e) => setValues({ ...values, [name]: e.target.value })} />
              : <input value={values[name] || ""} placeholder={placeholder} autoComplete="off" spellCheck={false} onChange={(e) => setValues({ ...values, [name]: e.target.value })} />}
          </Field>
        ))}
        {source === "supabase" && (
          <Field label="Schemas (optional)" hint="Comma separated. Default: public.">
            <input value={values.schemas || ""} placeholder="public" onChange={(e) => setValues({ ...values, schemas: e.target.value })} />
          </Field>
        )}
        <p className="m-0 text-ui-sm text-muted">Keys are stored encrypted for this move only and erased when it completes.</p>
      </div>
    </Sheet>
  );
}

function ImportRun({ base, id, onClose }) {
  const state = useApi(`${base}/${id}`, { interval: 2500 });
  const [tab, setTab] = useState("overview");
  const r = state.data;
  const title = r ? `${SOURCES[r.source]?.label || r.source}: ${r.project}` : "Import";
  return (
    <Sheet wide title={title} onClose={onClose} tab={tab} onTab={setTab}
      tabs={[{ value: "overview", label: "Overview" }, { value: "tables", label: "Tables", count: r?.tables?.length }, { value: "code", label: "Code", count: r ? Object.keys(r.files || {}).length : null }, { value: "review", label: "To review", count: r?.findings?.filter((f) => f.level !== "info").length }]}>
      <Loading state={state}>
        {() => (
          <div className="flex flex-col gap-6 pt-1 pb-6">
            {tab === "overview" && <Overview base={base} run={r} reload={state.reload} onGone={onClose} />}
            {tab === "tables" && <Tables run={r} />}
            {tab === "code" && <Files run={r} />}
            {tab === "review" && <Findings run={r} />}
          </div>
        )}
      </Loading>
    </Sheet>
  );
}

function Overview({ base, run: r, reload, onGone }) {
  const [parts, setParts] = useState(PARTS.map(([p]) => p));
  const [act, busy] = useAction();
  const s = r.summary || {};
  const moving = r.state === "queued" || r.state === "running";
  const errors = r.plan?.errors || [];
  const canStart = (r.state === "ready" && !errors.length) || r.can_resume;
  const begin = async () => { if (await act(() => post(`${base}/${r.id}/start`, { parts }), "Import started")) reload(); };
  const cancel = async () => { if (await act(() => post(`${base}/${r.id}/cancel`), "Stopping")) reload(); };
  const forget = async () => { if (confirm("Forget this import and erase its keys? What it already moved stays.") && await act(() => del(`${base}/${r.id}`), "Forgotten")) onGone(); };
  return (
    <>
      <Figures className="rounded-card border border-line">
        <Figure label="Tables" value={(s.tables || 0).toLocaleString()} sub={`${(s.rows || 0).toLocaleString()} rows`} />
        <Figure label="Users" value={(s.users || 0).toLocaleString()} sub={s.organizations ? count(s.organizations, "team") : null} />
        <Figure label="Files" value={(s.files || 0).toLocaleString()} sub={count(s.buckets, "bucket")} />
        <Figure label="Rules" value={(s.rules || 0).toLocaleString()} sub={s.rules_locked ? `${s.rules_locked} made stricter` : "all exact"} tone={s.rules_locked ? "warn" : undefined} />
      </Figures>
      {r.error && <Alert tone="danger"><b>The import stopped.</b> {r.error}{r.can_resume ? " Fix the cause and start it again: what was already copied is skipped." : ""}</Alert>}
      {errors.length > 0 && <Alert tone="danger"><b>The generated code doesn't check.</b> Nothing was changed. {errors.slice(0, 3).map((e) => (typeof e === "string" ? e : e.message)).join(" · ")}</Alert>}
      {s.rules_locked > 0 && <Alert tone="warn">{s.rules_locked} rule{s.rules_locked === 1 ? "" : "s"} used SQL Pawabase can't read, so the part it couldn't read now denies access. Look at <b>To review</b> before people depend on them.</Alert>}
      {r.backup_snapshot_id && <p className="m-0 text-ui-sm text-muted">A backup was taken first: restore it from Backups to undo the definitions.</p>}

      {(moving || Object.keys(r.progress || {}).length > 0) && (
        <Card title="Progress" flush>
          <Table rows={Object.entries(r.progress || {}).map(([step, c]) => ({ step, ...c }))} columns={[
            { label: "Step", render: (p) => stepLabel(p.step) },
            { label: "Done", render: (p) => <span className="tabular-nums">{(p.done || 0).toLocaleString()}{p.total ? ` of ${p.total.toLocaleString()}` : ""}</span> },
            { label: "", render: (p) => p.total ? <Bar value={p.done / p.total} /> : null },
          ]} />
        </Card>
      )}

      {!moving && canStart && (
        <Card title={r.state === "ready" ? "Start the import" : "Run it again"} description={r.state === "ready" ? "Choose what to bring over. Running it again later copies what's new and keeps what's here." : "Copies what's new since the last run. Rows and files already here are left alone."}>
          <div className="flex flex-col gap-3">
            {PARTS.map(([key, label, hint]) => (
              <Switch key={key} label={label} hint={hint} checked={parts.includes(key)} onChange={(on) => setParts(on ? [...parts, key] : parts.filter((p) => p !== key))} />
            ))}
            <div className="flex gap-2 pt-2"><Button variant="primary" disabled={busy || !parts.length} onClick={begin}>Start import</Button></div>
          </div>
        </Card>
      )}

      {r.results && Object.keys(r.results).length > 0 && !moving && <Results results={r.results} />}

      <div className="flex gap-2">
        {moving && <Button disabled={busy} onClick={cancel}>Stop</Button>}
        {!moving && <Button variant="danger" disabled={busy} onClick={forget}>Forget</Button>}
      </div>
    </>
  );
}

function stepLabel(step) {
  if (step.startsWith("rows:")) return <>Rows of <code>{step.slice(5)}</code></>;
  if (step.startsWith("files:")) return <>Files in <code>{step.slice(6)}</code></>;
  return { definitions: "Definitions", users: "Users" }[step] || step;
}

function Bar({ value }) {
  const pct = Math.max(0, Math.min(1, value || 0)) * 100;
  return <div className="h-1.5 w-40 overflow-hidden rounded-full bg-sunken"><div className="h-full rounded-full bg-brand transition-[width] duration-500" style={{ width: `${pct}%` }} /></div>;
}

function Results({ results }) {
  const rows = [];
  if (results.definitions) rows.push(["Definitions", `${results.definitions.applied} applied`]);
  if (results.users) rows.push(["Users", `${results.users.created ?? 0} added, ${results.users.updated ?? 0} updated`, results.users.warnings]);
  if (results.organizations) rows.push(["Teams", `${count(results.organizations.organizations, "team")}, ${count(results.organizations.members, "membership")}`]);
  for (const t of results.data || []) rows.push([<>Rows of <code>{t.table}</code></>, t.read == null ? t.status : `${(t.copied ?? 0).toLocaleString()} added of ${(t.read ?? 0).toLocaleString()} read${t.failed ? `, ${t.failed} failed` : ""}`, t.errors]);
  for (const b of results.files || []) rows.push([<>Files in <code>{b.bucket}</code></>, `${(b.copied ?? 0).toLocaleString()} copied, ${(b.skipped ?? 0).toLocaleString()} already here${b.failed ? `, ${b.failed} failed` : ""}`, b.errors]);
  if (results.settings) rows.push(["Sign-in secrets", (results.settings.providers || []).join(", ") || "none"]);
  return (
    <Card title="What moved" flush>
      <Table rows={rows.map(([what, detail, notes], i) => ({ i, what, detail, notes }))} columns={[
        { label: "", render: (x) => x.what },
        { label: "", render: (x) => <span className="flex flex-col gap-1"><span className="text-muted">{x.detail}</span>{(x.notes || []).slice(0, 5).map((n) => <span key={n} className="text-ui-sm text-warn">{n}</span>)}</span> },
      ]} />
    </Card>
  );
}

function Tables({ run: r }) {
  const ops = ["list", "get", "create", "update", "delete"];
  return (
    <>
      {(r.tables || []).length > 0 && (
        <Card title="Tables" flush>
          <Table rows={r.tables} columns={[
            { label: "From", render: (t) => <code>{t.source}</code> },
            { label: "To", render: (t) => <code>{t.name}</code> },
            { label: "Rows", render: (t) => <span className="tabular-nums">{(t.rows || 0).toLocaleString()}</span> },
            { label: "IDs", render: (t) => <span className="text-muted">{t.keys === "keep" ? "kept" : "new, old kept in legacy_id"}</span> },
            { label: "Rules", render: (t) => {
              const loose = ops.filter((op) => t.rules?.[op] && !t.rules[op].exact);
              return loose.length ? <span className="text-warn">{loose.join(", ")} stricter</span> : <span className="text-muted">exact</span>;
            } },
          ]} />
        </Card>
      )}
      {(r.buckets || []).length > 0 && (
        <Card title="Buckets" flush>
          <Table rows={r.buckets} columns={[
            { label: "From", render: (b) => <code>{b.source}</code> },
            { label: "To", render: (b) => <code>{b.name}</code> },
            { label: "Files", render: (b) => <span className="tabular-nums">{(b.files || 0).toLocaleString()}</span> },
            { label: "Size", render: (b) => <span className="text-muted">{size(b.bytes)}</span> },
            { label: "Access", render: (b) => <span className="text-muted">{b.public ? "public" : "by rule"}</span> },
          ]} />
        </Card>
      )}
      {(r.roles && Object.keys(r.roles).length > 0) && (
        <Card title="Roles" description="Rules name these; people get them as they move." flush>
          <Table rows={Object.entries(r.roles).map(([name, about]) => ({ name, about }))} columns={[{ label: "Role", render: (x) => <code>{x.name}</code> }, { label: "From", render: (x) => <span className="text-muted">{x.about}</span> }]} />
        </Card>
      )}
    </>
  );
}

function size(bytes) {
  if (!bytes) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let n = bytes, i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
  return `${n.toFixed(n < 10 && i ? 1 : 0)} ${units[i]}`;
}

function Files({ run: r }) {
  const names = Object.keys(r.files || {});
  const [name, setName] = useState(names[0]);
  const changes = r.plan?.changes || [];
  if (!names.length) return <p className="m-0 text-muted">No code was generated.</p>;
  return (
    <>
      <p className="m-0 text-ui-sm text-muted">This is what the import deploys, merged into the environment's code. After it runs, edit it in Code like anything else.</p>
      <div className="flex flex-wrap gap-2">{names.map((n) => <Button key={n} size="sm" variant={n === name ? "primary" : ""} onClick={() => setName(n)}>{n}</Button>)}</div>
      <Code code={r.files[name] || ""} className="max-h-[60vh] overflow-y-auto" />
      {changes.length > 0 && (
        <Card title="Changes to this environment" flush>
          <Table rows={changes.map((c, i) => ({ i, ...c }))} columns={[
            { label: "", render: (c) => <span className={c.destructive ? "text-danger" : "text-muted"}>{c.action}</span> },
            { label: "Kind", key: "kind" },
            { label: "Name", render: (c) => <code>{c.key}</code> },
          ]} />
        </Card>
      )}
    </>
  );
}

function Findings({ run: r }) {
  const all = r.findings || [];
  const [everything, setEverything] = useState(false);
  const shown = everything ? all : all.filter((f) => f.level !== "info");
  return (
    <>
      <div className="flex items-center justify-between gap-3">
        <p className="m-0 text-ui-sm text-muted">What didn't move exactly, and why. A rule that couldn't be read is stricter, never looser.</p>
        <Switch size="sm" label="Show notes too" checked={everything} onChange={setEverything} />
      </div>
      {shown.length === 0 ? <p className="m-0 text-muted">Nothing needs a look.</p> : (
        <Card flush>
          <Table rows={shown.map((f, i) => ({ i, ...f }))} columns={[
            { label: "", render: (f) => <span className={f.level === "manual" ? "text-danger" : f.level === "review" ? "text-warn" : "text-muted"}>{{ manual: "to do", review: "check", info: "note" }[f.level]}</span> },
            { label: "About", render: (f) => <span className="flex flex-col"><b className="font-medium">{f.subject}</b><span className="text-ui-sm text-muted">{f.area}</span></span> },
            { label: "What happened", render: (f) => <span className="flex flex-col gap-1">{f.message}{f.source && <code className="text-ui-sm text-faint break-all">{f.source}</code>}</span> },
          ]} />
        </Card>
      )}
    </>
  );
}
