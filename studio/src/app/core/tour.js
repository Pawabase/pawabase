// The Studio guide: a short list of goals, and for each one a few steps that point at the real parts of Studio.
//
// The first time someone opens Studio they pick what they want to do (build an API, add sign-in, ...) and follow only that guide; the others stay
// one click away and show a tick once finished. A step highlights the element marked `data-tour="<target>"` (sidebar items, the top bar, the
// terminal button) and, when it names a `section`, opens that page first so there is something real behind the spotlight.
//
//   pic       the picture of the step (app/shell/tour/Pictures.jsx)
//   query     opens a view inside the page, such as "?view=events"
//   needs     the part of a project the step is about: left out when the project was set up without it
//   cloud     only on Pawabase Cloud; `own` replaces the body on an instance you run yourself
//   advance   makes a step interactive: the person does the thing and the guide moves on ({ on: "click" } or { on: "key", key: "k" })
//   try       a command to copy and run in the terminal ({ label, command })
//   cta       the last step of a guide can offer one real action ({ label, section })
//
// Every sentence here must be true of the page it opens. When a page changes, change its step.

export const PATHS = [
  { id: "basics", pic: "sidebar", title: "Find your way around", blurb: "Environments, the menu, search and the terminal.", start: true },
  { id: "api", pic: "table", title: "Build an API", blurb: "Tables, access rules, keys and your first request." },
  { id: "auth", pic: "signin", title: "Add sign-in", blurb: "Users, sign-in methods, emails and who can call you." },
  { id: "media", pic: "storage", title: "Files and live updates", blurb: "Buckets, share links and realtime." },
  { id: "automate", pic: "functions", title: "Run your own code", blurb: "Functions, events, schedules and webhooks.", needs: "functions" },
  { id: "operate", pic: "traffic", title: "Run it well", blurb: "Watch it, back it up and publish its status." },
];

const wrapUp = (path, title, body, extra = {}) => ({ path, pic: "done", title, body, place: "center", last: true, ...extra });

