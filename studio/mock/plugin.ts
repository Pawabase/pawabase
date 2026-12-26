/** Answers for the backend while Studio is built, from memory (`npm run dev:mock`). Sign in with any email and password. */
import type { IncomingMessage, ServerResponse } from "node:http";
import type { Plugin } from "vite";
import * as db from "./data.ts";
import type { Any } from "./data.ts";

type Ask = { params: string[]; query: URLSearchParams; body: any; request: IncomingMessage; response: ServerResponse };
type Answer = (ask: Ask) => unknown;
class Refused extends Error { constructor(readonly status: number, readonly code: string, message: string, readonly details?: unknown) { super(message); } }
const missing = () => new Refused(404, "not_found", "There is no such thing.");

const page = (list: Any[], query: URLSearchParams) => { const n = Number(query.get("page")) || 1; const per = Math.min(200, Number(query.get("per_page")) || 25); return { data: list.slice((n - 1) * per, n * per), page: n, per_page: per, total: list.length }; };
/** Keeps what matches each filter that was sent. */
const where = (list: Any[], query: URLSearchParams, tests: Record<string, (row: Any, value: string) => boolean>) => list.filter((row) => Object.entries(tests).every(([name, test]) => { const value = query.get(name); return !value || test(row, value); }));
const has = (...names: string[]) => (row: Any, value: string) => names.some((name) => String(row[name] ?? "").toLowerCase().includes(value.toLowerCase()));
const same = (name: string) => (row: Any, value: string) => String(row[name]) === value;
const find = (list: Any[], name: string, value: string) => list.find((row) => String(row[name]) === value) ?? (() => { throw missing(); })();
const drop = (list: Any[], name: string, value: string) => { const at = list.findIndex((row) => String(row[name]) === value); if (at < 0) throw missing(); list.splice(at, 1); };
const word = (n: number) => Array.from({ length: n }, () => "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"[Math.floor(Math.random() * 56)]).join("");
const token = () => ({ access_token: `mock.${word(24)}`, expires_in: 3600, admin: { id: "a1", email: "ada@example.com" } });
const said = (condition: unknown) => JSON.stringify(condition);
const usedBy = (name: string) => [
  ...db.tables.flatMap((table) => Object.entries(table.settings.operations).filter(([, rule]) => said(rule).includes(`"${name}"`)).map(([operation]) => `${table.name}.${operation}`)),
  ...db.buckets.flatMap((bucket) => Object.entries(bucket.policies).filter(([, rule]) => rule === name).map(([action]) => `files:${bucket.name}.${action}`)), ...db.policies.filter((policy) => policy.name !== name && said(policy.condition).includes(`"${name}"`)).map((policy) => `policy:${policy.name}`),
];
const info = (table: Any) => ({ ...table, rows: db.rows[table.name]!.length, bytes: 16_384 + db.rows[table.name]!.length * 420 });
const matches = (row: Any, field: string, text: string) => {
  const at = text.indexOf(".");
  const [op, value] = at < 0 ? ["eq", text] : [text.slice(0, at), text.slice(at + 1)];
  const mine = row[field];
  const order = typeof mine === "number" || /^-?[\d.]+$/.test(String(mine)) ? Number(mine) - Number(value) : String(mine ?? "").localeCompare(value);
  switch (op) {
    case "neq": return String(mine) !== value; case "gt": return order > 0; case "gte": return order >= 0; case "lt": return order < 0; case "lte": return order <= 0;
    case "ilike": case "like": return String(mine ?? "").toLowerCase().includes(value.replaceAll("*", "").toLowerCase());
    case "in": return value.split(",").map((v) => v.trim()).includes(String(mine)); case "is": return String(mine) === value; case "isnot": return String(mine) !== value;
    default: return String(mine) === value;
  }
};
const run = (target: string, by: string) => { const made: Any = { ...db.runs.find((one) => one.kind === "job" && one.state === "done")!, id: db.uuid(), target, started_by: by, created_at: db.ago(0), finished_at: db.ago(0) }; db.runs.unshift(made); return { id: made.id }; };
const check = (source: string) => { const lines = source.split("\n"); const at = lines.findIndex((line) => line.includes("syntax error")); return at < 0 ? [] : [{ line: at + 1, column: 1, message: "Expected a statement here." }]; };

