import { useState } from "react";
import { changeTable, OPERATIONS, type Operation, type Table, type TableSettings } from "@/api/tables";
import { unfinished } from "@/policy/ConditionEditor";
import { WhoPicker } from "@/policy/WhoPicker";
import { useAction } from "@/lib/query";
import { Button, Card, Field, Select, Switch, Tags } from "@/ui";

const WORDS: Record<Operation, string> = { list: "List rows", get: "Read one row", create: "Add a row", update: "Change a row", delete: "Delete a row" };
/** Who may do what through the API, what is hidden, and whether changes are told to others. */
export function AccessTab({ table }: { table: Table }) {
  const [exposed, setExposed] = useState(table.exposed);
  const [form, setForm] = useState<TableSettings>(table.settings);
  const set = (change: Partial<TableSettings>) => setForm({ ...form, ...change });
  const changed = exposed !== table.exposed || JSON.stringify(form) !== JSON.stringify(table.settings);
  const save = useAction(() => changeTable(table.name, exposed ? { exposed, settings: form } : { exposed }), { refresh: [["tables"], ["policies"], ["rows", table.name]], done: "Saved" });
  const names = table.columns.map((column) => column.name);
  const words = table.columns.filter((column) => column.type === "text" || column.type.startsWith("character varying")).map((column) => column.name);
  const wrong = [...form.search, ...form.hidden, ...form.readonly].find((name) => !names.includes(name));
  const missing = wrong ? `There is no column called ${wrong}.` : Object.values(form.operations).map((rule) => (rule === false ? null : unfinished(rule))).find(Boolean);
  return (
    <div className="flex w-full max-w-[720px] flex-col gap-4">
      <Card><Switch label="In the API" hint={`Apps reach it at /rest/v1/${table.name}`} checked={exposed} onChange={setExposed} /></Card>
      {exposed && (
        <>
          <Card title="Who can">
            {OPERATIONS.map((operation) => (
              <div key={operation} className="grid items-start gap-x-4 gap-y-1.5 sm:grid-cols-[140px_minmax(0,1fr)]">
                <span className="text-ui font-medium sm:pt-1.5">{WORDS[operation]}</span>
                <WhoPicker label={WORDS[operation]} value={form.operations[operation]} columns={table.columns} onChange={(rule) => set({ operations: { ...form.operations, [operation]: rule } })} />
              </div>
            ))}
          </Card>
          <Card title="Fields">
            <Field label="Owner field" hint="Filled in with the id of who adds the row."><Select value={form.owner_field ?? ""} onChange={(name) => set({ owner_field: name || null })} options={[{ value: "", label: "None" }, ...names]} /></Field>
            <Field label="Searched"><Tags value={form.search} onChange={(search) => set({ search })} suggest={words} placeholder="Fields that search looks in" /></Field>
            <Field label="Hidden from apps"><Tags value={form.hidden} onChange={(hidden) => set({ hidden })} suggest={names} placeholder="Only a secret key sees these" /></Field>
            <Field label="Not changed by apps"><Tags value={form.readonly} onChange={(readonly) => set({ readonly })} suggest={names} placeholder="Only a secret key writes these" /></Field>
          </Card>
          <Card><Switch label="Events" hint="Tell realtime channels, functions and webhooks when a row changes." checked={form.events} onChange={(events) => set({ events })} /></Card>
        </>
      )}
      <div className="flex items-center gap-3"><Button variant="primary" busy={save.busy} disabled={!changed || (exposed && !!missing)} onClick={() => save.run()}>Save</Button>{changed && <Button onClick={() => { setForm(table.settings); setExposed(table.exposed); }}>Undo</Button>}{exposed && missing && <span className="text-ui text-faint">{missing}</span>}</div>
    </div>
  );
}
