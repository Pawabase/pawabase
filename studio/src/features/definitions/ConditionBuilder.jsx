// Policy conditions edited as rules and groups instead of JSON.
//
// A condition is `true`/`false`, a shorthand (`{"role": "admin"}`), a
// comparison (`{"eq": ["$record.owner_id", "$auth.user_id"]}`), a check
// (`{"exists": "$input.email"}`), or a group (`all` / `any` / `not`). The
// builder parses whatever it is given into that tree and writes it back;
// anything it does not recognise is kept as a raw JSON rule, never dropped.
import { Button, IconButton, JsonInput, Segmented, Select } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";

// [op, label, placeholder, group]; list-like ones take several values separated by commas
const SHORTHANDS = [
  ["authenticated", "Is signed in", null, "The caller"],
  ["role", "Has role", "admin, editor", "The caller"],
  ["permission", "Has permission", "posts.write", "The caller"],
  ["aal", "Signed in with a second factor", null, "The caller"],
  ["kind", "Caller kind is", "user", "The caller"],
  ["owner", "Owns the record (field)", "owner_id", "The record"],
  ["org", "Record is in their organization (field)", "org_id", "Their organization"],
  ["org_role", "Has organization role", "admin, owner", "Their organization"],
  ["org_permission", "Has organization permission", "invoices.write", "Their organization"],
  ["team", "Is in team", "finance, ops", "Their organization"],
  ["service", "Uses a secret key (your servers)", null, "Their key"],
  ["scope", "Key has scope", "resource:write", "Their key"],
];
const LISTS = ["role", "permission", "org_role", "org_permission", "team"];
const TEXT_ARGS = ["role", "permission", "scope", "kind", "owner", "org", "org_role", "org_permission", "team"];
const SHORTHAND_KEYS = SHORTHANDS.map(([k]) => k);

export const OPERATORS = [
  ["eq", "equals"], ["ne", "does not equal"], ["gt", ">"], ["gte", "≥"], ["lt", "<"], ["lte", "≤"],
  ["in", "is one of"], ["not_in", "is not one of"], ["contains", "contains"],
  ["starts_with", "starts with"], ["ends_with", "ends with"], ["matches", "matches regex"],
];
const BINARY = OPERATORS.map(([k]) => k);
const UNARY = [["exists", "exists"], ["truthy", "is set / true"], ["empty", "is empty"]];

const PATHS = [
  "$auth.user_id", "$auth.email", "$auth.roles", "$auth.permissions", "$auth.kind", "$auth.aal",
  "$auth.org_id", "$auth.org_role", "$auth.org_permissions", "$auth.org_teams",
  "$record.id", "$record.owner_id", "$record.user_id", "$record.org_id", "$input.",
  "$request.ip", "$request.method", "$request.path", "$request.params.", "$request.query.",
  "$credential.is_service", "$credential.scopes", "$credential.key_id", "$env", "$now",
];

let uid = 0;
const id = () => ++uid;

// ── parse / serialise ─────────────────────────────────────────────────────

/** The names every project has, as the rule they stand for, so they can be edited like any other. */
const NAMED = { public: true, authenticated: { authenticated: true }, owner: { owner: "owner_id" }, service: false };

function parse(cond) {
  if (typeof cond === "string" && cond in NAMED) return parse(NAMED[cond]);
  if (cond === true || cond === false) return { id: id(), t: "const", value: cond };
  if (cond && typeof cond === "object" && !Array.isArray(cond) && Object.keys(cond).length === 1) {
    const [[op, arg]] = Object.entries(cond);
    if ((op === "all" || op === "any") && Array.isArray(arg)) return { id: id(), t: "group", mode: op, children: arg.map(parse) };
    if (op === "not") {
      if (arg && typeof arg === "object" && Array.isArray(arg.any)) return { id: id(), t: "group", mode: "none", children: arg.any.map(parse) };
      return { id: id(), t: "group", mode: "none", children: [parse(arg)] };
    }
    if (SHORTHAND_KEYS.includes(op)) return { id: id(), t: "short", op, arg };
    if (BINARY.includes(op) && Array.isArray(arg) && arg.length === 2) return { id: id(), t: "compare", op, left: arg[0], right: arg[1] };
    if (UNARY.some(([k]) => k === op)) return { id: id(), t: "check", op, path: arg };
  }
  return { id: id(), t: "raw", value: cond };
}

