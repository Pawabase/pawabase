/*
 * Code for one call of the published reference, in any language the page offers: the two SDKs (@pawabase/client and the Python
 * `pawabase` package, written exactly as their sources define them) and the ten HTTP languages Studio's Connect panel writes.
 *
 * An entry is what the page shows: `{ kind, table?, method, path, local?, body?, name?, input? }` where kind is one of
 * list/get/create/update/delete (a table), signup/signin, upload, route, flow.
 */

import { LANGUAGES as HTTP_LANGUAGES, baseHeaders, renderRequest, restCode, sampleRow } from "../studio/components/connect/rest";

export const SDK_LANGUAGES = [
  { id: "js-sdk", label: "JavaScript SDK", short: "JS SDK", code: "ts", sdk: true },
  { id: "python-sdk", label: "Python SDK", short: "Py SDK", code: "js", sdk: true }, // the JS colouring reads Python well enough
];
export const LANGUAGES = [...SDK_LANGUAGES, ...HTTP_LANGUAGES.map((l) => ({ ...l, short: l.label }))];
export const languageById = (id) => LANGUAGES.find((l) => l.id === id) || LANGUAGES[0];

const IDENT = /^[A-Za-z_$][\w$]*$/;
const PY_IDENT = /^[A-Za-z_]\w*$/;
const js = (value) => JSON.stringify(value);

/** A JavaScript object literal, one key a line when there are several. */
function jsObject(value, indent = "") {
  const entries = Object.entries(value || {});
  if (!entries.length) return "{}";
  const key = (k) => (IDENT.test(k) ? k : js(k));
  if (entries.length === 1 && JSON.stringify(value).length < 40) return `{ ${entries.map(([k, v]) => `${key(k)}: ${js(v)}`).join(", ")} }`;
  return `{\n${entries.map(([k, v]) => `${indent}  ${key(k)}: ${js(v)},`).join("\n")}\n${indent}}`;
}

/** A Python value. */
function py(value) {
  if (value === null || value === undefined) return "None";
  if (value === true) return "True";
  if (value === false) return "False";
  if (Array.isArray(value)) return `[${value.map(py).join(", ")}]`;
  if (typeof value === "object") return `{${Object.entries(value).map(([k, v]) => `${js(k)}: ${py(v)}`).join(", ")}}`;
  return js(value);
}

/** Keyword arguments; names that aren't Python identifiers go through **{...}. */
function pyKwargs(value) {
  const entries = Object.entries(value || {});
  const plain = entries.filter(([k]) => PY_IDENT.test(k)).map(([k, v]) => `${k}=${py(v)}`);
  const odd = entries.filter(([k]) => !PY_IDENT.test(k));
  if (odd.length) plain.push(`**${py(Object.fromEntries(odd))}`);
  const flat = plain.join(", ");
  // Several arguments, or a long one: one a line, as a formatter would write them.
  return plain.length > 1 || flat.length > 48 ? `\n${plain.map((p) => `    ${p},`).join("\n")}\n` : flat;
}

function jsSetup(ctx) {
  const lines = [
    `  url: ${js(ctx.url || "https://your-api.example.com")},`,
    `  project: ${js(ctx.project || "YOUR_PROJECT_ID")},`,
    ...(ctx.env ? [`  environment: ${js(ctx.env)},`] : []),
    '  apiKey: "pb_pk_your_key",',
    ...(ctx.asUser ? ['  accessToken: "ACCESS_TOKEN", // the signed-in person'] : []),
  ];
  return `import { createClient } from "@pawabase/client";\n\nconst pawabase = createClient({\n${lines.join("\n")}\n});\n\n`;
}

function pySetup(ctx) {
  const lines = [
    `    ${js(ctx.url || "https://your-api.example.com")},`,
    '    "pb_pk_your_key",',
    `    project=${js(ctx.project || "YOUR_PROJECT_ID")},`,
    ...(ctx.env ? [`    environment=${js(ctx.env)},`] : []),
  ];
  return `from pawabase import Pawabase\n\npb = Pawabase(\n${lines.join("\n")}\n)${ctx.asUser ? '.as_user("ACCESS_TOKEN")  # the signed-in person' : ""}\n\n`;
}

