import { Plus, Trash2 } from "lucide-react";
import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { roles } from "@/api/auth";
import { policies } from "@/api/policies";
import type { Column } from "@/api/tables";
import { CALLER, COMPARE, toCondition, toGroup, type Compare, type Condition, type Entry, type Group, type Kind, type Side, type Value } from "@/lib/policy";
import { Button, IconButton, Input, Segmented, Select, Tags, Textarea, type Choice } from "@/ui";

const KINDS: Choice[] = [
  { value: "anyone", label: "Anyone" }, { value: "signed_in", label: "Signed in" }, { value: "owner", label: "Owner of the record" }, { value: "role", label: "Has a role" }, { value: "permission", label: "Has a permission" },
  { value: "org", label: "Same organisation" }, { value: "org_role", label: "Role in their organisation" }, { value: "org_permission", label: "Permission in their organisation" }, { value: "team", label: "In a team" },
  { value: "rule", label: "Field rule" }, { value: "policy", label: "Another policy" }, { value: "group", label: "Group" }, { value: "signed_out", label: "Not signed in" }, { value: "nobody", label: "Nobody" },
];
function blank(kind: Kind): Entry {
  switch (kind) {
    case "owner": return { kind, field: "owner_id" };
    case "org": return { kind, field: "org_id" };
    case "role": case "permission": case "org_role": case "org_permission": case "team": return { kind, names: [] };
    case "policy": return { kind, name: "" };
    case "rule": return { kind, side: "record", field: "", compare: "eq", value: { from: "text", text: "" } };
    case "group": return { kind, group: { match: "any", items: [{ kind: "signed_in" }] } };
    case "json": return { kind, json: true };
    default: return { kind };
  }
}
/** What is still to be filled in, if anything. */
export function unfinished(condition: Condition): string | null {
  const check = (items: Entry[]): string | null => {
    for (const item of items) {
      if ("names" in item && item.names.length === 0) return "Add a name to each role or permission.";
      if (item.kind === "policy" && !item.name) return "Choose a policy.";
      if ("field" in item && !item.field) return "Choose a field.";
      if (item.kind === "group") { const inner = check(item.group.items); if (inner) return inner; }
    }
    return null;
  };
  return check(toGroup(condition).items);
}

