// Reads that are asked for in the same moment travel as one request: POST /studio/api/batch, answered a line at a time as each is known.
import { studioFetch } from "@/app/core/host";

const WAIT_MS = 10; // a page's components ask within the same tick or two
const MOST = 40;

let queue = [];
let timer = null;
let offered = true; // a project on an older version has no batch: its reads go one by one

function parsed(text) {
  try { return text ? JSON.parse(text) : null; } catch { return text; }
}

async function alone(call) {
  try {
    const response = await studioFetch(call.path, { headers: { Accept: "application/json" } });
    call.resolve({ status: response.status, data: parsed(await response.text()), requestId: response.headers.get("x-request-id") });
  } catch (error) { call.reject(error); }
}

async function send(calls) {
  if (!offered) { calls.forEach(alone); return; }
  const waiting = new Map(calls.map((call, i) => [i, call]));
  const settle = (line) => {
    if (!line.trim()) return;
    const { id, status, body } = JSON.parse(line);
    waiting.get(id)?.resolve({ status, data: body, requestId: body?.request_id });
    waiting.delete(id);
  };
  try {
    const response = await studioFetch("/studio/api/batch", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/x-ndjson" },
      body: JSON.stringify({ calls: calls.map((call) => call.path) }),
    });
    if ([403, 404, 405].includes(response.status)) { offered = false; calls.forEach(alone); return; }
    if (!response.ok) {
      const data = parsed(await response.text());
      calls.forEach((call) => call.resolve({ status: response.status, data, requestId: response.headers.get("x-request-id") }));
      return;
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let rest = "";
    for (;;) {
      const { done, value } = await reader.read();
      rest += done ? decoder.decode() : decoder.decode(value, { stream: true });
      const lines = rest.split("\n");
      rest = lines.pop();
      lines.forEach(settle);
      if (done) break;
    }
    settle(rest);
    waiting.forEach((call) => call.reject(new Error("The connection to the project closed before it answered.")));
  } catch (error) {
    waiting.forEach((call) => call.reject(error));
  }
}

function flush() {
  timer = null;
  const calls = queue;
  queue = [];
  for (let i = 0; i < calls.length; i += MOST) send(calls.slice(i, i + MOST));
}

/** Read one address (``/studio/api/platform/…`` or ``/logs/v1/…``): ``{ status, data, requestId }``. Fails only when nothing answered. */
export function ask(path, { along = false } = {}) {
  return new Promise((resolve, reject) => {
    queue.push({ path, resolve, reject });
    if (along) return; // no hurry: it goes with whatever is asked next
    timer ??= setTimeout(flush, WAIT_MS);
  });
}
