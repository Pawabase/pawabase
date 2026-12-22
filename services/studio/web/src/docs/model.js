/*
 * The published API reference, as plain data: the server's reference (published.py) turned into what the page lists — the tables
 * with their operations, the routes, and a request for each that the shared renderers (studio/components/connect/rest.js) write
 * in ten languages. No React and no network here, so all of it can be tested.
 */

import { baseHeaders, sampleRow } from "../studio/components/connect/rest";

const METHODS = ["get", "post", "put", "patch", "delete"];
/** The five things a table does, in the order a reader meets them. */
export const TABLE_OPERATIONS = [
  { id: "list", label: "List rows", method: "GET", item: false },
  { id: "get", label: "Get a row", method: "GET", item: true },
  { id: "create", label: "Create a row", method: "POST", item: false },
  { id: "update", label: "Update a row", method: "PATCH", item: true },
  { id: "delete", label: "Delete a row", method: "DELETE", item: true },
];

/** Where the page lives: /docs/<org>/<project>/<environment>. */
export function addressOf(pathname) {
  const [root, org, project, env] = String(pathname || "").split("/").filter(Boolean);
  if (root !== "docs" || !org || !project) return null;
  return { org, project, env: env || "" };
}

export function deref(document, value) {
  if (!value?.$ref) return value || {};
  return value.$ref.replace(/^#\//, "").split("/").reduce((at, key) => at?.[key], document) || {};
}

const FORMAT_TYPES = { "date-time": "datetime", date: "date", email: "email", uri: "url" };

/** A table's columns from the schema of its create body: what the shared examples need to make a row that works. */
export function fieldsOf(document, schema) {
  const resolved = deref(document, schema);
  const required = new Set(resolved.required || []);
  return Object.entries(resolved.properties || {}).map(([name, raw]) => {
    const outer = deref(document, raw);
    // Nullable columns come as anyOf [the type, null]: the type is the part that is not null.
    const variant = (outer.anyOf || outer.oneOf || []).map((v) => deref(document, v)).find((v) => v.type !== "null");
    const prop = variant ? { ...variant, ...outer, type: variant.type, format: variant.format, enum: variant.enum } : outer;
    const type = FORMAT_TYPES[prop.format] || (Array.isArray(prop.type) ? prop.type.find((t) => t !== "null") : prop.type) || "string";
    return {
      name,
      type: prop.enum?.length ? "choice" : type,
      required: required.has(name),
      choices: prop.enum,
      description: prop.description || "",
      nullable: Boolean(variant),
    };
  });
}

const bodySchema = (operation) => operation?.requestBody?.content?.["application/json"]?.schema;

/** The tables and routes of a published document, in the order the page shows them. */
export function outline(document) {
  const tables = new Map();
  const routes = [];
  for (const [path, item] of Object.entries(document?.paths || {})) {
    if (!/^\/rest\/v\d+\//.test(path)) continue; // the platform's own APIs (sign-in, storage…) are pages of their own
    for (const method of METHODS) {
      const operation = item?.[method];
      if (!operation) continue;
      const local = path.replace(/^\/rest\/v\d+/, "") || "/";
      if (operation["x-pawabase-kind"] === "routes") {
        routes.push({ method: method.toUpperCase(), path, local, operation, id: anchor(`route ${method} ${local}`), label: routeLabel(method, local, operation), group: operation["x-pawabase-group"] || local.split("/").filter(Boolean)[0] || "routes" });
        continue;
      }
      const [name, ...rest] = local.split("/").filter(Boolean);
      if (!name) continue;
      const table = tables.get(name) || { name, id: anchor(`table ${name}`), operations: [], description: "", fields: [] };
      const onRow = rest.length > 0;
      const known = TABLE_OPERATIONS.find((o) => o.method === method.toUpperCase() && o.item === onRow && rest.length <= 1)
        || (method === "put" && item && rest.length === 1 ? TABLE_OPERATIONS.find((o) => o.id === "update") : null);
      table.operations.push({
        kind: known?.id || "other",
        label: operation.summary || known?.label || `${method.toUpperCase()} ${local}`,
        method: method.toUpperCase(),
        path,
        local,
        operation,
        id: anchor(`${name} ${known?.id || `${method} ${local}`}`),
      });
      if (known?.id === "create" && !table.fields.length) table.fields = fieldsOf(document, bodySchema(operation));
      tables.set(name, table);
    }
  }
  const order = Object.fromEntries(TABLE_OPERATIONS.map((o, i) => [o.id, i]));
  const sorted = [...tables.values()].map((t) => ({ ...t, operations: t.operations.sort((a, b) => (order[a.kind] ?? 9) - (order[b.kind] ?? 9)) }));
  return { tables: sorted.sort((a, b) => a.name.localeCompare(b.name)), routes: routes.sort((a, b) => a.local.localeCompare(b.local) || a.method.localeCompare(b.method)) };
}

/** A route's name for the page: its summary, unless that only repeats the method and path. */
export function routeLabel(method, local, operation) {
  const summary = String(operation?.summary || "").trim();
  return !summary || summary.toUpperCase().startsWith(`${method.toUpperCase()} `) ? local : summary;
}

/** Inline marks in the server's descriptions (`code` and **bold**), as pieces a page can render safely: `[kind, text]`. */
export function inlineMarks(text) {
  const out = [];
  const pattern = /`([^`]+)`|\*\*([^*]+)\*\*/g;
  let last = 0;
  for (const match of String(text || "").matchAll(pattern)) {
    if (match.index > last) out.push(["text", text.slice(last, match.index)]);
    out.push(match[1] !== undefined ? ["code", match[1]] : ["bold", match[2]]);
    last = match.index + match[0].length;
  }
  if (last < String(text || "").length) out.push(["text", String(text).slice(last)]);
  return out;
}

export function anchor(text) {
  return String(text).toLowerCase().replace(/[{}]/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
}

/** A sample body for an operation: its own example when the document has one, otherwise one made from its schema. */
export function sampleBody(document, operation, fields) {
  const media = operation?.requestBody?.content?.["application/json"];
  if (!media) return null;
  const named = Object.values(media.examples || {})[0];
  if (named?.value !== undefined) return named.value;
  if (media.example !== undefined) return media.example;
  return sampleRow(fields || fieldsOf(document, media.schema));
}

/** The request for any operation of the document, for the shared renderers: path parameters left as PLACEHOLDERS. */
export function requestOf(document, entry, ctx) {
  const base = String(ctx.url || "https://your-api.example.com").replace(/\/+$/, "");
  const path = entry.path.replace(/\{([^}]+)\}/g, (_, name) => (name === "id" ? "ROW_ID" : name.toUpperCase()));
  const query = entry.kind === "list" ? [["per_page", "20"], ["page", "1"]] : [];
  const headers = baseHeaders(ctx, { asUser: ctx.asUser });
  const value = ["POST", "PUT", "PATCH"].includes(entry.method) ? sampleBody(document, entry.operation, ctx.fields) : null;
  if (value !== null && value !== undefined) headers.push(["content-type", "application/json"]);
  return { method: entry.method, url: `${base}${path}`, query, headers, body: value !== null && value !== undefined ? { kind: "json", value } : null };
}

/** Parameters worth a row in the page: path and query ones (the gateway's own headers are explained once, at the top). */
export function parametersOf(document, operation) {
  return (operation?.parameters || [])
    .map((p) => deref(document, p))
    .filter((p) => p.in === "path" || p.in === "query")
    .map((p) => ({ name: p.name, in: p.in, required: !!p.required, type: deref(document, p.schema).type || "string", description: p.description || "", example: p.example ?? deref(document, p.schema).example }));
}

/** The successful response's media, for its example and schema. */
export function successOf(operation) {
  const entries = Object.entries(operation?.responses || {});
  const ok = entries.find(([code]) => /^2/.test(code));
  return ok ? { status: ok[0], description: ok[1]?.description || "", media: ok[1]?.content?.["application/json"] } : null;
}

/** The error statuses an operation can answer with, for a compact list. */
export function errorsOf(operation) {
  return Object.entries(operation?.responses || {})
    .filter(([code]) => /^[45]/.test(code))
    .map(([code, response]) => ({ status: code, description: response?.description || "" }));
}

/** The server's stand-in body for a route that declares no input: not worth showing a reader. */
const STAND_IN = (body) => body && typeof body === "object" && Object.keys(body).length === 1 && "example" in body;

/** A route's body to start from: what its flow reads when it declares nothing, else the document's example. */
export function routeBody(document, route, inputs = {}) {
  if (!["POST", "PUT", "PATCH"].includes(route.method)) return undefined;
  const reads = inputs?.[`${route.method} ${route.local}`];
  const example = sampleBody(document, route.operation);
  if (reads?.length && (!example || STAND_IN(example))) return flowSample({ input: reads });
  return example && !STAND_IN(example) ? example : {};
}

/** A flow's input to start from: each field it reads, with a placeholder. */
export function flowSample(flow) {
  return Object.fromEntries((flow.input || []).map((name) => [name, /(^|_)(id|count|qty|quantity|amount|total|price|n)$/.test(name) ? 1 : "value"]));
}

/** Sign-in endpoints by the first part of their path (/auth/v1/<part>/…), in plain groups. */
const AUTH_GROUPS = [
  ["sign-in", "Signing in", "How people get in: passwords, links, codes, single sign-on, sign-out.", ["signup", "token", "logout", "anonymous", "magic-link", "email-code", "authorize", "sso", "saml", "identities", "captcha", "token-keys", "token-profiles", "settings"]],
  ["account", "Account", "The signed-in person: profile, email, password, sessions, history.", ["user", "verify", "email", "recover", "history", "sessions"]],
  ["mfa", "Second factor", "Authenticator apps, email codes and recovery codes.", ["mfa"]],
  ["passkeys", "Passkeys", "Signing in with a device's passkey.", ["passkeys"]],
  ["orgs", "Organizations", "Teams of users: members, invitations, roles, domains.", ["orgs", "invitations", "joinable-orgs"]],
];
const SERVICE_PARTS = {
  auth: ["Authentication", "users", "Everything about your users: signing up and in, their account, second factors, passkeys and organizations. The SDKs keep the session for you."],
  storage: ["Storage", "storage", "Files in buckets: upload, download, list, delete and share. Each bucket's rules decide who may do what."],
  realtime: ["Realtime", "realtime", "Live messages on channels: publish from anywhere, receive over a WebSocket or Server-Sent Events."],
  ai: ["AI", "sparkle", "The project's AI models, agents and knowledge bases, through one OpenAI-compatible API."],
};

const ENTRY_KIND = { "POST /auth/v1/signup": "signup", "POST /auth/v1/token": "signin", "PUT /storage/v1/object/{bucket}/{key}": "upload" };

/** One endpoint of the server's own APIs, as a page. */
function servicePage(part, path, method, operation, group) {
  const label = operation.summary || `${method} ${path}`;
  return {
    id: anchor(`${part} ${method} ${path}`), kind: "endpoint", label, method, group,
    data: { kind: ENTRY_KIND[`${method} ${path}`] || "service", method, path, local: path, operation, label, body: ["POST", "PUT", "PATCH"].includes(method) ? sampleBodyLoose(operation) : undefined },
  };
}

function sampleBodyLoose(operation) {
  const media = operation?.requestBody?.content?.["application/json"];
  if (!media) return undefined;
  const named = Object.values(media.examples || {})[0];
  const value = named?.value !== undefined ? named.value : media.example ?? media.schema?.example;
  return value && typeof value === "object" && !("example" in value && Object.keys(value).length === 1) ? value : {};
}

/**
 * The reference as a tree of pages: `{ pages, nav }`. Every endpoint is a page of its own (nothing hides behind tabs), and the
 * sidebar lists them all in groups: `nav` is `[{ title, items: [{ id, label, icon?, method?, children? }] }]`.
 * A page: `{ id, kind, label, method?, group?, data }`; kind is overview, quickstart, requests, section (a group's overview with
 * every endpoint in it), table, endpoint or socket.
 */
export function pagesOf(reference) {
  const document = reference.document || {};
  const shows = (part) => (reference.sections || []).includes(part);
  const { tables, routes } = outline(document);
  const notes = reference.notes || {};
  const pages = [];
  const nav = [];
  const add = (page) => { pages.push(page); return page; };
  const item = (page, extra = {}) => ({ id: page.id, label: page.label, method: page.method, icon: page.icon, ...extra });

  const start = [
    add({ id: "overview", kind: "overview", label: "Introduction", icon: "book" }),
    add({ id: "quickstart", kind: "quickstart", label: "SDK quickstart", icon: "code" }),
    add({ id: "requests", kind: "requests", label: "Making requests", icon: "send" }),
  ];
  nav.push({ title: "Getting started", items: start.map((p) => item(p)) });

  // the platform's own APIs, grouped (their pages come after the API's own parts, below)
  const service = { auth: [], storage: [], realtime: [], ai: [] };
  for (const [path, entry] of Object.entries(document.paths || {})) {
    for (const method of METHODS) {
      const operation = entry?.[method];
      const part = operation?.["x-pawabase-kind"];
      if (operation && service[part]) service[part].push([path, method.toUpperCase(), operation]);
    }
  }
  const byPath = (a, b) => a[0].localeCompare(b[0]) || a[1].localeCompare(b[1]);
  const titleCase = (text) => String(text).replace(/[-_]+/g, " ").replace(/^./, (c) => c.toUpperCase());

  // 1. Data API: the tables
  if (shows("tables") && tables.length) {
    const about = add({ id: "data-api", kind: "data", label: "About the data API", icon: "database", data: { tables: [] } });
    const items = [item(about)];
    for (const t of tables) {
      const table = add({ id: `table-${t.name}`, kind: "table", label: t.name, icon: "table", data: { ...t, note: notes[t.name] || "", pages: [] } });
      for (const o of t.operations) {
        const body = ["POST", "PUT", "PATCH"].includes(o.method) ? sampleBody(document, o.operation, t.fields) ?? undefined : undefined;
        table.data.pages.push(add({
          id: o.id, kind: "endpoint", label: o.label, method: o.method, group: t.name,
          data: { ...o, kind: o.kind === "other" ? "route" : o.kind, table: t.name, fields: t.fields, body, label: o.label },
        }));
      }
      about.data.tables.push(table);
      items.push(item(table, { children: table.data.pages.map((p) => item(p)) }));
    }
    nav.push({ title: "Data API", items });
  }

  // 2. Custom routes, in the groups their tags (or names) give them
  if (shows("routes") && routes.length) {
    const about = add({ id: "routes", kind: "section", label: "About custom routes", icon: "routes", data: { title: "Custom routes", intro: "Endpoints built for this API, each running its own logic on the server. They live under `/rest/v1` beside the tables; call them with the SDK's `routes` client or any HTTP client.", groups: [] } });
    const groups = new Map();
    for (const r of routes) {
      const page = add({
        id: r.id, kind: "endpoint", label: r.label, method: r.method, group: r.group,
        data: { ...r, kind: "route", note: notes[`${r.method} ${r.local}`] || "", reads: (reference.route_inputs || {})[`${r.method} ${r.local}`] || [], body: routeBody(document, r, reference.route_inputs) },
      });
      if (!groups.has(r.group)) groups.set(r.group, []);
      groups.get(r.group).push(page);
    }
    const items = [item(about)];
    const sorted = [...groups.entries()].sort((a, b) => a[0].localeCompare(b[0]));
    for (const [group, list] of sorted) {
      about.data.groups.push({ title: titleCase(group), about: "", pages: list });
      if (sorted.length > 1) items.push({ id: `routes-${anchor(group)}`, label: titleCase(group), icon: "layers", children: list.map((p) => item(p)) });
      else items.push(...list.map((p) => item(p)));
    }
    nav.push({ title: "Custom routes", items });
  }

  // 3. Flow endpoints
  if (shows("flows") && (reference.flows || []).length) {
    nav.push({
      title: "Flow endpoints",
      items: reference.flows.map((f) => item(add({
        id: anchor(`flow ${f.name}`), kind: "endpoint", label: f.name, method: "POST", group: "Flows",
        data: { ...f, kind: "flow", local: f.path, label: f.name, note: notes[`flow:${f.name}`] || "", body: flowSample(f) },
      }))),
    });
  }

  // 4. The platform: sign-in, storage, realtime, AI
  const sectionOf = (part, groupsIn) => {
    const [title, icon, intro] = SERVICE_PARTS[part];
    const overview = add({ id: part, kind: "section", label: title === "Authentication" ? "How sign-in works" : `About ${title.toLowerCase()}`, icon, data: { title, intro, part, groups: [] } });
    const items = [item(overview)];
    for (const group of groupsIn) {
      if (!group.endpoints.length) continue;
      const children = group.endpoints.map(([path, method, operation]) => add(servicePage(part, path, method, operation, group.title)));
      overview.data.groups.push({ title: group.title, about: group.about, pages: children });
      if (groupsIn.length > 1) items.push({ id: `${part}-${anchor(group.title)}`, label: group.title, icon: "layers", children: children.map((c) => item(c)) });
      else items.push(...children.map((c) => item(c)));
    }
    if (part === "realtime") items.push(item(add({ id: "realtime-socket", kind: "socket", label: "Live updates (WebSocket)", icon: "realtime" })));
    nav.push({ title, items });
  };
  if (shows("auth") && service.auth.length) {
    // In each group the common calls come first: the order of its path parts (sign up, sign in, sign out…), then the path.
    const inOrder = (parts) => (a, b) => parts.indexOf(a[0].split("/")[3]) - parts.indexOf(b[0].split("/")[3]) || byPath(a, b);
    const groups = AUTH_GROUPS.map(([, title, about, parts]) => ({ title, about, endpoints: service.auth.filter(([path]) => parts.includes(path.split("/")[3])).sort(inOrder(parts)) }));
    const placed = new Set(groups.flatMap((g) => g.endpoints));
    const rest = service.auth.filter((e) => !placed.has(e)).sort(byPath);
    if (rest.length) groups.push({ title: "More", about: "", endpoints: rest });
    sectionOf("auth", groups);
  }
  for (const part of ["storage", "realtime", "ai"]) {
    if (shows(part) && service[part].length) sectionOf(part, [{ title: SERVICE_PARTS[part][0], about: "", endpoints: service[part].sort(byPath) }]);
  }
  return { pages, nav };
}

/** The page a hash names (`#table-orders/create`): its id and the operation within it. */
export function parseHash(hash) {
  const [id, op] = String(hash || "").replace(/^#\/?/, "").split("/");
  return { id: id || "overview", op: op || "" };
}