const routes: [string, RegExp, Answer][] = [];
/** `:name` in a path is one piece of it, `*` the rest. */
const on = (method: string, path: string, answer: Answer) => routes.push([method, new RegExp(`^${path.replace(/:\w+/g, "([^/]+)").replace("*", "(.+)")}$`), answer]);

on("GET", "/auth/v1/studio/state", () => ({ ready: true }));
on("POST", "/auth/v1/studio/token", ({ body }) => { if (body.password === "wrong") throw new Refused(401, "invalid_credentials", "The email or password is wrong."); return token(); });
on("POST", "/auth/v1/studio/refresh", token);
on("POST", "/auth/v1/studio/first", token);

on("GET", "/control/v1/overview", () => ({ version: "0.1.0", database: { bytes: 48_234_496, connections: 7, tables: db.tables.length }, users: db.users.length, functions: db.functions.length, files: { count: db.files.length, bytes: db.files.reduce((sum, file) => sum + file.size, 0) }, jobs: { waiting: 3, running: 1, failed_today: db.runs.filter((one) => one.state === "failed").length }, requests: db.minutes() }));
on("GET", "/control/v1/logs", ({ query }) => {
  const found = where(db.logs, query, { q: has("path", "actor", "error"), service: same("service"), method: same("method"), status: (row, value) => String(row.status).startsWith(value[0]!), level: (row, value) => (value === "error" ? row.status >= 500 : value !== "warning" || row.status >= 400), since: (row, value) => row.at >= value });
  const from = query.get("before") ? found.findIndex((row) => row.id === query.get("before")) + 1 : 0;
  const data = found.slice(from, from + (Number(query.get("limit")) || 50));
  return { data, next: from + data.length < found.length ? data.at(-1)!.id : null };
});
on("GET", "/control/v1/keys", () => ({ data: db.keys }));
on("POST", "/control/v1/keys", ({ body }) => { const key = `${body.kind === "secret" ? "pb_sk_" : "pb_pk_"}${word(30)}`; const made = { id: db.uuid(), ...body, shown: body.kind === "secret" ? `${key.slice(0, 12)}…` : key, created_at: db.ago(0), created_by: "ada@example.com" }; db.keys.push(made); return { ...made, key }; });
on("DELETE", "/control/v1/keys/:id", ({ params }) => drop(db.keys, "id", params[0]!));
on("GET", "/control/v1/audit", ({ query }) => page(where(db.audit, query, { action: (row, value) => row.action.startsWith(value), actor: same("actor") }), query));
on("GET", "/control/v1/settings", () => db.project);
on("PATCH", "/control/v1/settings", ({ body }) => Object.assign(db.project, body));

