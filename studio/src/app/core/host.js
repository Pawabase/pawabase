// Where Studio's calls go: the project's own address (Cloud), or Studio's own server (self-hosted), with a token Cloud signed for that project (projects.studio_session).
// The project's server checks the token on every call and holds it to the project's environments; nothing here is a secret of the
// server. The token lives ten minutes and is renewed before it runs out.

import { fn } from "@/app/cloud/pawabase";
import { ask } from "@/app/core/batch";
import { changed, forgetReads, hold, readOnce } from "@/app/core/reads";

/** Whether this is the build Pawabase Cloud serves (under /<org>/<project>), not an instance's own Studio. */
export const onCloud = typeof __STUDIO_CLOUD__ !== "undefined" && __STUDIO_CLOUD__;

const RENEW_BEFORE_MS = 90_000;

let current = null; // { project, apiUrl, token, expiresAt }
let renewing = null;

function remember(project, answer) {
  if (current && current.project !== project) forgetReads();
  current = {
    project,
    apiUrl: String(answer.api_url || "").replace(/\/$/, ""),
    // Where Studio's own calls go: an instance's Studio takes them itself and hands them to the services, so they never touch the project's gateway.
    base: local ? window.location.origin : String(answer.api_url || "").replace(/\/$/, ""),
    token: answer.token,
    expiresAt: answer.until || Date.now() + (answer.expires_in || 600) * 1000,
    name: answer.project?.name || project,
    type: answer.project?.type || "shared",
    logs: answer.logs || null,
  };
  return current;
}

/**
 * Self-hosted Studio is served by the instance's own studio service, which says so at /config.json and signs the operator's session
 * itself (POST /session with the operator password). With no such service, Studio is Pawabase Cloud's and asks Cloud instead.
 */
let local = null; // { mode, apiUrl, project }
const PASSWORD_KEY = "pb_operator";

export const selfHosted = () => local;

/** What this tab keeps so a reload opens at once: the instance, the key until it runs out, and what Studio last opened with. */
const HELD_KEY = "pb_studio_held";
const held = () => { try { return JSON.parse(sessionStorage.getItem(HELD_KEY)) || {}; } catch { return {}; } };
const holdOn = (more) => { try { sessionStorage.setItem(HELD_KEY, JSON.stringify({ ...held(), ...more })); } catch { /* asked again next time */ } };
/** Ask what Studio opens with again instead of using what the tab holds: the project itself was changed, or the person pressed Try again. */
export const openAfresh = () => { holdOn({ opened: null }); changed(); };

export async function detectSelfHosted() {
  if (onCloud) return (local = null);
  if (local) return local; // it does not change while the tab is open
  if (operatorPassword() && held().local) return (local = held().local);
  try {
    const response = await fetch("/config.json", { headers: { Accept: "application/json" } });
    const found = response.ok ? await response.json() : null;
    local = found?.mode === "self-hosted" ? found : null;
    if (local) holdOn({ local });
  } catch {
    local = null;
  }
  return local;
}

export const operatorPassword = () => { try { return sessionStorage.getItem(PASSWORD_KEY) || ""; } catch { return ""; } };
export const forgetOperator = () => { try { sessionStorage.removeItem(PASSWORD_KEY); sessionStorage.removeItem(HELD_KEY); } catch { /* nothing kept */ } };

/** Check the operator password with the studio service and keep it for this tab. Throws a 401 error when it is wrong. */
export async function signInOperator(password) {
  const response = await fetch("/session", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password }) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(data.message || "That password is not right."), { status: response.status });
  try { sessionStorage.setItem(PASSWORD_KEY, password); } catch { /* the tab will ask again */ }
  holdOn({ key: { ...data, until: Date.now() + (data.expires_in || 600) * 1000 } });
  return data;
}

async function localSession({ fresh = false } = {}) {
  let answer = fresh ? null : held().key;
  if (!answer || answer.until - Date.now() < RENEW_BEFORE_MS) answer = await signInOperator(operatorPassword());
  return { ...answer, api_url: answer.api_url || local.apiUrl, logs: { url: `${window.location.origin}/logs`, token: answer.token }, project: { name: answer.project?.name || local.project } };
}

/** Open Studio for *project* (its slug): ask Cloud (or, self-hosted, the studio service) for the address and a token. */
export async function connect(project) {
  if (current?.project === project && current.expiresAt - Date.now() > RENEW_BEFORE_MS) return current;
  return remember(project, local ? await localSession() : await fn("projects.studio_session", { project }));
}

