/** Policies as the editor holds them, and as the server stores them (`crates/kernel/src/policy.rs`). What the editor cannot draw it keeps as JSON. */

export type Condition = boolean | string | { [key: string]: unknown };

export const COMPARE = {
  eq: "is", ne: "is not", gt: "is more than", gte: "is at least", lt: "is less than", lte: "is at most", in: "is one of", not_in: "is none of",
  contains: "contains", starts_with: "starts with", ends_with: "ends with", matches: "matches pattern", exists: "is filled in", missing: "is empty",
} as const;
export type Compare = keyof typeof COMPARE;
/** What a rule looks at: the record's field, what was sent, or something about the caller. */
export type Side = "record" | "input" | "auth";
export type Value = { from: "text" | "record" | "auth" | "now"; text: string };

export type Item =
  | { kind: "anyone" | "nobody" | "signed_in" | "signed_out" }
  | { kind: "owner" | "org"; field: string }
  | { kind: "role" | "permission" | "org_role" | "org_permission" | "team"; names: string[] }
  | { kind: "policy"; name: string }
  | { kind: "rule"; side: Side; field: string; compare: Compare; value: Value }
  | { kind: "group"; group: Group }
  | { kind: "json"; json: Condition };
export type Kind = Item["kind"];
export type Entry = Item & { not?: boolean };
export type Group = { match: "all" | "any"; items: Entry[] };

const NAMED = { role: "role", permission: "permission", org_role: "org_role", org_permission: "org_permission", team: "team" } as const;
const CALLER = ["user_id", "email", "org_id", "org_role", "kind", "aal"];

/** A typed-in value as JSON: numbers and yes/no as such, everything else text. Quotes keep a number text. */
export function literal(text: string): unknown {
  const t = text.trim();
  if (t === "true") return true;
  if (t === "false") return false;
  if (t === "null") return null;
  if (/^-?\d+(\.\d+)?$/.test(t) && String(Number(t)) === t) return Number(t);
  if (/^".*"$/.test(t)) { try { return JSON.parse(t) as string; } catch { return t; } }
  return t.startsWith("$") ? `$${t}` : t;
}
function spell(value: unknown): string {
  if (typeof value !== "string") return String(value);
  const plain = value.startsWith("$$") ? value.slice(1) : value;
  return literal(plain) === value ? plain : JSON.stringify(plain);
}

export function toCondition(group: Group): Condition {
  const items = group.items.map(itemToCondition);
  if (items.length === 0) return group.match === "all";
  return items.length === 1 ? items[0]! : { [group.match]: items };
}
function itemToCondition(entry: Entry): Condition {
  const made = bare(entry);
  return entry.not ? { not: made } : made;
}
function bare(item: Entry): Condition {
  switch (item.kind) {
    case "anyone": return true;
    case "nobody": return false;
    case "signed_in": return { authenticated: true };
    case "signed_out": return { authenticated: false };
    case "owner": return { owner: item.field || "owner_id" };
    case "org": return { org: item.field || "org_id" };
    case "role": case "permission": case "org_role": case "org_permission": case "team": return { [item.kind]: item.names };
    case "policy": return item.name;
    case "group": return { [item.group.match]: item.group.items.map(itemToCondition) };
    case "json": return item.json;
    case "rule": {
      const left = `$${item.side}.${item.field}`;
      if (item.compare === "exists") return { exists: left };
      if (item.compare === "missing") return { not: { exists: left } };
      if (item.compare === "in" || item.compare === "not_in") return { [item.compare]: [left, item.value.from === "text" ? item.value.text.split(",").map((t) => t.trim()).filter(Boolean).map(literal) : operand(item.value)] };
      // a pattern is always text
      if (item.compare === "matches") return { matches: [left, item.value.text] };
      return { [item.compare]: [left, operand(item.value)] };
    }
  }
}
function operand(value: Value): unknown {
  return value.from === "now" ? "$now" : value.from === "text" ? literal(value.text) : `$${value.from}.${value.text}`;
}