/** The path as the SDK's routes client takes it: under /rest/v1, with placeholders for its parameters. */
const routePath = (local) => (local || "/").replace(/\{([^}]+)\}/g, (_, name) => (name === "id" ? "ROW_ID" : name.toUpperCase()));

/** `head(arg, arg);` on one line when it fits, otherwise one argument a line, as Prettier writes it. */
function jsLine(head, args) {
  const flat = `${head}(${args.join(", ")});`;
  if (flat.length <= 72 && !args.some((a) => a.includes("\n"))) return flat;
  return `${head}(\n${args.map((a) => `  ${a.replace(/\n/g, "\n  ")},`).join("\n")}\n);`;
}

function jsCall(entry) {
  const t = js(entry.table);
  switch (entry.kind) {
    case "list": return `const { data } = await pawabase.from(${t}).perPage(20);\nconsole.log(data);`;
    case "get": return `const row = await pawabase.from(${t}).get("ROW_ID");`;
    case "create": {
      const row = jsObject(entry.body);
      return row.includes("\n") ? `const row = await pawabase.from(${t}).create(${row});` : jsLine(`const row = await pawabase.from(${t}).create`, [row]);
    }
    case "update": return jsLine(`const row = await pawabase.from(${t}).update`, ['"ROW_ID"', jsObject(entry.body)]);
    case "delete": return `await pawabase.from(${t}).delete("ROW_ID");`;
    case "signup": return 'const result = await pawabase.auth.signUp({\n  email: "ada@example.com",\n  password: "a-long-password",\n});';
    case "signin": return 'const result = await pawabase.auth.signInWithPassword({\n  email: "ada@example.com",\n  password: "a-long-password",\n});\nif (result.status === "mfa_required") await result.verify("123456");';
    case "upload": return `// file: a File, Blob or Uint8Array\nawait pawabase.storage.from(${js(entry.bucket || "avatars")}).upload("hello.png", file);`;
    case "route": {
      const verb = entry.method.toLowerCase();
      const path = js(routePath(entry.local));
      const withBody = ["post", "put", "patch"].includes(verb);
      return jsLine(`const result = await pawabase.routes.${verb}`, withBody ? [path, jsObject(entry.body)] : [path]);
    }
    case "flow": return jsLine("const result = await pawabase.flows.run", [js(entry.name), jsObject(entry.body)]);
    case "service": return SERVICE_CALLS[`${entry.method} ${entry.path}`]?.[0] || genericCall(entry, false);
    default: return `const result = await pawabase.http.request({ method: ${js(entry.method)}, path: ${js(entry.path)} });`;
  }
}

function pyCall(entry) {
  const t = js(entry.table);
  const kw = pyKwargs(entry.body);
  switch (entry.kind) {
    case "list": return `page = pb.from_(${t}).per_page(20).execute()\nfor row in page:\n    print(row)`;
    case "get": return `row = pb.from_(${t}).get("ROW_ID")`;
    case "create": return `row = pb.from_(${t}).create(${kw})`;
    case "update": return `row = pb.from_(${t}).update(${kw.startsWith("\n") ? `\n    "ROW_ID",${kw}` : `"ROW_ID"${kw ? `, ${kw}` : ""}`})`;
    case "delete": return `pb.from_(${t}).delete("ROW_ID")`;
    case "signup": return 'result = pb.auth.sign_up(email="ada@example.com", password="a-long-password")';
    case "signin": return 'result = pb.auth.sign_in_with_password(email="ada@example.com", password="a-long-password")';
    case "upload": return `from pathlib import Path\n\npb.storage.from_(${js(entry.bucket || "avatars")}).upload("hello.png", Path("hello.png"), content_type="image/png")`;
    case "route": {
      const verb = entry.method.toLowerCase();
      const path = js(routePath(entry.local));
      const withBody = ["post", "put", "patch"].includes(verb) && kw;
      if (withBody && kw.startsWith("\n")) return `result = pb.routes.${verb}(\n    ${path},${kw})`;
      return `result = pb.routes.${verb}(${path}${withBody ? `, ${kw}` : ""})`;
    }
    case "service": return SERVICE_CALLS[`${entry.method} ${entry.path}`]?.[1] || genericCall(entry, true);
    case "flow": return kw.startsWith("\n") ? `result = pb.flows.invoke(\n    ${js(entry.name)},${kw})` : `result = pb.flows.invoke(${js(entry.name)}${kw ? `, ${kw}` : ""})`;
    default: return `result = pb.request(${js(entry.method)}, ${js(entry.path)})`;
  }
}

