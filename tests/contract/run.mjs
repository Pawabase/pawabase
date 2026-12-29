// The old program and the new one, asked the same things. What they answer has to be the same.
//
//   OLD=path/to/old NEW=target/debug/pawabase node tests/contract/run.mjs
//
// Each gets a fresh database in the container the tests use (docs/test-db.sh). First a story: a
// project is filled as someone would fill it. Then every address in addresses.txt, with every kind
// of caller. Ids, times and tokens differ from run to run and are not compared.

import { execFileSync, spawn } from "node:child_process";
import { mkdtempSync, openSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const here = import.meta.dirname;
const root = join(here, "../..");
const container = process.env.CONTAINER ?? "pawabase-test-db";
const postgres = process.env.TEST_POSTGRES ?? "postgres://postgres:postgres@127.0.0.1:15440";
const PASSWORD = "correct horse 42 Battery";
const sql = (text) => execFileSync("docker", ["exec", container, "psql", "-U", "postgres", "-qc", text]);

async function start(name, program, port) {
  if (!program) throw new Error("say which programs to compare: OLD=.. NEW=..");
  if (await fetch(`http://127.0.0.1:${port}/healthz`).then(() => true, () => false)) {
    throw new Error(`something else already answers on port ${port}`);
  }
  const database = `contract_${name}`;
  sql(`DROP DATABASE IF EXISTS ${database} WITH (FORCE)`);
  sql(`CREATE DATABASE ${database}`);
  const data = mkdtempSync(join(tmpdir(), `contract-${name}-`));
  const log = openSync(join(data, "log"), "w");
  const child = spawn(program, [], {
    cwd: root,
    stdio: ["ignore", log, log],
    env: {
      PATH: process.env.PATH, HOME: process.env.HOME, TMPDIR: process.env.TMPDIR,
      ESBUILD: process.env.ESBUILD ?? "esbuild", STUDIO: process.env.STUDIO ?? "studio/dist/client",
      LISTEN: `127.0.0.1:${port}`, PUBLIC_URL: "http://project.test", DATA: data,
      DATABASE_URL: `${postgres}/${database}`, DATABASE_CONNECTIONS: "10",
      PAWABASE_SECRET: "only for comparing two programs, long enough",
      PUBLISHABLE_KEY: "pb_pk_test", SECRET_KEY: "pb_sk_test", TRUSTED_PROXIES: "1",
      ADMIN_EMAIL: "admin@example.com", ADMIN_PASSWORD: PASSWORD, FUNCTIONS_PRIVATE_NETWORK: "true",
    },
  });
  process.once("exit", () => child.kill());
  const base = `http://127.0.0.1:${port}`;
  for (let i = 0; ; i++) {
    if (await fetch(`${base}/healthz`).then((a) => a.ok, () => false)) break;
    if (i > 300 || child.exitCode !== null) throw new Error(`${name} did not start: ${data}/log`);
    await new Promise((r) => setTimeout(r, 100));
  }
  return { name, base, child, data };
}

const HEADERS = ["content-type", "cache-control", "www-authenticate", "content-disposition", "location",
  "access-control-allow-origin", "access-control-allow-methods", "access-control-allow-headers",
  "access-control-expose-headers", "x-content-type-options", "accept-ranges", "content-range", "allow",
  "x-frame-options", "content-security-policy", "referrer-policy", "x-pawabase-run", "content-encoding"];
// what is measured, not decided
const MEASURED = /^(ms|duration_ms|bytes|total_bytes|memory.*|cpu.*|size|uptime.*|connections|p\d+|average.*|started|count|requests|version|seconds|iat|exp|nbf|expires_in|requests_.*|processor.*|disk.*|load.*|used|value|rows|agent|port|kid|pid|ms_.*|errors)$/;

const clean = (text) => text
  .replace(/\b[0-9A-HJKMNP-TV-Za-hjkmnp-tv-z]{26}\b/g, "<id>")
  .replace(/\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/g, "<uuid>")
  .replace(/\b\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d(:?\d\d)?)?/g, "<time>")
  .replace(/eyJ[\w-]+\.[\w-]+(\.[\w-]+)?/g, "<token>")
  .replace(/whsec_[\w+/=]+/g, "<word>").replace(/pb_[ps]k_[\w-]{6}(?=[^\w-])/g, "<key>")
  .replace(/_[0-9a-z]{10}_idx/g, "_<any>_idx").replace(/\b(ada|bob|cleo)\.[0-9a-f]{10}\b/g, "$1.<any>")
  .replace(/127\.0\.0\.1:\d+/g, "<here>").replace(/contract[_-](old|new)[\w-]*/g, "<database>")
  .replace(/[A-Za-z0-9_-]{24,}={0,2}/g, (word) => (/\d|^[A-Z2-7]{32}$/.test(word) ? "<word>" : word));