export function toTree(cond) {
  const node = parse(cond ?? true);
  if (node.t === "group") return node;
  if (node.t === "const" && node.value === true) return { id: id(), t: "group", mode: "all", children: [] };
  return { id: id(), t: "group", mode: "all", children: [node] };
}

function write(node) {
  switch (node.t) {
    case "const": return node.value;
    case "short": return { [node.op]: node.arg };
    case "compare": return { [node.op]: [node.left, node.right] };
    case "check": return { [node.op]: node.path };
    case "raw": return node.value;
    case "group": {
      const kids = node.children.map(write);
      if (node.mode === "none") return { not: kids.length === 1 ? kids[0] : { any: kids } };
      return { [node.mode]: kids };
    }
    default: return true;
  }
}

/** The condition a tree stands for, with single-child groups flattened. */
export function fromTree(root) {
  if (root.children.length === 0) return root.mode === "any" ? false : true;
  if (root.children.length === 1 && root.mode !== "none") return write(root.children[0]);
  return write(root);
}

// Operands: `$paths` stay strings; numbers, booleans and null become values.
function readOperand(text, list) {
  if (list) return text.split(",").map((t) => readOperand(t.trim())).filter((v) => v !== "");
  const t = text.trim();
  if (t.startsWith("$")) return t;
  if (t === "true") return true;
  if (t === "false") return false;
  if (t === "null") return null;
  if (t !== "" && !Number.isNaN(Number(t))) return Number(t);
  return text;
}

function showOperand(value) {
  if (Array.isArray(value)) return value.map(showOperand).join(", ");
  if (value === null) return "null";
  return value === undefined ? "" : String(value);
}

// ── editor ────────────────────────────────────────────────────────────────

const RULE_GROUPS = [
  ...["The caller", "The record", "Their organization", "Their key"].map((group) => [group, SHORTHANDS.filter((x) => x[3] === group).map(([k, label]) => [`short:${k}`, label])]),
  ["Any value", [["compare", "Compare two values…"], ["check", "Check one value…"], ["const:false", "Nobody (always deny)"]]],
];
const RULE_TYPES = RULE_GROUPS.flatMap(([, items]) => items);

function blankRule(type) {
  const [t, op] = type.split(":");
  if (t === "short") {
    const defaults = { authenticated: true, service: true, aal: "aal2", owner: "owner_id", org: "org_id" };
    return { id: id(), t: "short", op, arg: defaults[op] ?? "" };
  }
  if (t === "compare") return { id: id(), t: "compare", op: "eq", left: "$record.user_id", right: "$auth.user_id" };
  if (t === "check") return { id: id(), t: "check", op: "exists", path: "$input." };
  if (t === "const") return { id: id(), t: "const", value: false };
  return { id: id(), t: "short", op: "authenticated", arg: true };
}

function typeOf(node) {
  if (node.t === "short") return `short:${node.op}`;
  if (node.t === "const") return `const:${node.value}`;
  return node.t;
}

