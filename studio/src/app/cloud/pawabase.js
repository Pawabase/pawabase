/**
 * Pawabase's client for its own backend: Akountz for identity and organizations (`/auth/v1`), Cloud's own actions for everything else (`/rest/v1/x/cloud`).
 *
 * A session is one person signed in to one organization at a time: the organization is part of the access token, which is how the backend
 * knows who may do what. Tokens live in localStorage; an expired access token is refreshed once, shared by every request waiting for it.
 */

import { noteFailure, requestIdOf } from "@/app/cloud/failures";

/** Where Cloud's own API is: what the page says (`<meta name="pawabase-cloud">`, put there by Cloud, so one build fits every site), or the site itself. */
const said = typeof document === "undefined" ? "" : document.querySelector('meta[name="pawabase-cloud"]')?.content;
const URL_BASE = (said || import.meta.env.VITE_PAWABASE_URL || (typeof window === "undefined" ? "" : window.location.origin)).replace(/\/$/, "");
const KEY = import.meta.env.VITE_PAWABASE_KEY || "";
const STORE = "pawabase-cloud.session";

export class ApiError extends Error {
  constructor(status, body) {
    const detail = body && typeof body === "object" ? body.message || body.detail || body.error : body;
    super(typeof detail === "string" ? detail : detail ? JSON.stringify(detail) : `Request failed (${status})`);
    this.status = status;
    this.code = body && typeof body === "object" ? body.error : undefined;
    this.details = body && typeof body === "object" ? body.details : undefined;
    this.requestId = body && typeof body === "object" ? body.request_id || undefined : undefined;
  }
}

const listeners = new Set();
let session = read();

function read() {
  try {
    return JSON.parse(localStorage.getItem(STORE) || "null");
  } catch {
    return null;
  }
}

function save(next) {
  session = next;
  try {
    if (next) localStorage.setItem(STORE, JSON.stringify(next));
    else localStorage.removeItem(STORE);
  } catch {
    /* private mode: the session lasts until the page closes */
  }
  listeners.forEach((fn) => fn(session));
}

export const getSession = () => session;
export const onSession = (fn) => (listeners.add(fn), () => listeners.delete(fn));

function claims(token) {
  try {
    return JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
  } catch {
    return {};
  }
}

/** What the access token says: who, and which organization and role. */
export function who() {
  if (!session) return null;
  const c = claims(session.access_token);
  return { id: c.sub, email: c.email, name: c.name || "", picture: c.picture || null, org: c.org || null, role: c.org_role || null, verified: c.email_verified !== false, operator: c.operator === true };
}

function remember(data) {
  const c = claims(data.access_token);
  save({ access_token: data.access_token, refresh_token: data.refresh_token, expires_at: (c.exp || 0) * 1000 });
  return who();
}

const FRESH_SIGN_IN = "pawabase.mfa.fresh";

/** This browser just signed in. The reminder keeps the mark until it has decided whether to ask. */
export function markFreshSignIn() {
  try { sessionStorage.setItem(FRESH_SIGN_IN, "1"); } catch { /* a private window simply is not reminded */ }
}

export function peekFreshSignIn() {
  try { return sessionStorage.getItem(FRESH_SIGN_IN) === "1"; } catch { return false; }
}

export function clearFreshSignIn() {
  try { sessionStorage.removeItem(FRESH_SIGN_IN); } catch { /* already gone */ }
}

async function send(method, path, { body, token } = {}) {
  const headers = { apikey: KEY };
  if (body !== undefined) headers["content-type"] = "application/json";
  if (token) headers.authorization = `Bearer ${token}`;
  let response;
  try {
    response = await fetch(URL_BASE + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    noteFailure({ status: 0, message: "Cannot reach the server", path });
    throw new ApiError(0, "Cannot reach the server. Check your connection and try again.");
  }
  const text = await response.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!response.ok) {
    const error = new ApiError(response.status, data);
    error.requestId ||= requestIdOf(response, data) || undefined;
    if (response.status !== 401) noteFailure({ status: response.status, message: error.message, requestId: error.requestId, path });
    throw error;
  }
  return data;
}

let refreshing = null;