async function renew() {
  if (!current) throw new Error("Studio is not connected to a project.");
  if (!renewing) {
    const project = current.project;
    renewing = (local ? localSession({ fresh: true }) : fn("projects.studio_session", { project, renew: true }))
      .then((answer) => remember(project, answer))
      .finally(() => { renewing = null; });
  }
  return renewing;
}

/** The connection, with a token that is good for a while yet. */
export async function connection({ force = false } = {}) {
  if (!current) throw new Error("Studio is not connected to a project.");
  if (force || current.expiresAt - Date.now() < RENEW_BEFORE_MS) await renew();
  return current;
}

/** The connection as it is now, for addresses that must be built synchronously (an image's src). */
export function connectionNow() {
  return current;
}

/** Fetch a Studio API path (``/studio/…``) with the token; a 401 renews the token once and tries again. */
export async function studioFetch(path, init = {}) {
  const send = async (force) => {
    const { base, token } = await connection({ force });
    return fetch(`${base}${path}`, { ...init, headers: { ...(init.headers || {}), apikey: token, Authorization: `Bearer ${token}` } });
  };
  const response = await send(false);
  return response.status === 401 ? send(true) : response;
}

/**
 * Send a body to a Studio API path and report how much of it has gone (``onProgress(fraction)``): what uploads use, since fetch
 * cannot report upload progress. A 401 renews the token once and sends again. Resolves to ``{ status, ok, text }``.
 */
export async function studioSend(path, { method = "PUT", headers = {}, body, onProgress } = {}) {
  const send = async (force) => {
    const { base, token } = await connection({ force });
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open(method, `${base}${path}`);
      Object.entries({ ...headers, apikey: token, Authorization: `Bearer ${token}` }).forEach(([name, value]) => xhr.setRequestHeader(name, value));
      if (onProgress) xhr.upload.onprogress = (event) => { if (event.lengthComputable) onProgress(event.loaded / event.total); };
      xhr.onload = () => resolve({ status: xhr.status, ok: xhr.status >= 200 && xhr.status < 300, text: xhr.responseText });
      xhr.onerror = () => reject(new Error("The upload could not reach the project's server. Check your connection and try again."));
      xhr.ontimeout = xhr.onerror;
      xhr.send(body);
    });
  };
  const response = await send(false);
  if (response.status !== 401) return response;
  onProgress?.(0);
  return send(true);
}

/** What Studio opens with: the project's record and what its database can do, from its server. Every page asks; the answer is kept until
 *  something is changed. After a reload Studio opens with the answer the tab holds, and asks again along with the page's own reads. */
export const studioSession = () => readOnce("session", openSession, { keep: 5 * 60_000 });

async function openSession() {
  const { opened } = held();
  if (opened?.project === current?.project && Date.now() - opened.at < 60 * 60_000) {
    const { project } = opened;
    ask("/studio/session", { along: true }).then(({ status, data }) => {
      if (status !== 200 || current?.project !== project) return;
      holdOn({ opened: { project, at: Date.now(), data } });
      hold("session", data); // the next page shows it
    }).catch(() => {});
    return opened.data;
  }
  const data = await loadSession();
  holdOn({ opened: { project: current.project, at: Date.now(), data } });
  return data;
}

async function loadSession() {
  const response = await studioFetch("/studio/session", { headers: { Accept: "application/json" } });
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!response.ok) {
    const refusal = typeof data?.error === "object" ? data.error : data; // the gateway wraps its answers in { error }
    const detail = refusal?.message || refusal?.detail || `Studio could not open (${response.status})`;
    throw Object.assign(new Error(detail), { status: response.status, code: refusal?.code || refusal?.error });
  }
  return data;
}

/** A Studio API address that carries the token in its query: what an ``<img>``, a video or a download link can open. */
export function studioUrl(path, from = "base") {
  const now = current;
  if (!now) return path;
  const joiner = path.includes("?") ? "&" : "?";
  return `${now[from]}${path}${joiner}apikey=${encodeURIComponent(now.token)}`;
}

/** The realtime console's socket address on the project's server. A browser cannot send headers with a socket, so the token the edge asks for goes in the query. */
export function studioSocketUrl(path) {
  return studioUrl(path, "apiUrl").replace(/^http/, "ws");
}

/** Fetch from the project's own log service (``/v1/…``, reached at the project's ``/logs``). A 401 renews the token once and tries again. */
export async function logsFetch(path, init = {}) {
  const send = async (force) => {
    const { logs } = await connection({ force });
    if (!logs) throw new Error("Logs are not switched on for this project.");
    return fetch(`${logs.url}${path}`, { ...init, headers: { ...(init.headers || {}), Authorization: `Bearer ${logs.token}`, apikey: logs.token } });
  };
  const response = await send(false);
  return response.status === 401 ? send(true) : response;
}
