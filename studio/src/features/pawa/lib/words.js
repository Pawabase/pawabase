// Pawa's changes in words: what each kind is called, its icon, and where in Studio it is shown.
export const KIND = {
  tables: ["table", "table", (name) => `/tables?table=${encodeURIComponent(name)}`],
  rows: ["table", "rows", (name) => `/tables?table=${encodeURIComponent(name)}`],
  sql: ["terminal", "SQL"],
  policies: ["policies", "policy", () => "/policies"],
  roles: ["users", "role", () => "/users"],
  users: ["users", "user", () => "/users"],
  auth: ["users", "sign-in setting", () => "/users"],
  settings: ["settings", "setting", () => "/settings"],
  functions: ["functions", "function", (name) => `/functions?name=${encodeURIComponent(name)}`],
  triggers: ["schedules", "trigger", () => "/functions?view=schedules"],
  secrets: ["keys", "variable", () => "/functions?view=values"],
  buckets: ["buckets", "bucket", () => "/storage"],
  webhooks: ["webhooks", "webhook", () => "/webhooks"],
  incoming: ["inbound-hooks", "incoming webhook", () => "/webhooks"],
  channels: ["realtime", "channel", () => "/realtime"],
  mail: ["mail", "email", () => "/mail"],
  keys: ["keys", "key", () => "/settings?section=keys"],
  project: ["org", "project", () => "/settings"],
};
const kindOf = (kind) => KIND[kind] || ["layers", kind];
export const iconOf = (kind) => kindOf(kind)[0];
export const nounOf = (kind) => kindOf(kind)[1];
export const placeOf = (kind, name) => kindOf(kind)[2]?.(name) ?? null;

export const VERB = { create: "Add", update: "Change", delete: "Remove", run: "Run" };
export const DONE = { create: "Added", update: "Changed", delete: "Removed", run: "Ran" };

/** One described line of a change, sorted into what it is: a column, an operation of the API, a warning, or a plain note. */
export function readLine(line) {
  const column = line.match(/^([+~-]) ([A-Za-z0-9_]+)(?: \((.*)\))?(.*)$/);
  if (column) {
    const [type = "", ...rest] = (column[3] || "").split(", ");
    return { kind: "column", sign: column[1], name: column[2], type, extra: [rest.join(", "), column[4].trim().replace(/^\((.*)\)$/, "$1")].filter(Boolean).join(" · ") };
  }
  const api = line.match(/^api ([a-z_]+): (on, (.*)|off)$/);
  if (api) return { kind: "api", op: api[1], who: api[2] === "off" ? "off" : api[3] };
  if (line.startsWith("warning:")) return { kind: "warning", text: line.slice(8).trim() };
  return { kind: "note", text: line };
}

/** Events as they are drawn: steps that follow each other become one group. */
export function grouped(events) {
  const out = [];
  for (const event of events) {
    const last = out.at(-1);
    if (event.type === "step" && last?.type === "steps") last.steps.push(event.text);
    else if (event.type === "step") out.push({ type: "steps", steps: [event.text] });
    else out.push(event);
  }
  return out;
}