/** Trade the refresh token for a new session, optionally scoped to an organization (`null` leaves the scope as it is). */
export function refresh(org) {
  if (!session?.refresh_token) {
    signedOut();
    return Promise.reject(new ApiError(401, "Your session ended. Sign in again."));
  }
  if (!refreshing) {
    const body = { grant_type: "refresh_token", refresh_token: session.refresh_token, ...(org ? { org } : {}) };
    refreshing = send("POST", "/auth/v1/token", { body })
      .then(remember)
      .catch((error) => {
        // Moving into an organization the person is not in (or one that is suspended, or needs a second factor) is refused before the
        // session is touched: it stays good, so keep it. Only a session the server no longer accepts ends here.
        const refusedOrg = org && error.status === 403;
        if (!refusedOrg && (error.status === 401 || error.status === 403 || error.status === 400)) save(null);
        throw error;
      })
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

/** There is no session: tell whoever listens (the dashboard and Studio send the browser to the sign-in page at once). */
function signedOut() {
  save(null);
}

async function authed(method, path, options = {}) {
  if (!session) {
    signedOut();
    throw new ApiError(401, "Your session ended. Sign in again.");
  }
  if (session.expires_at && session.expires_at - Date.now() < 20_000) await refresh();
  try {
    return await send(method, path, { ...options, token: session.access_token });
  } catch (error) {
    if (error.status === 401) {
      await refresh();
      return send(method, path, { ...options, token: session.access_token });
    }
    throw error;
  }
}

// ── identity ─────────────────────────────────────────────────────────────

/** `newsletter` is the sign-up box: true or false is kept as the person's choice of product news by email. */
export async function signUp(email, password, name, next, newsletter) {
  const data = await send("POST", "/auth/v1/signup", { body: { email, password, ...(name ? { name } : {}), ...(next ? { next } : {}), ...(typeof newsletter === "boolean" ? { newsletter } : {}) } });
  if (!data.access_token) return { confirm: true };
  markFreshSignIn();
  return { user: remember(data) };
}

export async function signIn(email, password) {
  const data = await send("POST", "/auth/v1/token", { body: { grant_type: "password", email, password } });
  if (data.mfa_required) return { mfa: data };
  markFreshSignIn();
  return { user: remember(data) };
}

export async function verifyMfa(mfa, code) {
  const factor = mfa.factors?.[0];
  const data = await send("POST", "/auth/v1/mfa/verify", { body: { mfa_token: mfa.mfa_token, code, ...(factor ? { factor_id: factor.id } : {}) } });
  markFreshSignIn();
  return { user: remember(data) };
}

/** Google / GitHub sign-in: which providers the backend has keys for, where to send the browser, and how to take the session it hands back. */
export const oauthProviders = () => send("GET", "/auth/v1/oauth/providers").then((r) => r.data).catch(() => []);
/** An address on the Pawabase API, for links the browser opens or downloads itself (badge cards, share pages). */
export const apiUrl = (path) => `${URL_BASE}${path}`;
export const oauthStartUrl = (provider, next) => `${URL_BASE}/auth/v1/oauth/${provider}/start${next ? `?next=${encodeURIComponent(next)}` : ""}`;

export function finishOAuth(packed) {
  const b64 = packed.replace(/-/g, "+").replace(/_/g, "/");
  const { session: data, next } = JSON.parse(decodeURIComponent(escape(atob(b64 + "=".repeat((4 - (b64.length % 4)) % 4)))));
  if (data.mfa_required) return { mfa: data, next };
  remember(data);
  markFreshSignIn();
  return { next };
}

export async function signOut() {
  try {
    if (session) await send("POST", "/auth/v1/logout", { body: { scope: "local" }, token: session.access_token });
  } catch {
    /* the session is gone locally either way */
  }
  save(null);
}

/** The link in the confirmation email: proves the address is theirs. A signed-in person then trades for a fresh token, so the banner goes. */
export async function confirmEmail(token) {
  await send("POST", "/auth/v1/verify", { body: { token } });
  if (session?.refresh_token) await refresh(null).catch(() => {});
}
export const resendVerification = () => authed("POST", "/auth/v1/verify/resend", { body: {} });

/** The person's own account: profile, email, password, authenticator apps, recovery codes, sign-in protections and sessions. */
export const account = {
  get: () => authed("GET", "/auth/v1/account"),
  /** Whether this person may create projects now (Cloud can limit creation to an allowlist). Unknown counts as yes: the server decides. */
  canCreateProjects: () => authed("GET", "/auth/v1/user").then((user) => user?.can_create_projects !== false).catch(() => true),
  /** Names and emails travel in the access token: trade for a fresh one so the header shows the change. */
  rename: (name) => authed("PATCH", "/auth/v1/account", { body: { name } }).then(async (data) => { await refresh(null).catch(() => {}); return data; }),
  /** Which picture to show: a provider they signed in with (`google`, `github`), or `none` for initials. Fresh token so the top bar shows it. */
  setPicture: (picture) => authed("PATCH", "/auth/v1/account", { body: { picture } }).then(async (data) => { await refresh(null).catch(() => {}); return data; }),
  changeEmail: (email, password) => authed("POST", "/auth/v1/account/email", { body: { email, password } }),
  cancelEmailChange: () => authed("POST", "/auth/v1/account/email/cancel", { body: {} }),
  /** The link in the email to the new address: no sign-in needed. A signed-in person trades for a fresh token. */
  confirmEmailChange: async (token) => {
    const data = await send("POST", "/auth/v1/account/email/confirm", { body: { token } });
    if (session?.refresh_token) await refresh(null).catch(() => {});
    return data;
  },
  password: (current, next) => authed("POST", "/auth/v1/user/password", { body: { current_password: current, password: next } }),
  enroll: (name) => authed("POST", "/auth/v1/factors", { body: { name } }),
  confirmFactor: (id, code) => authed("POST", `/auth/v1/factors/${id}/verify`, { body: { code } }),
  removeFactor: (id, password) => authed("POST", `/auth/v1/factors/${id}/remove`, { body: { password } }),
  recoveryCodes: (password) => authed("POST", "/auth/v1/account/recovery-codes", { body: { password } }),
  security: (changes) => authed("PUT", "/auth/v1/account/security", { body: changes }),
  /** Product news by email; `source` is "prompt" (the one-time question) or "account" (the Profile switch). */
  newsletter: (subscribed, source = "account") => authed("PUT", "/auth/v1/account/newsletter", { body: { subscribed, source } }),
  sessions: () => authed("GET", "/auth/v1/account/sessions").then((r) => r.data),
  endSession: (id) => authed("POST", `/auth/v1/account/sessions/${id}/end`, { body: {} }),
  endOthers: () => authed("POST", "/auth/v1/account/sessions/end-others", { body: {} }),
};

export const requestReset = (email) => send("POST", "/auth/v1/recover", { body: { email } });
export const confirmReset = (token, password) => send("POST", "/auth/v1/recover/confirm", { body: { token, password } });

// ── organizations (Akountz) ──────────────────────────────────────────────

export const orgs = {
  mine: () => authed("GET", "/auth/v1/orgs").then((r) => r.data),
  get: (slug) => authed("GET", `/auth/v1/orgs/${slug}`),
  create: (slug, name) => authed("POST", "/auth/v1/orgs", { body: { slug, name } }),
  rename: (slug, name) => authed("PATCH", `/auth/v1/orgs/${slug}`, { body: { name } }),
  remove: (slug) => authed("DELETE", `/auth/v1/orgs/${slug}`),
  members: (slug) => authed("GET", `/auth/v1/orgs/${slug}/members`).then((r) => r.data),
  setRole: (slug, userId, role) => authed("PUT", `/auth/v1/orgs/${slug}/members/${userId}`, { body: { role } }),
  removeMember: (slug, userId) => authed("DELETE", `/auth/v1/orgs/${slug}/members/${userId}`),
  invitations: (slug) => authed("GET", `/auth/v1/orgs/${slug}/invitations`).then((r) => r.data),
  invite: (slug, email, role, redirectTo) => authed("POST", `/auth/v1/orgs/${slug}/invitations`, { body: { email, role, redirect_to: redirectTo } }),
  revokeInvitation: (slug, id) => authed("DELETE", `/auth/v1/orgs/${slug}/invitations/${id}`),
  acceptInvitation: (token) => authed("POST", "/auth/v1/invitations/accept", { body: { token } }),
};

/** Make the session belong to *slug* (a no-op when it already does). */
export async function enterOrg(slug) {
  if (who()?.org === slug) return who();
  return refresh(slug);
}

// ── actions ────────────────────────────────────────────────────────────

/** Call a Cloud action as the signed-in person, for the organization the session is in. */
// Some rows carry `limits` as JSON text, sometimes encoded more than once by the time they arrive. Decode those fields back into
// objects wherever they appear in an action's answer.
const JSON_FIELDS = new Set(["features", "limits", "project_limits"]);

function decodeJson(value) {
  let current = value;
  for (let i = 0; i < 5 && typeof current === "string"; i += 1) {
    try { current = JSON.parse(current); } catch { return value; }
  }
  return current;
}

function revive(value) {
  if (Array.isArray(value)) return value.map(revive);
  if (!value || typeof value !== "object") return value;
  const out = {};
  for (const [key, item] of Object.entries(value)) out[key] = revive(JSON_FIELDS.has(key) ? decodeJson(item) : item);
  return out;
}

export async function fn(name, input = {}) {
  const answer = await authed("POST", `/rest/v1/x/cloud/${name}`, { body: input });
  return revive(answer && typeof answer === "object" && "data" in answer && Object.keys(answer).length === 1 ? answer.data : answer);
}

/** A custom route of Pawabase (a flow behind a policy), as the signed-in person: the organization comes from the session. */
export async function route(path) {
  return revive(await authed("GET", `/rest/v1${path}`));
}

/** A Pawabase resource's list, as the signed-in person. Pawabase itself keeps it to their organization (a policy), so nothing is sent but sorting and paging. */
export async function listRecords(resource, params = {}) {
  const query = new URLSearchParams(params).toString();
  return revive(await authed("GET", `/rest/v1/${resource}${query ? `?${query}` : ""}`));
}

/** The same without signing in. */
export async function listPublic(resource, params = {}) {
  const query = new URLSearchParams(params).toString();
  return revive(await send("GET", `/rest/v1/${resource}${query ? `?${query}` : ""}`));
}

const PROJECT_STATES = { provisioning: "creating", active: "running", stopped: "paused", failed: "failed" };

/** A project as the dashboard shows it: a plain state, and the address of its API once it is running. Nothing about where it is hosted. */
export function projectView(row) {
  const state = PROJECT_STATES[row.state] || "creating";
  const { domain, secure, studio_ready: ready, ...rest } = row;
  return { ...rest, state, endpoints: state === "running" && domain ? { api: `${secure ? "https" : "http"}://${domain}` } : {}, studio: state === "running" && !!ready };
}

export const overviewView = (overview) => ({ ...overview, projects: (overview.projects || []).map(projectView) });

/** Whole days from now until *iso* (never below 0). */
export const daysLeft = (iso) => (iso ? Math.max(0, Math.ceil((new Date(iso).getTime() - Date.now()) / 86_400_000)) : null);

/** Pay as you go: the organization's balance, this month, settings and add-ons (`billing.*` actions). Amounts are kobo. */
export const billing = {
  overview: () => fn("billing.overview"),
  topup: (amount) => fn("billing.topup", { amount, return_url: `${window.location.origin}${window.location.pathname}` }),
  startRenewal: (amount, interval) => fn("billing.renewal.start", { amount, interval, return_url: `${window.location.origin}${window.location.pathname}` }),
  cancelRenewal: () => fn("billing.renewal.cancel"),
  choosePlan: (plan, interval = "monthly") => fn("billing.plan", { plan, interval, return_url: `${window.location.origin}${window.location.pathname}` }),
  syncPlan: () => fn("billing.plan.sync"),
  syncRenewal: () => fn("billing.renewal.sync"),
  verify: (reference) => fn("billing.verify", { reference }),
  settings: (values) => fn("billing.settings", values),
};

/** The public price list (no sign-in). */
export const prices = () => publicFn("prices.public");

export const publicFn = async (name, input = {}) => {
  const answer = await send("POST", `/rest/v1/x/cloud/${name}`, { body: input });
  return revive(answer && typeof answer === "object" && "data" in answer ? answer.data : answer);
};
