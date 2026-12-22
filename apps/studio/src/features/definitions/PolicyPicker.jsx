// Choose who may do something: a built-in policy, one of this environment's
// policies, a parameterised built-in ("role:admin"), or a custom condition.
import { useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Button, IconButton, Select } from "@/shared/components/ui";
import { ConditionBuilder, toTree } from "@/features/definitions/ConditionBuilder";
import { PolicyTry } from "@/features/definitions/PolicyTry";

const BUILTINS = [
  ["public", "Anyone (public)"],
  ["authenticated", "Signed-in users"],
  ["mfa", "Signed in with a second factor"],
  ["owner", "Record owner (owner_id)"],
  ["org_member", "Members of an organization"],
  ["org", "Rows of their organization (org_id)"],
  ["service", "Your servers only (secret keys & Studio)"],
  ["deny", "Nobody"],
];
const PARAMS = [
  ["role", "Users with role…", "admin"], ["permission", "Users with permission…", "posts.write"], ["owner", "Owner via field…", "author_id"],
  ["org_role", "Organization role…", "admin"], ["org_permission", "Organization permission…", "invoices.write"], ["team", "Team…", "finance"],
  ["org", "Organization via field…", "workspace_id"], ["scope", "Keys with scope…", "resource:write"],
];

function modeOf(value) {
  if (value === null || value === undefined) return "__null";
  if (Array.isArray(value)) return "__list";
  if (typeof value === "object" || typeof value === "boolean") return "__custom";
  const [kind, , ] = value.split(":");
  if (value.includes(":") && PARAMS.some(([k]) => k === kind)) return `param:${kind}`;
  return value;
}

/**
 * `allowCustom={false}` and `allowList={false}` keep the choice to one policy name, for places that store only a name. `rules` maps the
 * environment's policy names to their conditions, so the summary and "Try it" can read them; `explain={false}` leaves those out.
 */
export function PolicyPicker({ value, onChange, policies = [], rules = {}, nullLabel = "Default (signed-in users)", allowNull = true, allowList = true, allowCustom = true, explain = true, onSaveAs }) {
  const mode = modeOf(value);
  const [saving, setSaving] = useState(null);
  const [tree, setTree] = useState(() => toTree(typeof value === "object" && !Array.isArray(value) ? value : { authenticated: true }));
  const known = BUILTINS.map(([k]) => k).concat(policies);
  const choose = (next) => {
    if (next === "__null") onChange(null);
    else if (next === "__custom") { const t = toTree({ authenticated: true }); setTree(t); onChange({ authenticated: true }); }
    else if (next === "__list") onChange([typeof value === "string" ? value : "authenticated", "authenticated"]);
    else if (next.startsWith("param:")) onChange(`${next.slice(6)}:`);
    else onChange(next);
  };
  return (
    <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5">
      <div className="list-row flex items-center gap-2 [&_>_input]:flex-1 [&_>_input]:min-w-0 [&_>_[data-popover]]:flex-1 [&_>_[data-popover]]:min-w-0">
        <Select value={mode} onChange={(e) => choose(e.target.value)} aria-label="Policy type">
          {allowNull && <option value="__null">{nullLabel}</option>}
          <optgroup label="Built-in">
            {BUILTINS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </optgroup>
          {policies.length > 0 && (
            <optgroup label="This environment">
              {policies.map((p) => <option key={p} value={p}>{p}</option>)}
            </optgroup>
          )}
          <optgroup label="More">
            {PARAMS.map(([k, label]) => <option key={k} value={`param:${k}`}>{label}</option>)}
            {allowCustom && <option value="__custom">Custom rules…</option>}
            {allowList && <option value="__list">Must satisfy several policies (all of)…</option>}
          </optgroup>
          {typeof value === "string" && !value.includes(":") && !known.includes(value) && <option value={value}>{value} (unknown)</option>}
        </Select>
        {mode.startsWith("param:") && (
          <input
            style={{ maxWidth: 220 }}
            value={value.split(":").slice(1).join(":")}
            placeholder={PARAMS.find(([k]) => `param:${k}` === mode)[2]}
            onChange={(e) => onChange(`${mode.slice(6)}:${e.target.value}`)}
          />
        )}
      </div>
      {mode === "__custom" && <ConditionBuilder tree={tree} onChange={(t, cond) => { setTree(t); onChange(cond); }} />}
      {mode === "__custom" && onSaveAs && (saving === null
        ? <button type="button" className="border-0 bg-transparent p-0 text-ui-sm whitespace-nowrap text-brand-fg hover:underline" style={{ alignSelf: "flex-start" }} onClick={() => setSaving("")}>Save as a reusable policy…</button>
        : (
          <div className="list-row flex items-center gap-2">
            <input autoFocus value={saving} onChange={(e) => setSaving(e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_"))} placeholder="policy_name" style={{ maxWidth: 220 }} aria-label="Policy name" />
            <Button size="sm" variant="primary" disabled={!/^[a-z][a-z0-9_]*$/.test(saving)} onClick={async () => { if (await onSaveAs(saving, value)) setSaving(null); }}>Save policy</Button>
            <Button size="sm" onClick={() => setSaving(null)}>Cancel</Button>
          </div>
        ))}
      {mode === "__list" && (
        <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5" style={{ paddingLeft: 16, borderLeft: "2px solid var(--color-line)" }}>
          {value.map((item, i) => (
            <div key={i} className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ alignItems: "flex-start" }}>
              <div className="flex-1 min-w-0"><PolicyPicker value={item} onChange={(v) => onChange(value.map((x, j) => (j === i ? v : x)))} policies={policies} rules={rules} allowNull={false} allowList={false} explain={false} /></div>
              <IconButton icon="trash" label="Remove" onClick={() => onChange(value.filter((_, j) => j !== i))} disabled={value.length <= 1} />
            </div>
          ))}
          <Button size="sm" onClick={() => onChange([...value, "authenticated"])}><Icon name="plus" />Add another</Button>
        </div>
      )}
      {explain && !(typeof value === "string" && value.endsWith(":")) && <PolicyTry value={value ?? null} policies={rules} names={policies} />}
    </div>
  );
}
