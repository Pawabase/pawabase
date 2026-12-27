// Calls from the browser go to the Studio API of the project's own server, never to the services directly:
// /studio/api/platform → API, /auth → Akountz, /realtime → Angula. The project's server checks the Cloud-signed token (see host.js)
// and holds every call to this project.
import { ask } from "@/app/core/batch";
import { changed, useRead } from "@/app/core/reads";
import { studioFetch, studioSend, studioUrl } from "@/app/core/host";
import { noteFailure, requestIdOf } from "@/app/cloud/failures";

export class ApiError extends Error {
  constructor(status, body) {
    super(describe(body) || `Request failed (${status})`);
    this.status = status;
    this.body = body;
    this.requestId = body && typeof body === "object" ? body.request_id || undefined : undefined;
  }
}

function describe(body) {
  if (!body) return "";
  if (typeof body === "string") return body;
  // A failure the API explains: what broke and where in your code, what to try, and the request to look up. Never a traceback.
  if (body.failure) {
    const f = body.failure;
    const where = f.where && f.where[0] ? ` at ${f.where[0]}` : "";
    return [`${f.kind}: ${f.message}${where}.`, f.hint, body.request_id && `Request ${body.request_id}.`].filter(Boolean).join(" ");
  }
  if (body.hint && body.message) return `${body.message} ${body.hint}`;
  const detail = body.detail ?? body.message ?? body.error;
  if (Array.isArray(detail)) return detail.map((d) => d.msg || JSON.stringify(d)).join("; ");
  if (detail && typeof detail === "object") return JSON.stringify(detail);
  return detail || "";
}

const BATCHED = ["platform", "auth", "realtime", "telemetry"];

function failed(status, data, requestId, path) {
  const error = new ApiError(status, data);
  error.requestId ||= requestId || undefined;
  if (status !== 401) noteFailure({ status, message: error.message, requestId: error.requestId, path });
  return error;
}

export async function api(method, path, body, { service = "platform", params } = {}) {
  const query = new URLSearchParams(Object.entries(params || {}).filter(([, v]) => v !== undefined && v !== null && v !== "")).toString();
  const address = `/studio/api/${service}${path}${query && `${path.includes("?") ? "&" : "?"}${query}`}`;
  if (method === "GET" && BATCHED.includes(service)) {
    const { status, data, requestId } = await ask(address);
    if (status >= 400) throw failed(status, data, requestId, path);
    return data;
  }
  const response = await studioFetch(address, {
    method,
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (method !== "GET") changed();
  if (!response.ok) throw failed(response.status, data, requestIdOf(response, data), path);
  return data;
}

export const get = (path, opts) => api("GET", path, undefined, opts);
export const post = (path, body, opts) => api("POST", path, body ?? {}, opts);
export const put = (path, body, opts) => api("PUT", path, body, opts);
export const patch = (path, body, opts) => api("PATCH", path, body, opts);
export const del = (path, opts) => api("DELETE", path, undefined, opts);

/** Where a read is held, for the few that share one another way. */
export const apiKey = (path, { service, params } = {}) => `api ${JSON.stringify([service || "platform", path, params])}`;

/**
 * Load something from the bridge; `reload()` fetches it again. Components that ask for the same thing share one request and its answer.
 * `interval` refreshes it while someone is looking; `keep` is how long an answer is good for when a page opens again.
 */
export function useApi(path, { service, params, interval, keep } = {}) {
  return useRead(path ? apiKey(path, { service, params }) : null, () => get(path, { service, params }), { interval, keep });
}

export function envPath(env, rest = "") {
  return `${rest}`;
}

async function sent(path, init) {
  const { status, ok, text } = await studioSend(path, init);
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  changed();
  if (!ok) throw new ApiError(status, data);
  return data;
}

/**
 * Upload one file as Studio. The bytes go through Studio's own authority, not a signed URL and not the bucket's application policies.
 * `onProgress(fraction)` hears how much has been sent.
 */
export function uploadObject(env, bucket, key, file, { onProgress } = {}) {
  const path = key.split("/").map(encodeURIComponent).join("/");
  return sent(`/studio/api/object/${encodeURIComponent(bucket)}/${path}`, {
    method: "PUT",
    headers: { "Content-Type": file.type || "application/octet-stream" },
    body: file,
    onProgress,
  });
}

/** Add a file to a knowledge base. The server reads its text. */
export function uploadDocument(env, base, file, { onProgress } = {}) {
  const form = new FormData();
  form.append("file", file);
  return sent(`/studio/api/document/${encodeURIComponent(base)}`, { method: "POST", body: form, onProgress });
}

/** Set a user's picture as Studio: the image is stored in the environment's avatar bucket and the user's `avatar_url` points at it. */
export function uploadAvatar(env, userId, file, { onProgress } = {}) {
  return sent(`/studio/api/avatar/${encodeURIComponent(userId)}`, {
    method: "PUT",
    headers: { "Content-Type": file.type || "application/octet-stream" },
    body: file,
    onProgress,
  });
}

/** The address Studio serves one object at, for previews and downloads. */
export function studioObjectUrl(env, bucket, key, query = "") {
  return studioUrl(`/studio/api/object/${encodeURIComponent(bucket)}/${key.split("/").map(encodeURIComponent).join("/")}${query}`);
}

/** Save a definition; the table follows. When that would delete or rewrite data the server says so first, and the person is asked once. */
export async function saveDefinition(path, draft) {
  try {
    return await put(path, draft);
  } catch (error) {
    const found = error?.status === 409 ? (error.body?.detail ?? error.body) : null;
    if (found?.error !== "confirm_required") throw error;
    const list = (found.changes || []).map((change) => `• ${change.detail}`).join("\n");
    if (!window.confirm(`Saving this deletes or rewrites data:\n\n${list}\n\nThe change is kept in History, and the table can be reverted. Save anyway?`)) throw new Error("Not saved");
    return put(path, { ...draft, confirm: found.confirm });
  }
}