on("GET", "/rest/v1/manage/tables", ({ query }) => page(db.tables.map(info), query));
on("POST", "/rest/v1/manage/tables", ({ body }) => {
  const made = { name: body.name, primary_key: body.columns[0].name, links: body.columns.filter((c: Any) => c.references).map((c: Any) => ({ column: c.name, table: c.references.table, to: c.references.column })), exposed: true, columns: body.columns.map((c: Any) => ({ generated: false, comment: null, default: null, ...c })), settings: { operations: {}, owner_field: null, events: false, search: [], hidden: [], readonly: [], ...body.settings } };
  db.tables.push(made); db.rows[made.name] = []; return info(made);
});
const table = (name: string) => find(db.tables, "name", name);
on("PATCH", "/rest/v1/manage/tables/:table", ({ params, body }) => { const one = table(params[0]!); if (body.rename) { db.rows[body.rename] = db.rows[one.name]!; one.name = body.rename; } if (body.exposed !== undefined) one.exposed = body.exposed; if (body.settings) one.settings = { ...one.settings, ...body.settings }; return info(one); });
on("DELETE", "/rest/v1/manage/tables/:table", ({ params }) => drop(db.tables, "name", params[0]!));
on("POST", "/rest/v1/manage/tables/:table/columns", ({ params, body }) => { const one = table(params[0]!); one.columns.push({ generated: false, comment: null, ...body }); if (body.references) one.links.push({ column: body.name, table: body.references.table, to: body.references.column }); for (const row of db.rows[one.name]!) row[body.name] = null; });
on("PATCH", "/rest/v1/manage/tables/:table/columns/:column", ({ params, body }) => { const { rename, references, ...rest } = body; Object.assign(find(table(params[0]!).columns, "name", params[1]!), rest, rename ? { name: rename } : {}); void references; });
on("DELETE", "/rest/v1/manage/tables/:table/columns/:column", ({ params }) => drop(table(params[0]!).columns, "name", params[1]!));
on("GET", "/rest/v1/manage/tables/:table/indexes", ({ params }) => ({ data: [{ name: `${params[0]}_pkey`, columns: [table(params[0]!).primary_key], unique: true, bytes: 16_384 }, ...(db.indexes[params[0]!] ?? [])] }));
on("POST", "/rest/v1/manage/tables/:table/indexes", ({ params, body }) => { (db.indexes[params[0]!] ??= []).push({ name: `${params[0]}_${body.columns.join("_")}`, bytes: 8192, ...body }); });
on("DELETE", "/rest/v1/manage/tables/:table/indexes/:index", ({ params }) => drop(db.indexes[params[0]!] ?? [], "name", params[1]!));
on("GET", "/rest/v1/manage/policies", ({ query }) => page(db.policies.map((policy) => ({ ...policy, used_by: usedBy(policy.name) })), query));
on("POST", "/rest/v1/manage/policies", ({ body }) => { if (db.policies.some((policy) => policy.name === body.name)) throw new Refused(409, "already_exists", "There is a policy with this name."); db.policies.push({ ...body, updated_at: db.ago(0) }); });
on("POST", "/rest/v1/manage/policies/try", ({ body }) => { const text = said(body.policy); const open = body.policy === true || body.policy === "public"; const staff = (body.caller.roles ?? []).some((role: string) => text.includes(role) || text.includes("staff")); const mine = body.caller.authenticated && /owner|record/.test(text); return open || staff || (body.caller.authenticated && !/role|staff|owner|record/.test(text)) ? { allowed: true } : mine ? { allowed: true, sql: "t.owner_id = $1::text", params: [body.caller.user_id ?? null] } : { allowed: false }; });
on("PATCH", "/rest/v1/manage/policies/:name", ({ params, body }) => void Object.assign(find(db.policies, "name", params[0]!), body));
on("DELETE", "/rest/v1/manage/policies/:name", ({ params }) => { if (usedBy(params[0]!).length) throw new Refused(409, "in_use", "This policy is in use."); drop(db.policies, "name", params[0]!); });
on("GET", "/rest/v1/manage/sql/saved", () => ({ data: db.saved }));
on("POST", "/rest/v1/manage/sql/saved", ({ body }) => { const old = db.saved.find((query) => query.id === body.id); if (old) return Object.assign(old, body); const made = { ...body, id: db.uuid() }; db.saved.push(made); return made; });
on("DELETE", "/rest/v1/manage/sql/saved/:id", ({ params }) => drop(db.saved, "id", params[0]!));
on("POST", "/rest/v1/manage/sql", ({ body }) => {
  const sql = String(body.sql);
  if (/^\s*(insert|update|delete|drop|alter|create|truncate)\b/i.test(sql)) { if (!body.write) throw new Refused(400, "invalid_request", "This query changes data. Allow changes to run it."); return { columns: [], rows: [], count: 1, ms: 4 }; }
  const name = /from\s+"?(\w+)"?/i.exec(sql)?.[1] ?? "";
  if (!db.rows[name]) throw new Refused(400, "invalid_request", `relation "${name}" does not exist`);
  if (/group by/i.test(sql)) return { columns: ["day", "orders", "sales"], rows: Array.from({ length: 14 }, (_, i) => [db.ago(i * 86_400).slice(0, 10), 12 + ((i * 7) % 9), ((i * 7919) % 90_000) + 210_000]), count: 14, ms: 11 };
  const [limit, offset] = [Number(/limit\s+(\d+)/i.exec(sql)?.[1] ?? 500), Number(/offset\s+(\d+)/i.exec(sql)?.[1] ?? 0)];
  const columns = table(name).columns.map((column: Any) => column.name);
  const rows = db.rows[name]!.slice(offset, offset + limit);
  return { columns, rows: rows.map((row) => columns.map((column: string) => row[column])), count: rows.length, ms: 3 };
});
on("GET", "/rest/v1/manage/openapi", () => ({ openapi: "3.1.0", info: { title: "Harvest", version: "1" }, paths: Object.fromEntries(db.tables.filter((one) => one.exposed).map((one) => [`/rest/v1/${one.name}`, { get: {}, post: {} }])) }));
on("GET", "/rest/v1/manage/types", () => db.tables.map((one) => `export type ${one.name} = { ${one.columns.map((column: Any) => `${column.name}: ${column.type === "boolean" ? "boolean" : "string"}`).join("; ")} };`).join("\n"));
on("POST", "/rest/v1/batch", ({ body }) => { for (const one of body) if (one.method === "DELETE") drop(db.rows[one.table]!, table(one.table).primary_key, String(one.id)); return { data: [] }; });
on("GET", "/rest/v1/:table", ({ params, query }) => {
  const one = table(params[0]!);
  if (!one.exposed) throw missing();
  let list = [...db.rows[one.name]!];
  for (const [name, value] of query) { const field = /^filter\[(.+)\]$/.exec(name)?.[1]; if (field) list = list.filter((row) => matches(row, field, value)); }
  const q = query.get("q"); if (q) list = list.filter((row) => has(...one.settings.search)(row, q));
  const sort = query.get("sort");
  if (sort) { const [field, way] = sort.startsWith("-") ? [sort.slice(1), -1] : [sort, 1]; list.sort((a, b) => way * (typeof a[field] === "number" ? a[field] - b[field] : String(a[field] ?? "").localeCompare(String(b[field] ?? ""), undefined, { numeric: true }))); }
  return page(list, query);
});
on("POST", "/rest/v1/:table", ({ params, body }) => { const one = table(params[0]!); for (const column of one.columns) if (!column.nullable && !column.default && body[column.name] === undefined) throw new Refused(422, "validation_failed", `${column.name} is required.`, { field: column.name }); const made = { ...Object.fromEntries(one.columns.map((column: Any) => [column.name, column.name === "id" ? db.uuid() : column.default === "now()" ? db.ago(0) : null])), ...body }; db.rows[one.name]!.unshift(made); return made; });
on("PATCH", "/rest/v1/:table/:id", ({ params, body }) => Object.assign(find(db.rows[params[0]!] ?? [], table(params[0]!).primary_key, params[1]!), body));