function Rule({ node, onChange, onRemove }) {
  const type = typeOf(node);
  const extra = node.t === "raw" ? [["raw", "Custom (JSON)"]] : node.t === "const" && node.value ? [["const:true", "Anyone (always allow)"]] : [];
  return (
    <div className="cond-rule flex items-center gap-2 bg-surface border border-line rounded-sm p-[6px_6px_6px_8px] flex-wrap [&_>_[data-popover]]:w-auto [&_>_[data-popover]]:min-w-[170px] [&_>_input]:flex-1 [&_>_input]:min-w-[120px] [&_>_input]:w-auto [&_.op-select]:min-w-[130px] [&_.op-select]:flex-none">
      <Select value={type} onChange={(e) => onChange(blankRule(e.target.value))} aria-label="Rule type">
        {extra.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
        {RULE_GROUPS.map(([group, items]) => <optgroup key={group} label={group}>{items.map(([v, label]) => <option key={v} value={v}>{label}</option>)}</optgroup>)}
      </Select>
      {node.t === "short" && TEXT_ARGS.includes(node.op) && (
        <input
          value={showOperand(node.arg)}
          placeholder={SHORTHANDS.find(([k]) => k === node.op)[2]}
          onChange={(e) => {
            const text = e.target.value;
            const arg = LISTS.includes(node.op) && text.includes(",") ? text.split(",").map((s) => s.trim()) : text;
            onChange({ ...node, arg });
          }}
        />
      )}
      {node.t === "short" && node.op === "authenticated" && (
        <Select className="op-select" menuWidth={190} value={String(node.arg !== false)} onChange={(e) => onChange({ ...node, arg: e.target.value === "true" })} aria-label="Authentication required">
          <option value="true">yes</option>
          <option value="false">no (anonymous)</option>
        </Select>
      )}
      {node.t === "compare" && (
        <>
          <input list="pb-cond-paths" value={showOperand(node.left)} placeholder="$record.user_id" onChange={(e) => onChange({ ...node, left: readOperand(e.target.value) })} />
          <Select className="op-select" menuWidth={220} value={node.op} onChange={(e) => onChange({ ...node, op: e.target.value })} aria-label="Comparison operator">
            {OPERATORS.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
          </Select>
          <input
            list="pb-cond-paths"
            value={showOperand(node.right)}
            placeholder={node.op === "in" || node.op === "not_in" ? "a, b, c" : "$auth.user_id or a value"}
            onChange={(e) => onChange({ ...node, right: readOperand(e.target.value, node.op === "in" || node.op === "not_in") })}
          />
        </>
      )}
      {node.t === "check" && (
        <>
          <input list="pb-cond-paths" value={showOperand(node.path)} placeholder="$input.email" onChange={(e) => onChange({ ...node, path: e.target.value })} />
          <Select className="op-select" menuWidth={190} value={node.op} onChange={(e) => onChange({ ...node, op: e.target.value })} aria-label="Check operator">
            {UNARY.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
          </Select>
        </>
      )}
      {node.t === "raw" && (
        <div style={{ flex: "1 1 100%" }}><JsonInput value={node.value} rows={3} onChange={(value) => onChange({ ...node, value })} /></div>
      )}
      <IconButton icon="x" label="Remove rule" onClick={onRemove} />
    </div>
  );
}

const MODES = [["all", "All of"], ["any", "Any of"], ["none", "None of"]];
const JOIN = { all: "and", any: "or", none: "or" };

function Group({ node, onChange, onRemove, depth = 0, emptyText }) {
  const set = (children) => onChange({ ...node, children });
  return (
    <div className="cond-group rounded-sm bg-canvas border border-line p-3 flex flex-col gap-2 [&_.cond-group]:bg-surface [&_.cond-group_.cond-rule]:bg-canvas">
      <div className="cond-head flex items-center gap-2 flex-wrap text-ui text-muted font-medium-plus">
        <Segmented options={MODES} value={node.mode} onChange={(mode) => onChange({ ...node, mode })} />
        <span>these rules pass</span>
        <span className="flex-1 min-w-0" />
        {onRemove && <IconButton icon="trash" label="Remove group" onClick={onRemove} />}
      </div>
      {node.children.length === 0 && <div className="text-xs font-book text-muted leading-[1.45]" style={{ padding: "2px 4px" }}>{emptyText || (node.mode === "any" ? "No rules: nobody passes." : "No rules: everyone passes.")}</div>}
      {node.children.map((child, i) => (
        <div key={child.id} className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5">
          {i > 0 && <span className="cond-join text-2xs font-extrabold uppercase tracking-[0.08em] text-brand pl-2.5">{JOIN[node.mode]}</span>}
          {child.t === "group" ? (
            <Group depth={depth + 1} node={child} onChange={(c) => set(node.children.map((x) => (x.id === child.id ? c : x)))} onRemove={() => set(node.children.filter((x) => x.id !== child.id))} />
          ) : (
            <Rule node={child} onChange={(c) => set(node.children.map((x) => (x.id === child.id ? { ...c, id: child.id } : x)))} onRemove={() => set(node.children.filter((x) => x.id !== child.id))} />
          )}
        </div>
      ))}
      <div className="cond-actions flex gap-1.5">
        <Button size="sm" variant="soft" onClick={() => set([...node.children, blankRule("short:authenticated")])}><Icon name="plus" />Rule</Button>
        {depth < 2 && <Button size="sm" variant="ghost" onClick={() => set([...node.children, { id: id(), t: "group", mode: "any", children: [] }])}><Icon name="plus" />Group</Button>}
      </div>
    </div>
  );
}

/**
 * Edit a condition. `tree` state lives in the parent (see `toTree`) so rule
 * ids survive re-renders; `onChange(tree, condition)` reports both.
 */
export function ConditionBuilder({ tree, onChange, emptyText }) {
  return (
    <>
      <Group node={tree} onChange={(t) => onChange(t, fromTree(t))} emptyText={emptyText} />
      <datalist id="pb-cond-paths">{PATHS.map((p) => <option key={p} value={p} />)}</datalist>
    </>
  );
}