export const STEPS = [
  // ── basics ──────────────────────────────────────────────────────────────────────────────────────────────
  { path: "basics", pic: "env", title: "Project and environment", body: "Everything you see belongs to the project and environment named in this menu. Each environment has its own data, keys and settings.", target: "env-menu", place: "bottom", advance: { on: "click" }, hint: "Click it to look" },
  { path: "basics", pic: "sidebar", title: "The menu", body: "Build holds what your app is made of, Connect how others reach it, Monitor how it is doing, and Project its upkeep. Overview shows your API keys and the latest requests as they arrive.", target: "nav-overview", section: "overview", place: "right" },
  { path: "basics", pic: "search", title: "Jump to anything", body: "Search finds pages, the sections inside them and actions, so you do not have to remember where something lives.", target: "search", place: "right", hint: "Press ⌘K (or Ctrl K) any time" },
  { path: "basics", pic: "pawa", cloud: true, title: "Ask Pawa", body: "Say what you want built or changed, and Pawa does it in this project.", target: "ask-pawa", place: "bottom" },
  { path: "basics", pic: "terminal", title: "The terminal", body: "A terminal for your backend: read data, call your API and more. Type help to see every command.", target: "terminal", place: "top", advance: { on: "key", key: "j" }, hint: "Press ⌘J (or Ctrl J)", try: { label: "Then try", command: "http get /health" } },
  wrapUp("basics", "You know where things are", "Pick another guide whenever you like. A good next one is Build an API.", { next: "api" }),

  // ── api ─────────────────────────────────────────────────────────────────────────────────────────────────
  { path: "api", pic: "table", title: "Create a table", body: "Under Database, give a table its columns and who may use it. It gets a REST API, live updates and access rules.", target: "nav-data", section: "tables", place: "right" },
  { path: "api", pic: "saved", title: "Saving changes it", body: "Saving a table changes the real one straight away. Migrations, under Database, records every change; open one to see what it did or to undo it.", target: "nav-data", section: "history", place: "right" },
  { path: "api", pic: "policy", title: "Policies", body: "Named conditions for who may do what, such as the owner of a record or a role. Tables and files point at them, so a rule is written once.", target: "nav-policies", section: "policies", place: "right" },
  { path: "api", pic: "keys", title: "API keys", body: "Each environment has its own keys: publishable ones for apps in a browser, secret ones for your servers. Keep secret keys out of the browser.", target: "nav-settings", section: "settings", query: "?section=keys", place: "right" },
  { path: "api", pic: "connect", title: "Connect", body: "Shows what you need to connect an app, a server or an AI assistant to this environment.", target: "connect", place: "bottom" },
  wrapUp("api", "You have an API", "Create a table, then call it from your app.", { next: "auth", cta: { label: "Create a table", section: "tables" } }),

  // ── auth ────────────────────────────────────────────────────────────────────────────────────────────────
  { path: "auth", pic: "users", title: "Users", body: "The people who sign in to your app, with organizations, invitations and roles.", target: "nav-users", section: "users", place: "right" },
  { path: "auth", pic: "signin", title: "How people sign in", body: "Choose how accounts are made and used under Sign-in & registration. Social providers and enterprise sign-in have their own pages beside it.", target: "nav-users", section: "users", query: "?section=signin", place: "right" },
  { path: "auth", pic: "policy", title: "Rules use the signed-in person", body: "A policy can read who is calling, so \"only the owner\" or \"admins only\" is one rule that every table using it follows.", target: "nav-policies", section: "policies", place: "right" },
  { path: "auth", pic: "access", title: "Who can call your API", body: "Set allowed origins, addresses and rate limits here, or switch on maintenance mode.", target: "nav-settings", section: "settings", query: "?section=access", place: "right" },
  { path: "auth", pic: "mail", needs: "mail", title: "Sign-in emails", body: "Confirmation and password-reset emails are yours to change: their wording and who they come from.", target: "nav-users", section: "users", query: "?section=emails", place: "right" },
  wrapUp("auth", "Sign-in is ready to set up", "Choose how people sign in, then try it from your app.", { next: "media", cta: { label: "Open Users & sign-in", section: "users" } }),

  // ── media ───────────────────────────────────────────────────────────────────────────────────────────────
  { path: "media", pic: "storage", title: "Buckets", body: "Images, videos, documents and any other files live in buckets, and each bucket has its own rules for who may do what.", target: "nav-storage", section: "storage", place: "right" },
  { path: "media", pic: "link", title: "Share one file", body: "A temporary link opens a single file until it expires or you revoke it, and nothing else.", target: "nav-storage", section: "storage", place: "right" },
  { path: "media", pic: "realtime", needs: "realtime", title: "Realtime", body: "Apps hear about changes as they happen. Try channels in the workbench, and see who is connected and which tables broadcast.", target: "nav-realtime", section: "realtime", place: "right" },
  wrapUp("media", "Files and live updates are yours", "Make a bucket, or open the realtime workbench and send a message.", { next: "automate", cta: { label: "Open Storage", section: "storage" } }),

  // ── automate ────────────────────────────────────────────────────────────────────────────────────────────
  { path: "automate", pic: "functions", title: "Functions", body: "Your own JavaScript or TypeScript, running beside your data. Write it here, try it, then deploy.", target: "nav-functions", section: "functions", place: "right" },
  { path: "automate", pic: "events", title: "Events", body: "Run a function when something happens, such as a record being created or a person signing up.", target: "nav-functions", section: "functions", query: "?view=events", place: "right" },
  { path: "automate", pic: "schedules", title: "Schedules", body: "Run a function on a timer: every night, every five minutes or on a cron expression.", target: "nav-functions", section: "functions", query: "?view=schedules", place: "right" },
  { path: "automate", pic: "secrets", title: "Variables and secrets", body: "Variables are what your code reads, shared by every function. Keep keys and passwords in Secrets: encrypted, and never shown again.", target: "nav-secrets", section: "secrets", place: "right" },
  { path: "automate", pic: "webhooks", title: "Webhooks", body: "Outgoing webhooks tell other systems what happened here. Incoming ones let them tell you, and run your code.", target: "nav-webhooks", section: "webhooks", place: "right" },
  { path: "automate", pic: "runs", title: "Runs", body: "What schedules, events, webhooks and your code's queue started, and how each went.", target: "nav-functions", section: "functions", query: "?view=runs", place: "right" },
  wrapUp("automate", "Ready to run your code", "Start with one function. You can try it before you deploy it.", { next: "operate", cta: { label: "Open Functions", section: "functions" } }),

  // ── operate ─────────────────────────────────────────────────────────────────────────────────────────────
  { path: "operate", pic: "logs", needs: "logs", title: "Logs", body: "Every request, and everything your services wrote while they worked. Search it when something goes wrong.", target: "nav-logs", section: "logs", place: "right" },
  { path: "operate", pic: "traffic", needs: "logs", title: "Traffic", body: "The numbers: how many requests, how much data, and where they come from.", target: "nav-traffic", section: "traffic", place: "right" },
  { path: "operate", pic: "usage", cloud: true, title: "Usage and plan", body: "What this project has used, against what its plan allows. Check it before a busy day, not after.", target: "nav-usage", section: "usage", place: "right" },
  { path: "operate", pic: "backups", title: "Backups", body: "Copies of this project's database, kept apart from its server. Back up now before a risky change, and restore when you need to.", own: "On an instance you run yourself, back up the database with pg_dump on its database container and copy the files volume.", target: "nav-backups", section: "backups", place: "right" },
  { path: "operate", pic: "status", title: "Status page", body: "A public page showing how each of your project's services is doing, with 90 days of history. Nothing private is on it.", target: "nav-status", section: "status", place: "right" },
  { path: "operate", pic: "audit", title: "Audit log", body: "Who changed what in this project, and when.", target: "nav-audit", section: "audit", place: "right" },
  wrapUp("operate", "You can run it with confidence", "Look at Logs when something seems off, and take a backup before the next big change.", { cta: { label: "Open Overview", section: "overview" } }),
];