/** Builds a condition by choosing. JSON is one click away. */
export function ConditionEditor({ value, onChange, columns, self }: { value: Condition; onChange: (value: Condition) => void; columns?: Column[]; self?: string }) {
  const [mode, setMode] = useState<"choose" | "json">("choose");
  // the group is kept as chosen: turning it to JSON and back drops an empty name while it is being typed
  const [group, setGroup] = useState<Group>(() => toGroup(value));
  const told = useRef(value);
  if (JSON.stringify(told.current) !== JSON.stringify(value)) { told.current = value; setGroup(toGroup(value)); }
  const change = (next: Group) => { setGroup(next); const made = toCondition(next); told.current = made; onChange(made); };
  const [text, setText] = useState("");
  const [bad, setBad] = useState(false);
  return (
    <div className="flex flex-col gap-3">
      <Segmented label="How to edit" value={mode} options={[{ value: "choose", label: "Choose" }, { value: "json", label: "JSON" }]} onChange={(next) => { if (next === "json") { setText(JSON.stringify(value, null, 2)); setBad(false); } setMode(next); }} />
      {mode === "json" ? (
        <div className="flex flex-col gap-1.5">
          <Textarea mono rows={12} aria-label="Condition as JSON" aria-invalid={bad} value={text} onChange={(event) => {
            setText(event.target.value);
            try { const parsed = JSON.parse(event.target.value) as Condition; setBad(false); told.current = parsed; setGroup(toGroup(parsed)); onChange(parsed); } catch { setBad(true); }
          }} />
          {bad && <p className="text-xs text-danger">This is not valid JSON yet.</p>}
        </div>
      ) : <GroupEditor group={group} onChange={change} columns={columns} self={self} />}
    </div>
  );
}
function GroupEditor({ group, onChange, columns, self, depth = 0, onRemove }: { group: Group; onChange: (group: Group) => void; columns?: Column[]; self?: string; depth?: number; onRemove?: () => void }) {
  const set = (i: number, item: Entry) => onChange({ ...group, items: group.items.map((old, j) => (i === j ? item : old)) });
  const add = () => onChange({ ...group, items: [...group.items, blank(group.items.some((item) => item.kind === "signed_in") ? "rule" : "signed_in")] });
  return (
    <div className={depth ? "flex min-w-0 flex-1 flex-col gap-2 rounded-control bg-fg/[0.03] p-2.5" : "flex flex-col gap-2"}>
      {(group.items.length > 1 || depth > 0) && (
        <div className="flex items-center gap-2 text-ui text-faint">
          <Select className="w-20!" label="Match" value={group.match} onChange={(match) => onChange({ ...group, match: match as Group["match"] })} options={[{ value: "all", label: "All" }, { value: "any", label: "Any" }]} />
          <span className="flex-1">of these must hold</span>{onRemove && <IconButton small icon={Trash2} label="Remove group" onClick={onRemove} />}
        </div>
      )}
      {group.items.map((item, i) => {
        const drop = () => onChange({ ...group, items: group.items.filter((_, j) => j !== i) });
        return item.kind === "group" && depth < 4
          ? <GroupEditor key={i} depth={depth + 1} columns={columns} self={self} group={item.group} onChange={(inner) => set(i, { ...item, group: inner })} onRemove={drop} />
          : <Line key={i} item={item} columns={columns} self={self} onChange={(next) => set(i, next)} onRemove={group.items.length > 1 || depth > 0 ? drop : undefined} />;
      })}
      <Button small variant="ghost" icon={Plus} className="self-start" onClick={add}>Add condition</Button>
    </div>
  );
}
function Line({ item, onChange, onRemove, columns, self }: { item: Entry; onChange: (item: Entry) => void; onRemove?: () => void; columns?: Column[]; self?: string }) {
  return (
    <div className="flex min-w-0 items-start gap-1.5">
      <div className="flex min-w-0 flex-1 flex-col gap-1.5 rounded-control border border-line p-2">
        <div className="flex gap-1.5">
          <Select className="w-20!" label="Is or is not" value={item.not ? "not" : ""} onChange={(not) => onChange({ ...item, not: not === "not" || undefined })} options={[{ value: "", label: "If" }, { value: "not", label: "If not" }]} />
          <Select label="Condition" value={item.kind} onChange={(kind) => onChange(blank(kind as Kind))} options={item.kind === "json" ? [...KINDS, { value: "json", label: "JSON" }] : KINDS} />
        </div>
        <Details item={item} onChange={onChange} columns={columns} self={self} />
      </div>
      {onRemove && <IconButton small icon={Trash2} label="Remove condition" className="mt-2" onClick={onRemove} />}
    </div>
  );
}
function Details({ item, onChange, columns, self }: { item: Entry; onChange: (item: Entry) => void; columns?: Column[]; self?: string }) {
  const known = useQuery({ ...roles, enabled: item.kind === "role" });
  const named = useQuery({ ...policies, enabled: item.kind === "policy" });
  switch (item.kind) {
    case "owner": case "org": return <FieldName value={item.field} columns={columns} onChange={(field) => onChange({ ...item, field })} label={item.kind === "owner" ? "Field that holds the owner" : "Field that holds the organisation"} />;
    case "role": case "permission": case "org_role": case "org_permission": case "team":
      return <Tags label="Names" value={item.names} onChange={(names) => onChange({ ...item, names })} suggest={item.kind === "role" ? known.data?.map((role) => role.key) : item.kind === "org_role" ? ["owner", "admin", "member", "viewer"] : undefined} placeholder={item.kind === "role" || item.kind === "org_role" ? "admin, editor" : item.kind === "team" ? "support" : "orders.read"} />;
    case "policy": return <Select label="Policy" value={item.name} onChange={(name) => onChange({ ...item, name })} options={(named.data ?? []).filter((policy) => policy.name !== self).map((policy) => policy.name)} placeholder="Choose a policy" />;
    case "rule": {
      const { side, field, compare, value } = item;
      const boolean = side === "record" && columns?.find((column) => column.name === field)?.type === "boolean";
      const alone = compare === "exists" || compare === "missing";
      return (
        <div className="grid grid-cols-2 gap-1.5">
          <Select label="Looks at" value={side} onChange={(next) => onChange({ ...item, side: next as Side, field: "" })} options={[{ value: "record", label: "Record's field" }, { value: "input", label: "Sent field" }, { value: "auth", label: "About them" }]} />
          {side === "auth" ? <About value={field} onChange={(next) => onChange({ ...item, field: next })} /> : <FieldName value={field} columns={columns} onChange={(next) => onChange({ ...item, field: next })} label="Field" />}
          <Select label="Comparison" className={alone ? "col-span-2" : ""} value={compare} onChange={(next) => onChange({ ...item, compare: next as Compare })} options={Object.entries(COMPARE).map(([key, label]) => ({ value: key, label }))} />
          {!alone && compare !== "matches" && <Select label="Compared with" value={value.from} onChange={(from) => onChange({ ...item, value: { from: from as Value["from"], text: "" } })} options={[{ value: "text", label: "Value" }, { value: "auth", label: "About them" }, { value: "record", label: "Another field" }, { value: "now", label: "Now" }]} />}
          {!alone && value.from !== "now" && (
            <div className={compare === "matches" ? "" : "col-span-2"}>
              {value.from === "auth" ? <About value={value.text} onChange={(text) => onChange({ ...item, value: { ...value, text } })} />
                : value.from === "record" ? <FieldName value={value.text} columns={columns} label="Other field" onChange={(text) => onChange({ ...item, value: { ...value, text } })} />
                : boolean ? <Select label="Value" value={value.text} onChange={(text) => onChange({ ...item, value: { ...value, text } })} options={[{ value: "true", label: "Yes" }, { value: "false", label: "No" }]} />
                : <Input aria-label="Value" placeholder={compare === "in" || compare === "not_in" ? "paid, shipped" : "Value"} value={value.text} onChange={(event) => onChange({ ...item, value: { ...value, text: event.target.value } })} />}
            </div>
          )}
        </div>
      );
    }
    case "json": return <code className="block overflow-x-auto rounded-chip bg-fg/[0.04] px-2 py-1.5 text-xs whitespace-pre">{JSON.stringify(item.json)}</code>;
    default: return null;
  }
}
const ABOUT: Record<string, string> = { user_id: "Their id", email: "Their email", org_id: "Their organisation", org_role: "Their organisation role", kind: "User or machine", aal: "Sign-in strength" };
function About({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const [own, setOwn] = useState(!!value && !CALLER.includes(value));
  return own
    ? <Input aria-label="About them" autoFocus placeholder="claims.plan" value={value} onChange={(event) => onChange(event.target.value.trim())} />
    : <Select label="About them" value={value} onChange={(next) => { if (next === "other") { setOwn(true); onChange("claims."); } else onChange(next); }} options={[...CALLER.map((name) => ({ value: name, label: ABOUT[name]! })), { value: "other", label: "Something else…" }]} />;
}
function FieldName({ value, onChange, columns, label }: { value: string; onChange: (value: string) => void; columns?: Column[]; label: string }) {
  return columns?.length
    ? <Select label={label} placeholder="Choose a field" value={value} onChange={onChange} options={columns.map((column) => column.name)} />
    : <Input aria-label={label} placeholder={label} value={value} onChange={(event) => onChange(event.target.value.trim())} />;
}