// ── the platform's own endpoints (sign-in, storage, realtime, AI) ────────────────────────────────────────────────────

const EMAIL = '"ada@example.com"';
/** "METHOD /path" → [JavaScript, Python] calls, each exactly as the SDK sources define them. */
const SERVICE_CALLS = {
  "POST /auth/v1/logout": ["await pawabase.auth.signOut();", "pb.auth.sign_out()"],
  "GET /auth/v1/user": ["const user = await pawabase.auth.getUser();", "user = pb.auth.get_user()"],
  "PATCH /auth/v1/user": ['const user = await pawabase.auth.updateUser({ name: "Ada Lovelace" });', 'user = pb.auth.update_user(name="Ada Lovelace")'],
  "POST /auth/v1/recover": [`await pawabase.auth.requestPasswordReset({ email: ${EMAIL} });`, `pb.auth.request_password_reset(email=${EMAIL})`],
  "POST /auth/v1/recover/confirm": ['const session = await pawabase.auth.resetPassword({\n  token: "TOKEN_FROM_THE_EMAIL",\n  password: "a-new-long-password",\n});', 'session = pb.auth.reset_password(\n    token="TOKEN_FROM_THE_EMAIL",\n    password="a-new-long-password",\n)'],
  "POST /auth/v1/verify/request": [`await pawabase.auth.resendVerification({ email: ${EMAIL} });`, `pb.auth.resend_verification(email=${EMAIL})`],
  "POST /auth/v1/verify": ['const session = await pawabase.auth.verifyEmail("TOKEN_FROM_THE_EMAIL");', 'session = pb.auth.verify_email("TOKEN_FROM_THE_EMAIL")'],
  "POST /auth/v1/magic-link": [`await pawabase.auth.signInWithMagicLink({ email: ${EMAIL} });`, `pb.auth.sign_in_with_magic_link(email=${EMAIL})`],
  "POST /auth/v1/magic-link/verify": ['const result = await pawabase.auth.verifyMagicLink("TOKEN_FROM_THE_LINK");', 'result = pb.auth.verify_magic_link("TOKEN_FROM_THE_LINK")'],
  "POST /auth/v1/email-code": [`await pawabase.auth.sendEmailCode({ email: ${EMAIL} });`, `pb.auth.send_email_code(email=${EMAIL})`],
  "POST /auth/v1/email-code/verify": [`const result = await pawabase.auth.verifyEmailCode({ email: ${EMAIL}, code: "123456" });`, `result = pb.auth.verify_email_code(email=${EMAIL}, code="123456")`],
  "POST /auth/v1/anonymous": ["const session = await pawabase.auth.signInAnonymously();", "session = pb.auth.sign_in_anonymously()"],
  "GET /storage/v1/buckets": ["const buckets = await pawabase.storage.listBuckets();", "buckets = pb.storage.list_buckets()"],
  "GET /storage/v1/list/{bucket}": ['const files = await pawabase.storage.from("avatars").list({ prefix: "users/" });', 'files = pb.storage.from_("avatars").list(prefix="users/")'],
  "GET /storage/v1/object/{bucket}/{key}": ['const blob = await pawabase.storage.from("avatars").download("hello.png");', 'data = pb.storage.from_("avatars").download("hello.png")'],
  "DELETE /storage/v1/object/{bucket}/{key}": ['await pawabase.storage.from("avatars").remove("hello.png");', 'pb.storage.from_("avatars").remove("hello.png")'],
  "POST /storage/v1/sign/{bucket}/{key}": ['const signed = await pawabase.storage.from("avatars").createSignedUrl("hello.png", { expiresIn: 300 });', 'signed = pb.storage.from_("avatars").create_signed_url("hello.png", expires_in=300)'],
  "POST /realtime/v1/publish": ['await pawabase.realtime.publish("chat:lobby", "message", { text: "hello" });', 'pb.realtime.publish("chat:lobby", "message", {"text": "hello"})'],
  "GET /realtime/v1/channels/{channel}/history": ['const messages = await pawabase.realtime.channel("chat:lobby").history(50);', 'messages = pb.realtime.history("chat:lobby", limit=50)'],
  "GET /ai/v1/models": ["const models = await pawabase.ai.models();", "models = pb.ai.models()"],
};