on("GET", "/auth/v1/manage/users", ({ query }) => page(where(db.users, query, { q: has("email", "name"), role: (row, value) => row.roles.includes(value), provider: (row, value) => row.identities.some((one: db.Any) => one.provider === value), blocked: same("blocked") }), query));
on("POST", "/auth/v1/manage/users", ({ body }) => { if (db.users.some((one) => one.email === body.email)) throw new Refused(409, "already_exists", "Someone has this email already."); const { password: _, ...rest } = body; const made = { id: db.uuid(), name: null, roles: [], has_password: !!body.password, identities: [], app_metadata: {}, user_metadata: {}, blocked: false, mfa_enabled: false, created_at: db.ago(0), last_sign_in_at: null, ...rest }; db.users.unshift(made); return made; });
on("GET", "/auth/v1/manage/users/:id", ({ params }) => find(db.users, "id", params[0]!));
on("PATCH", "/auth/v1/manage/users/:id", ({ params, body }) => { const { password: _, ...rest } = body; return Object.assign(find(db.users, "id", params[0]!), rest); });
on("DELETE", "/auth/v1/manage/users/:id", ({ params }) => drop(db.users, "id", params[0]!));
on("DELETE", "/auth/v1/manage/users/:id/mfa", ({ params }) => { find(db.users, "id", params[0]!).mfa_enabled = false; });
on("POST", "/auth/v1/manage/users/:id/sign-out", ({ params }) => { find(db.users, "id", params[0]!).last_sign_in_at = null; });
on("GET", "/auth/v1/manage/users/:id/sessions", ({ params }) => ({ data: db.sessions(find(db.users, "id", params[0]!)) }));
on("GET", "/auth/v1/manage/history", ({ query }) => page(where(db.history, query, { user: same("user_id"), kind: same("kind"), success: same("success") }), query));
on("GET", "/auth/v1/manage/roles", ({ query }) => page(db.roles.map((role) => ({ ...role, users: db.users.filter((one) => one.roles.includes(role.key)).length })), query));
on("POST", "/auth/v1/manage/roles", ({ body }) => void db.roles.push(body));
on("PATCH", "/auth/v1/manage/roles/:key", ({ params, body }) => void Object.assign(find(db.roles, "key", params[0]!), body));
on("DELETE", "/auth/v1/manage/roles/:key", ({ params }) => drop(db.roles, "key", params[0]!));
on("GET", "/auth/v1/manage/orgs", ({ query }) => page(where(db.orgs, query, { q: has("name", "slug"), suspended: same("suspended") }).map(({ people, ...one }) => ({ ...one, members: people.length })), query));
on("GET", "/auth/v1/manage/orgs/:id", ({ params }) => { const { people, ...one } = find(db.orgs, "id", params[0]!); return { ...one, members: people.length, people }; });
on("PATCH", "/auth/v1/manage/orgs/:id", ({ params, body }) => void Object.assign(find(db.orgs, "id", params[0]!), body));
on("DELETE", "/auth/v1/manage/orgs/:id", ({ params }) => drop(db.orgs, "id", params[0]!));
on("GET", "/auth/v1/manage/settings", () => db.authSettings);
on("PATCH", "/auth/v1/manage/settings", ({ body }) => Object.assign(db.authSettings, body));
on("GET", "/auth/v1/manage/providers", () => ({ data: db.providers }));
on("PUT", "/auth/v1/manage/providers/:name", ({ params, body }) => { const { client_secret, ...rest } = body; const old = db.providers.find((one) => one.name === params[0]); if (old) Object.assign(old, rest, { configured: true }, client_secret && { has_secret: true }); else db.providers.push({ name: params[0], has_secret: !!client_secret, configured: true, callback_url: `http://localhost:4401/auth/v1/callback/${params[0]}`, ...rest }); });
on("GET", "/auth/v1/manage/templates", () => ({ data: db.templates.map(({ name, subject, changed }) => ({ name, subject, changed })) }));
on("GET", "/auth/v1/manage/templates/:name", ({ params }) => find(db.templates, "name", params[0]!));
on("PUT", "/auth/v1/manage/templates/:name", ({ params, body }) => void Object.assign(find(db.templates, "name", params[0]!), body, { changed: true }));
on("DELETE", "/auth/v1/manage/templates/:name", ({ params }) => void Object.assign(find(db.templates, "name", params[0]!), find(db.firstTemplates, "name", params[0]!), { changed: false }));
on("POST", "/auth/v1/manage/email/test", () => undefined);
on("GET", "/auth/v1/manage/admins", () => ({ data: db.admins }));
on("POST", "/auth/v1/manage/admins", ({ body }) => void db.admins.push({ id: db.uuid(), email: body.email, created_at: db.ago(0), last_sign_in_at: null }));
on("DELETE", "/auth/v1/manage/admins/:id", ({ params }) => drop(db.admins, "id", params[0]!));