function plain(value, key = "") {
  // what is not asked for in an order comes by id, and ids are random
  if (Array.isArray(value)) {
    const all = value.map((v) => plain(v, key));
    return key === "data" ? all.sort((a, b) => (JSON.stringify(a) < JSON.stringify(b) ? -1 : 1)) : all;
  }
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [clean(k), plain(v, k)]));
  }
  if (typeof value === "number" && (MEASURED.test(key) || value > 1e9)) return "<number>";
  if (key === "kid") return "<any>";
  return typeof value === "string" ? clean(value) : value;
}

async function ask(side, who, method, path, body, extra = {}) {
  const [key, token] = side.callers[who] ?? [];
  const headers = { "x-forwarded-for": `10.1.${side.asked++ >> 8 & 255}.${side.asked & 255}`, ...extra };
  if (key) headers.apikey = key;
  if (token) headers.authorization = `Bearer ${token}`;
  if (body !== undefined && !(body instanceof Uint8Array)) {
    headers["content-type"] ??= "application/json";
    if (typeof body !== "string") body = JSON.stringify(body);
  }
  if (/^\/(control\/v1\/(logs|events|audit|overview)|logs)/.test(path)) await new Promise((r) => setTimeout(r, 1200)); // written now and then
  const stop = AbortSignal.timeout(20_000);
  let answer, text;
  try {
    answer = await fetch(side.base + path, { method, headers, body, redirect: "manual", signal: stop });
    if (answer.headers.get("content-type")?.startsWith("text/event-stream")) {
      text = "<stream>";
      await answer.body.cancel();
    } else text = Buffer.from(await answer.arrayBuffer()).toString("latin1");
  } catch (error) {
    return { status: 0, headers: {}, body: String(error.name), raw: null };
  }
  let raw = null;
  try { raw = JSON.parse(text); } catch {}
  const shown = {};
  for (const name of HEADERS) if (answer.headers.has(name)) shown[name] = clean(answer.headers.get(name));
  for (const cookie of answer.headers.getSetCookie()) shown[`cookie ${cookie.split("=")[0]}`] = clean(cookie.replace(/=[^;]*/, "=…"));
  return { status: answer.status, headers: shown, body: raw === null ? clean(text).slice(0, 4000) : plain(raw), raw };
}

// the story, one line for each request: name (to keep the answer under), caller, method, path, body
const story = JSON.parse(readFileSync(join(here, "story.json")));
const addresses = readFileSync(join(here, "addresses.txt"), "utf8").trim().split("\n").map((l) => l.split(" "));

/** Puts what earlier answers said in place of `$name.path.to.it`. */
const fill = (side, value) => JSON.parse(JSON.stringify(value).replace(/\$(\w+(?:\.\w+)*)/g, (all, path) => {
  let at = side.kept;
  for (const step of path.split(".")) at = at?.[step];
  return at === undefined ? all : String(at);
}));

/** What stands in for `{name}` in an address: something that is there, by where it is asked. */
function real(side, path) {
  const k = side.kept;
  const known = [
    [/^\/auth.*users\/\{id}/, { id: k.bob?.user?.id }], [/^\/auth.*admins/, { id: k.admins?.data?.[0]?.id }],
    [/^\/auth.*orgs/, { slug: "acme", id: k.org?.id, team: k.team?.id, user: k.bob?.user?.id, key: "member" }],
    [/^\/auth/, { provider: "google", name: "google", kind: "verify", key: "editor", id: "missing" }],
    [/templates\/\{name}/, { name: "welcome", number: 1 }], [/^\/mail/, { id: "missing" }],
    [/^\/functions/, { name: "hello", version: 1, id: k.trigger?.id ?? "missing", "*rest": "a/b" }],
    [/^\/webhooks.*outgoing/, { id: k.outgoing?.id }], [/^\/webhooks/, { name: "github", id: "missing" }],
    [/^\/rest.*saved/, { id: k.saved?.id }], [/^\/rest.*policies/, { name: "own_notes" }],
    [/^\/rest/, { table: "notes", column: "extra", index: "notes_title_idx", id: k.note?.id }],
    [/^\/storage/, { bucket: "pictures", "*key": "a/one.txt", token: "missing", id: "missing" }],
    [/^\/realtime/, { channel: "room:1", pattern: "room:*", id: "missing" }],
    [/^\/studio/, { user: k.bob?.user?.id, bucket: "pictures", "*key": "a/one.txt", service: "data", "*path": "tables" }],
    [/^\/control/, { id: "missing" }], [/^\/logs/, { "*path": "logs" }],
  ].filter(([where]) => where.test(path)).map(([, values]) => values);
  return path.replace(/\{([^}]+)}/g, (_, name) => known.find((v) => v[name] !== undefined)?.[name] ?? "missing");
}

