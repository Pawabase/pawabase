// Help and support, shared by the dashboard and Studio: the last request that failed (so a support message carries its id and nobody has
// to ask "what did you click?"), where the person is (organization, project, environment), the Help menu's links, and sending a message.
import { fn, publicFn } from "@/app/cloud/pawabase";
import { getLastFailure } from "@/app/cloud/failures";

const listeners = new Set();

export { getLastFailure, noteFailure, requestIdOf } from "@/app/cloud/failures";

const STATIC = new Set(["orgs", "invite", "account", "connect", "claim", "pricing", "privacy", "terms", "acceptable-use", "security", "login", "signup",
  "forgot", "reset", "verify", "confirm-email", "auth", "status", "changelog"]);
const DASHBOARD = new Set(["projects", "marketplace", "billing", "settings", "account", "team", "plans", "upgrade", "activity"]);

/** Where the person is, read from the address: /<org>/<project>/<environment>/… is Studio, /<org>/… the dashboard. */
export function whereAmI() {
  const parts = window.location.pathname.split("/").filter(Boolean);
  if (!parts.length || STATIC.has(parts[0])) return { page: window.location.pathname };
  const [org, project] = parts;
  const environment = "";
  if (!project || DASHBOARD.has(project)) return { org, page: window.location.pathname };
  return { org, project, environment, page: window.location.pathname };
}

function browser() {
  const ua = navigator.userAgent;
  const name = /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Firefox\//.test(ua) ? "Firefox" : /Safari\//.test(ua) ? "Safari" : "Other";
  const os = /Mac OS X/.test(ua) ? "macOS" : /Windows/.test(ua) ? "Windows" : /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS" : /Linux/.test(ua) ? "Linux" : "";
  return `${name}${os ? ` on ${os}` : ""}, ${window.innerWidth}×${window.innerHeight}`;
}

let linksPromise = null;
/** What the Help menu offers (asked once per page load). */
export function helpLinks() {
  linksPromise ||= publicFn("help.links").catch(() => {
    linksPromise = null;
    return { docs: "https://docs.pawabase.com", status: "/status", email: "teams@pawabase.com", chat: null, community: null, reply_hours: 4 };
  });
  return linksPromise;
}

/** Send a question, bug report or feedback with where the person is and the last failed request. */
export function sendSupport({ kind, message, rating, failure = getLastFailure() }) {
  const here = whereAmI();
  return fn("support.send", {
    kind, message, rating, ...here,
    request_id: failure?.requestId || undefined,
    context: { browser: browser(), error: failure ? `${failure.status || ""} ${failure.message}`.trim() : undefined, failed_path: failure?.path, failed_at: failure?.at },
  });
}

/** Open the support form from anywhere (an error screen, a toast): a window event, so the UI kit needs nothing from here. Answers false when
 *  no Help menu is on the page to open it. */
export function openSupport(detail = {}) {
  if (!listeners.size) return false;
  window.dispatchEvent(new CustomEvent("pawabase:support", { detail }));
  return true;
}
export function onOpenSupport(listener) {
  const handle = (event) => listener(event.detail || {});
  listeners.add(handle);
  window.addEventListener("pawabase:support", handle);
  return () => { listeners.delete(handle); window.removeEventListener("pawabase:support", handle); };
}

/** An email to support with the details filled in: for when the form cannot be shown (signed out, or the page itself failed). */
export function supportMailto(email = "teams@pawabase.com", { subject = "Help with Pawabase", error } = {}) {
  const here = whereAmI();
  const failure = getLastFailure();
  const lines = ["", "", "--", `Page: ${here.page}`, here.org && `Organization: ${here.org}`, here.project && `Project: ${here.project}`, here.environment && `Environment: ${here.environment}`,
    (failure?.requestId || error?.requestId) && `Request id: ${error?.requestId || failure.requestId}`, error?.message && `Error: ${error.message}`, `Browser: ${browser()}`].filter(Boolean);
  return `mailto:${email}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(lines.join("\n"))}`;
}

// ── live chat (Crisp), loaded only when someone asks for it ─────────────────

let crispLoaded = false;
export function openChat(chat, me) {
  if (!chat?.id) return false;
  const here = whereAmI();
  if (!crispLoaded) {
    crispLoaded = true;
    window.$crisp = window.$crisp || [];
    window.CRISP_WEBSITE_ID = chat.id;
    const script = document.createElement("script");
    script.src = "https://client.crisp.chat/l.js";
    script.async = true;
    document.head.appendChild(script);
  }
  if (me?.email) window.$crisp.push(["set", "user:email", [me.email]]);
  if (me?.name) window.$crisp.push(["set", "user:nickname", [me.name]]);
  const data = [["page", here.page], ["organization", here.org], ["project", here.project], ["environment", here.environment], ["request_id", getLastFailure()?.requestId]].filter(([, v]) => v);
  if (data.length) window.$crisp.push(["set", "session:data", [data]]);
  window.$crisp.push(["do", "chat:show"]);
  window.$crisp.push(["do", "chat:open"]);
  return true;
}