const M = "/functions/v1/manage";
const bare = ({ source: _, ...one }: Any) => one;
on("GET", `${M}/functions`, ({ query }) => page(where(db.functions, query, { q: has("name", "description"), access: (row, value) => (value === "roles" ? Array.isArray(row.access) : row.access === value) }).map(bare), query));
on("POST", `${M}/functions`, ({ body }) => { if (db.functions.some((one) => one.name === body.name)) throw new Refused(409, "already_exists", "There is a function with this name."); const made = { admin: false, sql: false, timeout: 30, version: 1, updated_at: db.ago(0), runs_today: 0, failed_today: 0, ...body }; db.functions.push(made); return made; });
on("POST", `${M}/functions/check`, ({ body }) => { const errors = check(body.source); return { ok: !errors.length, errors, packages: [], size: 41_200 }; });
on("GET", `${M}/functions/:name`, ({ params }) => find(db.functions, "name", params[0]!));
on("PATCH", `${M}/functions/:name`, ({ params, body }) => { const one = find(db.functions, "name", params[0]!); if (body.source) { const errors = check(body.source); if (errors.length) throw new Refused(422, "does_not_build", "The code has a problem.", errors); one.version++; } return Object.assign(one, body, { updated_at: db.ago(0) }); });
on("DELETE", `${M}/functions/:name`, ({ params }) => drop(db.functions, "name", params[0]!));
on("GET", `${M}/functions/:name/versions`, ({ params }) => { const { version } = find(db.functions, "name", params[0]!); return { data: Array.from({ length: version }, (_, i) => ({ version: version - i, created_at: db.ago(i * 90_000 + 4000), created_by: "ada@example.com", size: 41_200 - i * 300, live: i === 0 })) }; });
on("POST", `${M}/functions/:name/versions/:version/restore`, () => undefined);
on("POST", `${M}/functions/:name/try`, ({ body }) => ({ status: 200, headers: { "content-type": "application/json" }, body: { ok: true, received: body.body }, logs: [{ level: "info", message: `called with ${JSON.stringify(body.body)}` }], ms: 23 }));
on("GET", `${M}/functions/:name/triggers`, ({ params }) => ({ data: db.triggers.filter((one) => one.function === params[0]) }));
on("POST", `${M}/functions/:name/triggers`, ({ params, body }) => void db.triggers.push({ id: db.uuid(), function: params[0], enabled: true, next_at: body.kind === "schedule" ? db.ago(-3600) : null, last_run: null, ...body }));
on("PATCH", `${M}/functions/:name/triggers/:id`, ({ params, body }) => void Object.assign(find(db.triggers, "id", params[1]!), body));
on("DELETE", `${M}/functions/:name/triggers/:id`, ({ params }) => drop(db.triggers, "id", params[1]!));
on("POST", `${M}/functions/:name/triggers/:id/run`, ({ params }) => run(params[0]!, "schedule"));
on("GET", `${M}/schedules`, ({ query }) => page(db.triggers.filter((one) => one.kind === "schedule"), query));
on("GET", `${M}/values`, () => ({ data: db.values }));
on("PUT", `${M}/values`, ({ body }) => { for (const name of Object.keys(body)) { const old = db.values.find((one) => one.name === name); if (old) old.updated_at = db.ago(0); else db.values.push({ name, updated_at: db.ago(0) }); } });
on("DELETE", `${M}/values/:name`, ({ params }) => drop(db.values, "name", params[0]!));
on("GET", `${M}/runs`, ({ query }) => page(where(db.runs, query, { function: same("target"), state: same("state"), started_by: same("started_by"), since: (row, value) => row.created_at >= value }).map(({ payload: _, result: __, logs: ___, ...one }) => one), query));
on("POST", `${M}/runs/replay-failed`, () => { const failed = db.runs.filter((one) => one.state === "failed"); for (const one of failed) one.state = "waiting"; return { count: failed.length }; });
on("GET", `${M}/runs/:id`, ({ params }) => find(db.runs, "id", params[0]!));
on("POST", `${M}/runs/:id/replay`, ({ params }) => run(find(db.runs, "id", params[0]!).target, "queue"));
on("POST", `${M}/runs/:id/cancel`, ({ params }) => { find(db.runs, "id", params[0]!).state = "cancelled"; });
on("GET", `${M}/stats`, () => Object.fromEntries([["waiting", "waiting"], ["running", "running"], ["failed_today", "failed"], ["done_today", "done"]].map(([name, state]) => [name, db.runs.filter((one) => one.state === state).length])));