/** A platform endpoint with no method of its own in the SDKs: the SDK's own request, so the key, project and session still apply. */
function genericCall(entry, python) {
  const path = entry.path.replace(/\{([^}]+)\}/g, (_, name) => name.toUpperCase());
  const body = ["POST", "PUT", "PATCH"].includes(entry.method) && entry.body !== undefined ? entry.body : undefined;
  if (python) return `result = pb.request(${js(entry.method)}, ${js(path)}${body !== undefined ? `, json=${py(body)}` : ""})`;
  const args = [`method: ${js(entry.method)}`, `path: ${js(path)}`, ...(body !== undefined ? [`body: ${jsObject(body, "  ")}`] : [])];
  return `const result = await pawabase.http.request({\n${args.map((a) => `  ${a},`).join("\n")}\n});`;
}

/** Whether the SDKs have a method of their own for this endpoint (the page says so when they don't). */
export const hasSdkMethod = (entry) => entry.kind !== "service" || Boolean(SERVICE_CALLS[`${entry.method} ${entry.path}`]);

/** The HTTP request for an entry, for the ten HTTP languages. */
export function requestFor(entry, ctx) {
  const base = String(ctx.url || "https://your-api.example.com").replace(/\/+$/, "");
  const path = entry.path.replace(/\{([^}]+)\}/g, (_, name) => (name === "id" ? "ROW_ID" : name.toUpperCase()));
  const headers = baseHeaders(ctx, { asUser: ctx.asUser });
  const query = entry.kind === "list" ? [["per_page", "20"], ["page", "1"]] : [];
  const hasBody = ["POST", "PUT", "PATCH"].includes(entry.method) && entry.body !== undefined && entry.body !== null;
  if (hasBody) headers.push(["content-type", "application/json"]);
  return { method: entry.method, url: `${base}${path}`, query, headers, body: hasBody ? { kind: "json", value: entry.body || {} } : null };
}

const TABLE_KINDS = new Set(["list", "get", "create", "update", "delete"]);

/** Code for *entry* in *language*: the SDKs set the client up first, so every snippet runs as it is. */
export function codeFor(entry, language, ctx) {
  if (language === "js-sdk") return jsSetup(ctx) + jsCall(entry);
  if (language === "python-sdk") return pySetup(ctx) + pyCall(entry);
  if (TABLE_KINDS.has(entry.kind)) return restCode(entry.kind, language, { ...ctx, table: entry.table, fields: entry.fields });
  if (entry.kind === "signup" || entry.kind === "signin" || entry.kind === "upload") return restCode(entry.kind, language, ctx);
  return renderRequest(requestFor(entry, ctx), language);
}

/** A body to start from: the document's own example, or a row made from the table's columns. */
export function sampleFor(entry) {
  if (entry.body) return entry.body;
  if (entry.kind === "create") return sampleRow(entry.fields);
  if (entry.kind === "update") {
    const row = sampleRow(entry.fields);
    const [key] = Object.keys(row);
    return key ? { [key]: row[key] } : {};
  }
  return undefined;
}