export function toGroup(condition: Condition): Group {
  if (typeof condition === "object" && condition !== null) {
    for (const match of ["all", "any"] as const) if (Array.isArray(condition[match])) return { match, items: (condition[match] as Condition[]).map(toItem) };
  }
  return { match: "all", items: [toItem(condition)] };
}
function toItem(condition: Condition): Entry {
  const json: Entry = { kind: "json", json: condition };
  if (typeof condition === "boolean") return { kind: condition ? "anyone" : "nobody" };
  if (typeof condition === "string") return condition === "public" ? { kind: "anyone" } : condition === "authenticated" ? { kind: "signed_in" } : condition === "owner" ? { kind: "owner", field: "owner_id" } : { kind: "policy", name: condition };
  if (!condition || typeof condition !== "object" || Array.isArray(condition)) return json;
  const keys = Object.keys(condition);
  if (keys.length !== 1) return json;
  const key = keys[0]!;
  const arg = condition[key];
  if (key === "not") {
    const inner = toItem(arg as Condition);
    if (inner.not || inner.kind === "json") return json;
    if (inner.kind === "rule" && inner.compare === "exists") return { ...inner, compare: "missing" };
    return { ...inner, not: true };
  }
  if ((key === "all" || key === "any") && Array.isArray(arg)) return { kind: "group", group: { match: key, items: (arg as Condition[]).map(toItem) } };
  if (key === "authenticated" && typeof arg === "boolean") return { kind: arg ? "signed_in" : "signed_out" };
  if ((key === "owner" || key === "org") && (arg === true || typeof arg === "string")) return { kind: key, field: arg === true ? `${key}_id` : arg };
  if (key in NAMED) { const names = Array.isArray(arg) ? arg : [arg]; return names.every((name) => typeof name === "string") ? { kind: key as keyof typeof NAMED, names: names as string[] } : json; }
  if (key === "policy" && typeof arg === "string") return { kind: "policy", name: arg };
  const path = (value: unknown): { side: Side; field: string } | null => { const found = typeof value === "string" ? /^\$(record|input|auth)\.(.+)$/.exec(value) : null; return found ? { side: found[1] as Side, field: found[2]! } : null; };
  if (key === "exists") { const left = path(arg); return left ? { kind: "rule", ...left, compare: "exists", value: { from: "text", text: "" } } : json; }
  if (key in COMPARE && Array.isArray(arg) && arg.length === 2) {
    const [left, right] = [path(arg[0]), arg[1] as unknown];
    if (!left) return json;
    const rule = (value: Value): Entry => ({ kind: "rule", ...left, compare: key as Compare, value });
    if (right === "$now") return rule({ from: "now", text: "" });
    if (typeof right === "string" && right.startsWith("$") && !right.startsWith("$$")) { const other = path(right); return other && other.side !== "input" ? rule({ from: other.side, text: other.field }) : json; }
    if (Array.isArray(right)) return (key === "in" || key === "not_in") && right.every((v) => typeof v !== "object" && !String(v).includes(",")) ? rule({ from: "text", text: right.map(spell).join(", ") }) : json;
    if (right !== null && typeof right === "object") return json;
    if (key === "matches") return typeof right === "string" ? rule({ from: "text", text: right }) : json;
    return rule({ from: "text", text: spell(right) });
  }
  return json;
}

/** One line a person can read. */
export function describe(condition: Condition | undefined): string {
  if (condition === undefined || condition === false) return "Nobody";
  const group = toGroup(condition);
  return group.items.map(sayItem).join(group.match === "all" ? " and " : " or ") || "Anyone";
}
function sayItem(item: Entry): string {
  const text = say(item);
  return item.not ? `not (${text})` : text;
}
function say(item: Entry): string {
  switch (item.kind) {
    case "anyone": return "Anyone";
    case "nobody": return "Nobody";
    case "signed_in": return "Signed in";
    case "signed_out": return "Not signed in";
    case "owner": return "Owner";
    case "org": return "Same organisation";
    case "role": return `Role ${item.names.join(" or ")}`;
    case "permission": return `Permission ${item.names.join(" and ")}`;
    case "org_role": return `Organisation ${item.names.join(" or ")}`;
    case "org_permission": return `Organisation permission ${item.names.join(" and ")}`;
    case "team": return `Team ${item.names.join(" or ")}`;
    case "policy": return item.name;
    case "group": return `(${item.group.items.map(sayItem).join(item.group.match === "all" ? " and " : " or ")})`;
    case "json": return "Custom rule";
    case "rule": {
      const field = item.side === "auth" ? `their ${item.field}` : item.field;
      if (item.compare === "exists" || item.compare === "missing") return `${field} ${COMPARE[item.compare]}`;
      const value = item.value.from === "now" ? "now" : item.value.from === "auth" ? `their ${item.value.text}` : item.value.text;
      return `${field} ${COMPARE[item.compare]} ${value}`;
    }
  }
}
export { CALLER };