const W = "/webhooks/v1/manage";
on("GET", `${W}/outgoing`, ({ query }) => page(where(db.outgoing, query, { q: has("url", "description"), enabled: same("enabled") }), query));
on("POST", `${W}/outgoing`, ({ body }) => { const made = { id: db.uuid(), created_at: db.ago(0), failing_since: null, ...body }; db.outgoing.push(made); return { ...made, secret: `whsec_${word(32)}` }; });
on("PATCH", `${W}/outgoing/:id`, ({ params, body }) => void Object.assign(find(db.outgoing, "id", params[0]!), body));
on("DELETE", `${W}/outgoing/:id`, ({ params }) => drop(db.outgoing, "id", params[0]!));
on("POST", `${W}/outgoing/:id/test`, () => undefined);
on("POST", `${W}/outgoing/:id/rotate`, () => ({ secret: `whsec_${word(32)}` }));
on("GET", `${W}/deliveries`, ({ query }) => page(where(db.deliveries, query, { endpoint: same("endpoint"), state: same("state") }).map(({ payload: _, response: __, ...one }) => one), query));
on("GET", `${W}/deliveries/:id`, ({ params }) => find(db.deliveries, "id", params[0]!));
on("POST", `${W}/deliveries/:id/replay`, ({ params }) => { find(db.deliveries, "id", params[0]!).state = "waiting"; });
on("GET", `${W}/incoming`, ({ query }) => page(where(db.incoming, query, { q: has("name"), kind: same("kind") }), query));
on("POST", `${W}/incoming`, ({ body }) => { const { secret: _, ...rest } = body; db.incoming.push({ ...rest, created_at: db.ago(0), last_at: null }); });
on("PATCH", `${W}/incoming/:name`, ({ params, body }) => { const { secret: _, ...rest } = body; Object.assign(find(db.incoming, "name", params[0]!), rest); });
on("DELETE", `${W}/incoming/:name`, ({ params }) => drop(db.incoming, "name", params[0]!));
on("GET", `${W}/received`, ({ query }) => page(where(db.received, query, { source: same("source"), state: same("state") }).map(({ body: _, headers: __, ...row }) => row), query));
on("GET", `${W}/received/:id`, ({ params }) => find(db.received, "id", params[0]!));
on("POST", `${W}/received/:id/replay`, ({ params }) => { find(db.received, "id", params[0]!).state = "done"; });

