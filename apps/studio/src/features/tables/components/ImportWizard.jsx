import { useMemo, useState } from "react";
import { Alert, Badge, Button, Field, Select, Sheet, Switch, Table, useAction, Section } from "@/shared/components/ui";
import { post } from "@/app/core/api";
import { coerce, readTable } from "@/features/tables/lib/tabular";
import { envPath } from "@/app/core/api";

const CHUNK = 500;

/** Bring rows from a CSV or JSON file into a resource: choose the file, match columns to fields, check it, import it. */
export default function ImportWizard({ env, resource, onClose, onDone }) {
  const base = envPath(env, `/resources/${resource.name}/import`);
  const [step, setStep] = useState(0);
  const [table, setTable] = useState(null);
  const [fileName, setFileName] = useState("");
  const [problem, setProblem] = useState("");
  const [mapping, setMapping] = useState({});
  const [mode, setMode] = useState("insert");
  const [events, setEvents] = useState(false);
  const [report, setReport] = useState(null);
  const [progress, setProgress] = useState(null);
  const [run, busy] = useAction();

  const key = resource.primary_key || "id";
  const targets = useMemo(() => {
    const own = (resource.fields || []).map((f) => ({ name: f.name, type: f.type, required: Boolean(f.required) }));
    return [{ name: key, type: "string", required: false, key: true }, ...own.filter((f) => f.name !== key)];
  }, [resource, key]);

  const choose = async (file) => {
    setProblem(""); setTable(null); setReport(null);
    if (!file) return;
    try {
      const parsed = readTable(file.name, await file.text());
      if (!parsed.rows.length) throw new Error("There are no rows in that file.");
      setTable(parsed); setFileName(file.name);
      const lower = Object.fromEntries(parsed.columns.map((c) => [c.toLowerCase().replace(/[\s-]+/g, "_"), c]));
      setMapping(Object.fromEntries(targets.map((t) => [t.name, lower[t.name.toLowerCase()] || ""]).filter(([, source]) => source)));
    } catch (error) {
      setProblem(error.message || "That file could not be read.");
    }
  };

  const prepared = useMemo(() => {
    if (!table) return [];
    return table.rows.map((row) => {
      const out = {};
      for (const target of targets) {
        const source = mapping[target.name];
        if (!source) continue;
        const value = coerce(row[source], target.type);
        if (value !== undefined) out[target.name] = value;
      }
      return out;
    });
  }, [table, mapping, targets]);

  const missing = targets.filter((t) => t.required && !mapping[t.name]);
  const send = async (dry) => {
    const total = { created: 0, updated: 0, failed: 0, errors: [], dry_run: dry };
    const result = await run(async (report) => {
      for (let at = 0; at < prepared.length; at += CHUNK) {
        setProgress(Math.min(prepared.length, at + CHUNK));
        report(at / prepared.length);
        const part = await post(base, { rows: prepared.slice(at, at + CHUNK), mode, dry_run: dry, emit_events: events });
        total.created += part.created; total.updated += part.updated; total.failed += part.failed;
        total.errors.push(...part.errors.map((e) => ({ ...e, row: e.row + at })));
      }
      return total;
    }, undefined, { label: dry ? `Checking ${prepared.length.toLocaleString()} rows` : `Importing ${prepared.length.toLocaleString()} rows into ${resource.name}`, guard: !dry, progress: true });
    setProgress(null);
    if (result && result !== true) { setReport(result); if (!dry) onDone(); }
  };

  const steps = ["File", "Columns", "Check and import"];
  const footer = (
    <>
      {step > 0 && <Button disabled={busy} onClick={() => { setStep(step - 1); setReport(null); }}>Back</Button>}
      <span className="flex-1 min-w-0" />
      {step === 0 && <Button variant="primary" disabled={!table} onClick={() => setStep(1)}>Next</Button>}
      {step === 1 && <Button variant="primary" disabled={missing.length > 0 || Object.keys(mapping).length === 0} onClick={() => setStep(2)}>Next</Button>}
      {step === 2 && <>
        <Button disabled={busy} onClick={() => send(true)}>Check only</Button>
        <Button variant="primary" disabled={busy} onClick={() => send(false)}>{busy ? "Importing…" : `Import ${prepared.length.toLocaleString()} row${prepared.length === 1 ? "" : "s"}`}</Button>
      </>}
    </>
  );

  return (
    <Sheet title={`Import into ${resource.name}`} subtitle={steps.map((s, i) => (i === step ? `${i + 1}. ${s}` : null)).filter(Boolean)[0]} icon="resources" onClose={onClose} footer={footer}>
      {step === 0 && (
        <>
          <Section icon="upload" title="Choose a file" description="A CSV needs a header row. A JSON file is an array of objects.">
          <Field label="CSV or JSON file" hint="A CSV needs a header row. A JSON file is an array of objects. Up to a few hundred thousand rows works in the browser.">
            <input type="file" accept=".csv,.tsv,.json,text/csv,application/json" onChange={(e) => choose(e.target.files[0])} />
          </Field>
          </Section>
          {problem && <Alert tone="error">{problem}</Alert>}
          {table && (
            <>
              <p className="text-muted" style={{ margin: 0 }}><b>{fileName}</b>: {table.rows.length.toLocaleString()} row{table.rows.length === 1 ? "" : "s"}, {table.columns.length} column{table.columns.length === 1 ? "" : "s"}.</p>
              <div className="rounded-card border border-line-strong bg-surface p-4 bg-[color-mix(in_srgb,_var(--color-surface)_58%,_var(--color-canvas))] rounded-md p-4 [&.flush]:p-0 [&.flush]:overflow-hidden [&.sunken]:bg-raised [a&]:transition-[background_0.12s,_border-color_0.12s] [a&:hover]:transform-[none]! [a&:hover]:shadow-none border border-line shadow-none [a&:hover]:bg-hover [a&:hover]:border-line-strong [&.flush_tr:last-child_td]:border-b-0 [&.dimmed]:opacity-70 [&.dimmed:hover]:opacity-100 p-0"><Table rows={table.rows.slice(0, 5)} columns={table.columns.slice(0, 8).map((c) => ({ label: c, render: (r) => String(r[c] ?? "").slice(0, 60) }))} /></div>
            </>
          )}
        </>
      )}
      {step === 1 && (
        <>
          <Section icon="columns" title="Match the fields" description="Each field takes a column from your file." flush>
          <p className="m-0 px-4 pt-3.5 text-ui-sm text-muted">Match each field to a column in your file. Leave a field unmatched to leave it empty (or to use its default). Cells that are empty are skipped.</p>
          <div className="flex flex-col">
            {targets.map((t) => (
              <div key={t.name} className="grid grid-cols-[minmax(160px,_0.8fr)_1.2fr] items-center gap-3 border-b border-line px-4 py-2 last:border-b-0">
                <span className="map-field flex items-center gap-2 flex-wrap"><b>{t.name}</b> <span className="text-faint">{t.key ? "key" : t.type}</span>{t.required && <Badge tone="red">required</Badge>}</span>
                <Select value={mapping[t.name] || ""} onChange={(e) => setMapping((m) => ({ ...m, [t.name]: e.target.value }))} aria-label={`Column for ${t.name}`}>
                  <option value="">{t.required ? "Choose a column" : "Not imported"}</option>
                  {table.columns.map((c) => <option key={c}>{c}</option>)}
                </Select>
              </div>
            ))}
          </div>
          </Section>
          {missing.length > 0 && <Alert tone="warn">Match the required field{missing.length > 1 ? "s" : ""}: {missing.map((t) => t.name).join(", ")}.</Alert>}
        </>
      )}
      {step === 2 && (
        <>
          <Section icon="settings" title="How to import" description="Every row is checked against the resource's field rules before anything is written.">
          <Field label="When a row has a key that already exists">
            <Select value={mode} onChange={(e) => { setMode(e.target.value); setReport(null); }}>
              <option value="insert">Add every row as a new record</option>
              <option value="upsert">Update the existing record, and add the rest</option>
            </Select>
          </Field>
          <Switch checked={events} onChange={(v) => { setEvents(v); setReport(null); }} label="Run events, flows and realtime for each row" hint="Off by default: a bulk import should not send a welcome email for every row." />
          </Section>
          <p className="text-xs font-book text-muted leading-[1.45]" style={{ margin: 0 }}>Every row is checked against the resource's field rules before anything is written. Rows that fail are skipped and listed; the rest are imported.</p>
          {progress !== null && <Alert tone="info">Working… {progress.toLocaleString()} of {prepared.length.toLocaleString()} rows.</Alert>}
          {report && (
            <Alert tone={report.failed ? "warn" : "ok"}>
              <b>{report.dry_run ? "Check complete. Nothing was written." : "Import complete."}</b>{" "}
              {report.created.toLocaleString()} {report.dry_run ? "would be added" : "added"}, {report.updated.toLocaleString()} {report.dry_run ? "would be updated" : "updated"}, {report.failed.toLocaleString()} {report.failed ? "failed" : "failed"}.
            </Alert>
          )}
          {report?.errors?.length > 0 && (
            <div className="rounded-card border border-line-strong bg-surface p-4 bg-[color-mix(in_srgb,_var(--color-surface)_58%,_var(--color-canvas))] rounded-md p-4 [&.flush]:p-0 [&.flush]:overflow-hidden [&.sunken]:bg-raised [a&]:transition-[background_0.12s,_border-color_0.12s] [a&:hover]:transform-[none]! [a&:hover]:shadow-none border border-line shadow-none [a&:hover]:bg-hover [a&:hover]:border-line-strong [&.flush_tr:last-child_td]:border-b-0 [&.dimmed]:opacity-70 [&.dimmed:hover]:opacity-100 p-0"><Table rows={report.errors.slice(0, 50)} columns={[{ label: "Row", render: (e) => e.row }, { label: "Problem", render: (e) => <span className="text-danger text-ui-sm font-medium">{e.error}</span> }]} /></div>
          )}
          {report?.errors?.length > 50 && <p className="text-xs font-book text-muted leading-[1.45]" style={{ margin: 0 }}>Showing the first 50 problems.</p>}
        </>
      )}
    </Sheet>
  );
}
