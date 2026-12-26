import { useQuery } from "@tanstack/react-query";
import { policies } from "@/api/policies";
import type { Column } from "@/api/tables";
import { describe, type Condition } from "@/lib/policy";
import { Select } from "@/ui";
import { ConditionEditor } from "./ConditionEditor";

const SAME: Record<string, string> = { true: "public", '{"authenticated":true}': "authenticated", '{"owner":"owner_id"}': "owner", '{"owner":true}': "owner" };
/** Who may do one thing: nobody, a usual answer, one of the project's policies, or conditions of its own. */
export function WhoPicker({ value, onChange, columns, label, owner = true }: { value: Condition | undefined; onChange: (value: Condition) => void; columns?: Column[]; label: string; owner?: boolean }) {
  const named = useQuery(policies);
  const condition = value ?? false;
  const word = condition === false ? "off" : typeof condition === "string" ? condition : (SAME[JSON.stringify(condition)] ?? "custom");
  const custom = word === "custom";
  const mine = (named.data ?? []).filter((policy) => !["public", "authenticated", "owner", "service"].includes(policy.name));
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <Select
        label={label} value={word}
        onChange={(next) => onChange(next === "off" ? false : next === "custom" ? { all: [{ authenticated: true }] } : next)}
        options={[
          { value: "off", label: "Nobody" }, { value: "public", label: "Anyone" }, { value: "authenticated", label: "Signed in" },
          ...(owner ? [{ value: "owner", label: "Owner" }] : []),
          ...mine.map((policy) => ({ value: policy.name, label: policy.name, hint: policy.description || describe(policy.condition) })),
          ...(typeof condition === "string" && !["public", "authenticated", "owner"].includes(condition) && !mine.some((policy) => policy.name === condition) ? [{ value: condition, label: condition }] : []),
          { value: "custom", label: "Other conditions…" },
        ]}
      />
      {custom && <div className="rounded-control border border-line p-3"><ConditionEditor value={condition} onChange={onChange} columns={columns} /></div>}
    </div>
  );
}