async function play(side) {
  const said = [];
  const note = (label, answer) => said.push([label, { status: answer.status, headers: answer.headers, body: answer.body }]);
  for (const [name, who, method, path, body, headers] of story) {
    const answer = await ask(side, who, method, fill(side, path), body == null ? undefined : fill(side, body), headers);
    if (name) side.kept[name] = answer.raw;
    if (answer.raw?.access_token && name) side.callers[name] = ["pb_pk_test", answer.raw.access_token];
    note(`story ${said.length + 1}: ${who} ${method} ${path}`, answer);
  }
  const every = ["nobody", "key", "ada", "bob", "secret"];
  const rounds = [
    ...every.map((who) => [who, ([m]) => m === "GET"]),
    ...every.slice(0, 4).map((who) => [who, ([m, p]) => m !== "GET" && !/logout/.test(p)]),
    ["secret", ([m]) => m === "POST"], ["secret", ([m]) => m === "PATCH" || m === "PUT"],
    ["secret", ([m]) => m === "DELETE"],
  ];
  for (const [who, which] of rounds) {
    for (const [method, path] of addresses.filter(which)) {
      if (/socket|\/ws\//.test(path)) continue;
      note(`${who} ${method} ${path}`, await ask(side, who, method, real(side, path), method === "GET" || method === "DELETE" ? undefined : {}));
    }
  }
  return said;
}

// What the new program was meant to answer differently: when, and how the old answer is made like it.
const MEANT = {
  "expose-headers only for a browser that asks": [
    (a) => a.headers["access-control-expose-headers"] && !a.headers["access-control-allow-origin"],
    (a) => delete a.headers["access-control-expose-headers"],
  ],
  "a refusal by the HTTP library is JSON as every other": [
    (a, b) => a.status === b.status && [400, 405, 413, 415, 422].includes(a.status)
      && (a.headers["content-type"]?.startsWith("text/plain") ?? a.body === "")
      && b.headers["content-type"] === "application/json" && b.body.error && b.body.message,
    (a, b) => { a.headers["content-type"] = "application/json"; a.body = b.body; },
  ],
  "a question for the options of an address says no methods": [
    (a, b) => a.headers.allow && !b.headers.allow && a.status === 200 && a.body === "",
    (a) => delete a.headers.allow,
  ],
  "a preflight is a 204 and lists the methods": [
    (a, b) => a.headers["access-control-allow-methods"] && a.status === 200 && b.status === 204,
    (a, b) => { a.status = 204; a.headers["access-control-allow-methods"] = b.headers["access-control-allow-methods"]; },
  ],
};
const meant = {};
function likeNew(before, after) {
  const a = structuredClone(before);
  for (const [why, [when, change]] of Object.entries(MEANT)) {
    if (!when(a, after)) continue;
    change(a, after);
    meant[why] = (meant[why] ?? 0) + 1;
  }
  return a;
}
const methods = (allow) => allow?.split(/, ?/).sort().join();
const sorted = ({ headers, ...a }) => JSON.stringify({ ...a, headers: Object.entries({ ...headers, allow: methods(headers.allow) }).sort() });

const sides = await Promise.all([start("old", process.env.OLD, 18971), start("new", process.env.NEW, 18972)]);
let different = 0;
try {
  for (const side of sides) {
    side.asked = 0;
    side.kept = {};
    side.callers = { nobody: [], key: ["pb_pk_test"], secret: ["pb_sk_test"], wrong: ["pb_sk_nothing"] };
  }
  const [old, now] = await Promise.all(sides.map(play));
  const statuses = {};
  old.forEach(([label, was], i) => {
    const after = now[i][1];
    statuses[was.status] = (statuses[was.status] ?? 0) + 1;
    const before = likeNew(was, after);
    if (sorted(before) === sorted(after)) return;
    different++;
    if (different > Number(process.env.SHOW ?? 25)) return;
    console.log(`\n${label}`);
    for (const part of ["status", "headers", "body"]) {
      const [a, b] = [JSON.stringify(before[part]), JSON.stringify(after[part])];
      if (a === b) continue;
      let at = 0;
      while (a[at] === b[at]) at++;
      const from = Math.max(0, at - 60);
      console.log(`  ${part}\n    old …${a.slice(from, at + 160)}\n    new …${b.slice(from, at + 160)}`);
    }
  });
  for (const [why, times] of Object.entries(meant)) console.log(`meant, ${times} times: ${why}`);
  if (process.env.KEEP) writeFileSync(process.env.KEEP, JSON.stringify(old, null, 1));
  console.log(`\n${old.length} requests, ${different} answered differently. Statuses: ${JSON.stringify(statuses)}`);
} finally {
  for (const side of sides) side.child.kill();
}
process.exitCode = different ? 1 : 0;
