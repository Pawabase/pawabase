// Runs one call of one function, in a sandbox made for that call and thrown away after it.
//
// The functions service sends everything the call needs in the request's body: four bytes of length, a JSON head (the function's code, its
// values, and the request someone made), then that request's own body. So nothing of a function is kept here, one never sees another's code or
// values, and deploying needs no restart. What it logged goes back in a header the service takes off.

const MAX_LOG = 8000;

function text(value) {
  if (typeof value === "string") return value;
  if (value instanceof Error) return String(value); // its stack is about the built code, not what was written
  try { return JSON.stringify(value) ?? String(value); } catch { return String(value); }
}

function recorder() {
  const lines = [];
  let size = 0;
  for (const level of ["log", "info", "warn", "error", "debug"]) {
    console[level] = (...parts) => {
      if (size >= MAX_LOG) return;
      const line = parts.map(text).join(" ").slice(0, MAX_LOG - size);
      size += line.length;
      lines.push([level === "log" || level === "debug" ? "info" : level, line]);
    };
  }
  return lines;
}

const encoded = (value) => btoa(String.fromCharCode(...new TextEncoder().encode(JSON.stringify(value))));

async function run(outer) {
  const raw = new Uint8Array(await outer.arrayBuffer());
  const length = new DataView(raw.buffer).getUint32(0);
  const head = JSON.parse(new TextDecoder().decode(raw.subarray(4, 4 + length)));
  const body = raw.subarray(4 + length);
  const logs = recorder();
  let response, failed = "";
  try {
    const module = { exports: {} };
    new Function("module", "exports", head.code)(module, module.exports);
    const made = module.exports.default ?? module.exports;
    const call = typeof made === "function" ? made : made?.fetch?.bind(made);
    if (!call) throw new Error("Export a function: export default async (request, context) => new Response(\"Hello\")");
    const request = new Request(head.url, { method: head.method, headers: head.headers, ...(body.length ? { body } : {}) });
    const answer = await call(request, { env: head.env, user: head.user, path: head.path });
    response = answer instanceof Response ? answer : answer === undefined ? new Response(null, { status: 204 }) : typeof answer === "string" ? new Response(answer) : Response.json(answer);
  } catch (error) {
    failed = String(error);
    console.error(error);
    response = Response.json({ error: "function_failed", message: "The function failed." }, { status: 500 });
  }
  const headers = new Headers(response.headers);
  headers.set("x-pawabase-logs", encoded(logs));
  if (failed) headers.set("x-pawabase-failed", "1");
  return new Response(response.body, { status: response.status, headers });
}

addEventListener("fetch", (event) => event.respondWith(run(event.request)));
