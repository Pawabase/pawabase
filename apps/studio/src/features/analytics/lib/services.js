// Turns a service's routes (``GET /v1/breakdown/routes`` and ``/v1/breakdown?service=``) into what its page talks about: tables, buckets, tools.

/** ``"tablo GET /rest/v1/orders/:id"`` → its service, method and path. */
export function routeOf(name) {
  const [service, method, ...rest] = String(name).split(" ");
  return { service, method, path: rest.join(" ") };
}

/** What a call to a table does, in the words of someone using it. */
export const ACTIONS = [["list", "List"], ["read", "Read one"], ["create", "Create"], ["update", "Update"], ["delete", "Delete"]];
export const isRead = (action) => action === "list" || action === "read";

/** ``GET /rest/v1/orders/:id`` → ``{ table: "orders", action: "read" }``. Nothing for Studio's own calls and for paths that lead nowhere. */
export function tableCall(name) {
  const { method, path } = routeOf(name);
  const [, rest, version, table, ...after] = path.split("/");
  if (rest !== "rest" || !/^v\d+$/.test(version || "") || !table || table === "manage") return null;
  const one = after.length > 0;
  const action = method === "GET" || method === "HEAD" ? (one ? "read" : "list") : method === "POST" ? "create" : method === "DELETE" ? "delete" : "update";
  return { table, action };
}

const LISTED = new Set(["public", "sign", "signed", "authenticated", "info"]);
/** ``PUT /storage/v1/object/photos/…`` → ``{ bucket: "photos", action: "upload" }``. */
export function fileCall(name) {
  const { method, path } = routeOf(name);
  const parts = path.split("/").filter(Boolean);
  if (parts.includes("manage")) return null;
  const at = parts[0] === "files" ? 2 : parts[0] === "storage" ? 3 : 0;
  if (!at) return null;
  const bucket = LISTED.has(parts[at]) ? parts[at + 1] : parts[at];
  if (!bucket || bucket.startsWith(":")) return null;
  const object = parts[0] === "files" || parts[2] === "object";
  const action = !object ? "other" : method === "GET" || method === "HEAD" ? "download" : method === "DELETE" ? "delete" : "upload";
  return { bucket, action };
}

/** The parts of the project that share a service with mail, by the first word of the address. */
const TOOLS = { mail: "Mail", mcp: "MCP server", docs: "API reference", status: "Status page", dashboards: "Dashboards", ops: "Project tools", hooks: "Mail reports" };
export const toolCall = (name) => {
  const { path } = routeOf(name);
  return { tool: TOOLS[path.split("/")[1]] || "Other" };
};

const add = (into, values) => values.forEach((v, i) => { into[i] = (into[i] || 0) + v; });
export const sum = (values) => values.reduce((n, v) => n + v, 0);

/** Routes gathered under one name each (*key* reads a route's group, or nothing to leave it out), with their numbers over time added up. */
export function gather(routes, key) {
  const groups = new Map();
  for (const route of routes) {
    const name = key(route.name);
    if (!name) continue;
    if (!groups.has(name)) groups.set(name, { key: name, n: [], refused: [], failed: [], bytes_in: [], bytes_out: [] });
    const group = groups.get(name);
    for (const field of ["n", "refused", "failed", "bytes_in", "bytes_out"]) add(group[field], route[field]);
  }
  return [...groups.values()].sort((a, b) => sum(b.n) - sum(a.n) || a.key.localeCompare(b.key));
}

/** One chart point per moment: ``{ t, <group>: number, … }``. *field* picks which number. */
export const pointsOf = (times, groups, field = "n") => times.map((t, i) => ({ t, ...Object.fromEntries(groups.map((g) => [g.key, g[field][i] || 0])) }));

/** One row per table: how much it is read and written, how fast it answers and how much it sends. Times are averaged by the number of calls. */
export function tablesOf(rows, known) {
  const tables = new Map();
  for (const row of rows) {
    const call = tableCall(row.name);
    if (!call || (known && !known.has(call.table))) continue;
    if (!tables.has(call.table)) tables.set(call.table, { table: call.table, n: 0, errors: 0, refused: 0, bytes: 0, spent: 0, p95: 0, actions: {} });
    const t = tables.get(call.table);
    t.n += row.n;
    t.errors += row.errors;
    t.refused += row.client_errors;
    t.bytes += row.bytes_out;
    t.spent += row.avg_ms * row.n;
    t.p95 = Math.max(t.p95, row.p95_ms);
    t.actions[call.action] = (t.actions[call.action] || 0) + row.n;
  }
  return [...tables.values()]
    .map((t) => ({ ...t, avg: t.n ? t.spent / t.n : 0, reads: sum(Object.entries(t.actions).filter(([a]) => isRead(a)).map(([, n]) => n)) }))
    .sort((a, b) => b.n - a.n || a.table.localeCompare(b.table));
}

/** Counts by the hour of the day where the reader is: 24 numbers. */
export function byHour(hours) {
  const day = Array(24).fill(0);
  for (const { t, n } of hours) day[new Date(t).getHours()] += n;
  return day;
}