const R = "/realtime/v1";
const listeners = new Set<{ channel: string; send: (frame: unknown) => void }>();
on("GET", `${R}/manage/channels`, ({ query }) => page(db.channels, query));
on("PUT", `${R}/manage/channels/:pattern`, ({ params, body }) => { const old = db.channels.find((one) => one.pattern === params[0]); if (old) Object.assign(old, body); else db.channels.push({ pattern: params[0], ...body }); });
on("DELETE", `${R}/manage/channels/:pattern`, ({ params }) => drop(db.channels, "pattern", params[0]!));
on("GET", `${R}/manage/stats`, () => ({ connections: 42 + listeners.size, channels: 9, messages: 18_204 }));
on("POST", `${R}/publish`, ({ body }) => { for (const one of listeners) if (one.channel === body.channel) one.send({ type: "message", id: db.uuid(), from: "server", sent_at: db.ago(0), ...body }); return { id: db.uuid(), ...body }; });
on("GET", `${R}/sse`, ({ query, request, response }) => {
  response.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-store" });
  const one = { channel: query.get("channels") ?? "", send: (frame: unknown) => void response.write(`data: ${JSON.stringify(frame)}\n\n`) };
  listeners.add(one);
  one.send({ type: "welcome", connection_id: db.uuid() });
  const name = one.channel.startsWith("resource:") ? one.channel.slice(9) : "";
  const table = db.rows[name];
  let i = 0;
  const beat = setInterval(() => { if (table?.length) one.send({ type: "message", id: db.uuid(), channel: one.channel, event: "updated", payload: { resource: name, change: "updated", record: table[i++ % table.length] }, from: "server", sent_at: db.ago(0) }); else response.write(": still here\n\n"); }, 1500);
  request.on("close", () => { clearInterval(beat); listeners.delete(one); });
  return response;
});