/** What applies to this project: parts it was set up without, and what only Cloud has, are left out. `has` is `{ off: [...], own: bool }`. */
const applies = (item, has) => !(item.needs && has.off?.includes(item.needs)) && !(item.cloud && has.own);
export const pathsFor = (has = {}) => PATHS.filter((item) => applies(item, has));
export const stepsOf = (path, has = {}) => {
  const paths = pathsFor(has).map((item) => item.id);
  return STEPS.filter((step) => step.path === path && applies(step, has)).map((step) => ({
    ...step,
    ...(has.own && step.own && { body: step.own }),
    // a guide that leads to one this project does not have leads to the one after it
    ...(step.next && !paths.includes(step.next) && { next: paths[paths.indexOf(path) + 1] }),
  }));
};
export const pathOf = (id) => PATHS.find((item) => item.id === id);

// ── what the person has seen ─────────────────────────────────────────────────────────────────────────────

const KEY = "pawabase.guide.v2";

/** `{ status: "new" | "running" | "paused" | "skipped" | "done", path, step, done: [path ids] }`. `running` with no `path` is the list of guides. */
export function readTour() {
  try {
    const value = JSON.parse(localStorage.getItem(KEY) || "null");
    if (value && typeof value.step === "number") return { path: null, done: [], ...value };
  } catch {
    /* unreadable: treat as never seen */
  }
  return { status: "new", path: null, step: 0, done: [] };
}

export function writeTour(value) {
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...value, at: Date.now() }));
  } catch {
    /* private mode: the guide then offers itself again on the next page */
  }
}

/** Old chapter names (the terminal's `tour` command and links used them) mapped to the new guides. */
const CHAPTER_PATH = { around: "basics", build: "api", services: "media", automate: "automate", operate: "operate" };

/** Ask the mounted guide to open: the list of guides, or one guide when `path` (or an old `chapter`) is given. */
export function startTour(detail = {}) {
  window.dispatchEvent(new CustomEvent("pawabase:tour", { detail: { ...detail, path: detail.path || CHAPTER_PATH[detail.chapter] || null } }));
}
