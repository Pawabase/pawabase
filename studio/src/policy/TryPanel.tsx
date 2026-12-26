import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { roles } from "@/api/auth";
import { tryPolicy } from "@/api/policies";
import { rows, tables, type Row, type Table } from "@/api/tables";
import type { Condition } from "@/lib/policy";
import { plain, pretty } from "@/lib/format";
import { useAction } from "@/lib/query";
import { Button, Code, ErrorNote, Field, Input, Segmented, Select, State, Tags, Textarea } from "@/ui";

/** Asks the server what a policy says about someone, and about one record. */
export function TryPanel({ policy, disabled }: { policy: Condition; disabled?: boolean }) {
  const [who, setWho] = useState<"in" | "out">("in");
  const [caller, setCaller] = useState({ user_id: "", email: "", roles: [] as string[], org_id: "", org_role: "" });
  const [table, setTable] = useState("");
  const [record, setRecord] = useState("");
  const all = useQuery(tables);
  const known = useQuery(roles);
  const chosen = all.data?.find((one) => one.name === table);
  const some = useQuery({ queryKey: ["rows", table, "try"], queryFn: () => rows(table, { per_page: 20 }), enabled: !!chosen?.exposed });
  const attempt = useAction(() => {
    const about = Object.fromEntries(Object.entries(caller).filter(([, value]) => value.length)) as Partial<typeof caller>;
    return tryPolicy({ policy, table: table || undefined, record: record.trim() ? (JSON.parse(record) as Row) : undefined, caller: who === "in" ? { authenticated: true, ...about } : { authenticated: false } });
  }, { form: true });
  const text = (name: "user_id" | "email" | "org_id" | "org_role") => ({ value: caller[name], onChange: (event: { target: { value: string } }) => setCaller({ ...caller, [name]: event.target.value }) });
  const result = attempt.data;
  return (
    <div className="flex flex-col gap-3">
      <Segmented label="Who asks" value={who} onChange={setWho} options={[{ value: "in", label: "Signed in" }, { value: "out", label: "Not signed in" }]} />
      {who === "in" && (
        <div className="grid grid-cols-2 gap-3">
          <Field label="User id"><Input {...text("user_id")} /></Field>
          <Field label="Roles"><Tags value={caller.roles} onChange={(next) => setCaller({ ...caller, roles: next })} suggest={known.data?.map((role) => role.key)} /></Field>
          <Field label="Organisation id"><Input {...text("org_id")} /></Field>
          <Field label="Organisation role"><Input {...text("org_role")} /></Field>
        </div>
      )}
      <div className="grid grid-cols-2 gap-3">
        <Field label="Table" optional><Select value={table} onChange={(name) => { setTable(name); setRecord(""); }} options={[{ value: "", label: "None" }, ...(all.data ?? []).map((one) => one.name)]} /></Field>
        {chosen && <Field label="Record" optional><Select value={record} placeholder="Any record" onChange={setRecord} options={[{ value: "", label: "Any record" }, ...(some.data?.data ?? []).map((row) => ({ value: JSON.stringify(row, null, 2), label: title(row, chosen) }))]} /></Field>}
      </div>
      {record && <Textarea mono rows={6} aria-label="Record as JSON" value={record} onChange={(event) => setRecord(event.target.value)} />}
      <div className="flex items-center gap-4"><Button busy={attempt.busy} disabled={disabled} onClick={() => attempt.run()}>Try it</Button>{result && !attempt.busy && <State tone={result.allowed ? "ok" : "danger"}>{result.allowed ? (result.sql && !record ? "Allowed, for matching records" : "Allowed") : "Not allowed"}</State>}</div>
      {attempt.error && <ErrorNote error={attempt.error} />}
      {result?.sql && <Code plain className="max-h-40">{result.sql + (result.params?.length ? `\n\n${result.params.map((param, i) => `$${i + 1} = ${pretty(param)}`).join("\n")}` : "")}</Code>}
    </div>
  );
}
/** A few words to know a row by. */
export function title(row: Row, table: Table): string {
  const id = plain(row[table.primary_key ?? "id"]);
  const name = table.columns.find((column) => ["name", "title", "email", "label", "slug", "number"].includes(column.name));
  return name && row[name.name] ? `${plain(row[name.name])} · ${id.slice(0, 8)}` : id;
}