const S = "/storage/v1";
const held = (bucket: string) => db.files.filter((file) => file.bucket === bucket);
on("GET", `${S}/manage/buckets`, ({ query }) => page(db.buckets.map((bucket) => ({ ...bucket, files: held(bucket.name).length, bytes: held(bucket.name).reduce((sum, file) => sum + file.size, 0) })), query));
on("POST", `${S}/manage/buckets`, ({ body }) => void db.buckets.push(body));
on("PATCH", `${S}/manage/buckets/:name`, ({ params, body }) => void Object.assign(find(db.buckets, "name", params[0]!), body));
on("DELETE", `${S}/manage/buckets/:name`, ({ params }) => drop(db.buckets, "name", params[0]!));
on("GET", `${S}/list/:bucket`, ({ params, query }) => {
  const prefix = query.get("prefix") ?? "";
  const folder = prefix.slice(0, prefix.lastIndexOf("/") + 1);
  const under = held(params[0]!).filter((file) => file.key.startsWith(prefix)).sort((a, b) => a.key.localeCompare(b.key));
  const rest = (file: Any) => file.key.slice(folder.length) as string;
  const from = Number(query.get("cursor")) || 0;
  const limit = Number(query.get("limit")) || 100;
  const here = under.filter((file) => !rest(file).includes("/"));
  return { files: here.slice(from, from + limit).map(({ key, size, content_type, modified }) => ({ key, size, content_type, modified })), prefixes: from ? [] : [...new Set(under.filter((file) => rest(file).includes("/")).map((file) => `${folder}${rest(file).split("/")[0]}/`))], cursor: from + limit < here.length ? String(from + limit) : "" };
});
const file = (bucket: string, key: string) => db.files.find((one) => one.bucket === bucket && one.key === key) ?? (() => { throw missing(); })();
on("GET", `${S}/object/:bucket/*`, ({ params, response }) => { const one = file(params[0]!, params[1]!); response.setHeader("content-type", one.content_type); response.end(one.body); return response; });
on("PUT", `${S}/object/:bucket/*`, ({ params, body, request }) => { const old = db.files.findIndex((one) => one.bucket === params[0] && one.key === params[1]); if (old >= 0) db.files.splice(old, 1); db.files.push({ bucket: params[0], key: params[1], content_type: request.headers["content-type"], body, size: body.length, modified: db.ago(0) }); });
on("DELETE", `${S}/object/:bucket/*`, ({ params }) => { db.files.splice(db.files.indexOf(file(params[0]!, params[1]!)), 1); });
on("POST", `${S}/sign/:bucket/*`, ({ params, body }) => ({ url: `/storage/v1/files/${params[0]}/${params[1]}?token=${word(20)}`, expires_at: Math.floor(Date.now() / 1000) + body.expires_in, method: "GET" }));

async function answer(request: IncomingMessage, response: ServerResponse, url: URL) {
  const chunks: Buffer[] = [];
  for await (const chunk of request) chunks.push(chunk as Buffer);
  const bytes = Buffer.concat(chunks);
  const json = request.headers["content-type"]?.includes("json") && !url.pathname.startsWith(`${S}/object`);
  try {
    if (!url.pathname.startsWith("/auth/v1/studio/") && !request.headers.authorization?.startsWith("Bearer mock.")) throw new Refused(401, "unauthorized", "Sign in first.");
    for (const [method, pattern, handle] of routes) {
      const found = method === request.method && pattern.exec(url.pathname);
      if (!found) continue;
      const result = await handle({ params: found.slice(1).map(decodeURIComponent), query: url.searchParams, body: json ? JSON.parse(bytes.toString() || "{}") : bytes, request, response });
      if (result === response) return;
      if (result === undefined) { response.statusCode = 204; return void response.end(); }
      response.setHeader("content-type", typeof result === "string" ? "text/plain" : "application/json");
      return void response.end(typeof result === "string" ? result : JSON.stringify(result));
    }
    throw new Refused(404, "not_found", `The mock has no ${request.method} ${url.pathname}.`);
  } catch (error) {
    const known = error instanceof Refused ? error : new Refused(500, "internal", String(error));
    response.statusCode = known.status;
    response.setHeader("content-type", "application/json");
    response.end(JSON.stringify({ error: known.code, message: known.message, details: known.details }));
  }
}
export const mock = (): Plugin => ({
  name: "pawabase-mock", apply: "serve",
  configureServer(server) {
    server.middlewares.use((request, response, next) => {
      const url = new URL(request.url ?? "/", "http://mock");
      if (/^\/(auth|control|rest|functions|webhooks|realtime|storage)\/v1\//.test(url.pathname)) void answer(request, response, url); else next();
    });
  },
});
