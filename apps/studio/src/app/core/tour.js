// The Studio guide: a short list of goals, and for each one a few steps that point at the real parts of Studio.
//
// The first time someone opens Studio they pick what they want to do (build an API, add sign-in, ...) and follow only that guide; the others stay
// one click away and show a tick once finished. A step highlights the element marked `data-tour="<target>"` (sidebar items, the top bar, the
// terminal button) and, when it names a `section`, opens that page first so there is something real behind the spotlight.
//
//   advance  makes a step interactive: the person does the thing and the guide moves on ({ on: "click" } or { on: "key", key: "k" })
//   try      a command to copy and run in the terminal ({ label, command })
//   cta      the last step of a guide can offer one real action ({ label, section })

export const PATHS = [
  { id: "basics", icon: "overview", title: "Find your way around", blurb: "The menu, search and terminal. Two minutes.", start: true },
  { id: "api", icon: "database", title: "Build an API", blurb: "Tables, who may use them, and your first request." },
  { id: "auth", icon: "users", title: "Add sign-in", blurb: "Accounts, sign-in methods and who can reach what." },
  { id: "automate", icon: "flows", title: "Automate work", blurb: "Flows, events, schedules and webhooks." },
  { id: "operate", icon: "activity", title: "Run it well", blurb: "Watch it, set limits, back it up and publish its status." },
];

const wrapUp = (path, title, body, extra = {}) => ({ path, icon: "check", title, body, place: "center", last: true, ...extra });

export const STEPS = [
  // ── basics ──────────────────────────────────────────────────────────────────────────────────────────────
  { path: "basics", icon: "org", title: "Project and environment", body: "Everything here belongs to the project and environment named in this menu. Each environment (development, staging, production) has its own data, keys and settings.", target: "env-menu", place: "bottom", advance: { on: "click" }, hint: "Click it to look" },
  { path: "basics", icon: "overview", title: "The sidebar", body: "Pages are grouped by what they are about: Build, Connect, Monitor and Project. Click a group's name to fold it away, and press ⌘K to find any page or section by name. Overview, here, shows traffic, errors and jobs at a glance. Start there when something feels off.", target: "nav-overview", section: "overview", place: "right" },
  { path: "basics", icon: "search", title: "Jump to anything", body: "Search finds any page or resource. Once you know what you want, it is the fastest way there.", target: "search", place: "bottom", advance: { on: "key", key: "k" }, hint: "Press ⌘K (or Ctrl K)" },
  { path: "basics", icon: "terminal", title: "The terminal", body: "A terminal for your backend: list data, run a flow, emit an event or call your API. Type help to see every command.", target: "terminal", place: "top", advance: { on: "key", key: "j" }, hint: "Press ⌘J (or Ctrl J)", try: { label: "Then try", command: "http get /health" } },
  wrapUp("basics", "You know where things are", "Pick another guide whenever you like. A good next one is Build an API.", { next: "api" }),

  // ── api ─────────────────────────────────────────────────────────────────────────────────────────────────
  { path: "api", icon: "table", title: "Data", body: "Your data model. Describe a table once and Pawabase builds its REST API, validation and documentation. Everything about data lives under this section.", target: "nav-data", section: "tables", place: "right" },
  { path: "api", icon: "resources", title: "Define, then apply", body: "A table's columns and access rules are saved to its definition first. Applying them builds or changes the real table, and History lets you roll a change back. Review what a change will do before you apply it.", target: "page-actions", section: "tables", place: "left" },
  { path: "api", icon: "policies", title: "Policies", body: "Named rules for who can do what: anyone, signed-in people, the owner of a record, a role. Tables and routes point at them, so access is written in one readable place.", target: "nav-policies", section: "policies", place: "right" },
  { path: "api", icon: "explorer", title: "API reference", body: "Every endpoint of your API with its parameters, an example answer and code for your SDKs, and Try it to call it as anyone or as a signed-in user. Publish the same page to share it with the people building on your API.", target: "nav-explorer", section: "explorer", place: "right", try: { label: "In the terminal", command: "http get /your_table" } },
  { path: "api", icon: "keys", title: "API keys", body: "A publishable key for apps that run in a browser and a secret key for your servers, per environment. Restrict, rotate or revoke them under Settings, then API keys.", target: "nav-settings", section: "settings", place: "right" },
  wrapUp("api", "You have an API", "Create a table, apply it, and call it from the terminal or the API reference.", { next: "auth", cta: { label: "Create a table", section: "tables" } }),

  // ── auth ────────────────────────────────────────────────────────────────────────────────────────────────
  { path: "auth", icon: "users", title: "Users and auth", body: "The people who sign in to your app: accounts, roles, organizations and invitations, plus how sign-in works (email and password, links, social providers, two-step verification).", target: "nav-users", section: "users", place: "right" },
  { path: "auth", icon: "policies", title: "Rules use the signed-in person", body: "Policies read who is calling. \"Only the owner\" or \"admins only\" are one line there, and every table or route that uses the policy follows it.", target: "nav-policies", section: "policies", place: "right" },
  { path: "auth", icon: "keys", title: "Who can reach your API", body: "Under Settings, choose which websites may call it from a browser, limit secret keys to your servers' addresses, or switch on maintenance mode.", target: "nav-settings", section: "settings", place: "right" },
  { path: "auth", icon: "mail", title: "Sign-in emails", body: "Confirmation and password-reset emails are sent from your mail templates. Set up a delivery provider first, then check the wording of each template.", target: "nav-mail", section: "mail", place: "right" },
  wrapUp("auth", "Sign-in is ready to configure", "Open Users and auth to choose how people sign in, then try it from your app.", { next: "automate", cta: { label: "Open Users and auth", section: "users" } }),

  // ── automate ────────────────────────────────────────────────────────────────────────────────────────────
  { path: "automate", icon: "flows", title: "Flows", body: "Flows, schedules, events and webhooks are all under Flowrun. Build logic from blocks: query data, branch, send mail, call another service. A flow runs from an event, a schedule or an API call.", target: "nav-flows", section: "flows", place: "right" },
  { path: "automate", icon: "subscriptions", title: "Events", body: "React to things that happen, such as a record being created. Connect an event to a flow and it runs on its own.", target: "nav-subscriptions", section: "subscriptions", place: "right" },
  { path: "automate", icon: "schedules", title: "Schedules", body: "Run something every night, every five minutes or on a cron expression. Schedules keep running whether or not anyone has Studio open.", target: "nav-schedules", section: "schedules", place: "right" },
  { path: "automate", icon: "webhooks", title: "Webhooks", body: "Tell other systems when something happens, or let them tell you with a signed inbound hook. Failed deliveries are retried.", target: "nav-webhooks", section: "webhooks", place: "right" },
  { path: "automate", icon: "secrets", title: "Secrets", body: "Values your flows need, such as a payment provider key. They are stored encrypted and are never shown again.", target: "nav-secrets", section: "secrets", place: "right" },
  wrapUp("automate", "Ready to automate", "Start with one flow and a trigger. You can run a flow by hand while you build it.", { next: "operate", cta: { label: "Open Flows", section: "flows" } }),

  // ── operate ─────────────────────────────────────────────────────────────────────────────────────────────
  { path: "operate", icon: "activity", title: "Traffic and Logs", body: "Traffic is the numbers: how many requests, how fast, how much data and from where. Logs is everything that happened, one line at a time: each request and what your services wrote. Filter it to errors to see only what went wrong.", target: "nav-logs", section: "logs", place: "right" },
  { path: "operate", icon: "usage", title: "Usage and plan", body: "How much of each limit in your plan you are using: requests, connections, storage. Check it before a busy day, not after.", target: "nav-usage", section: "usage", place: "right" },
  { path: "operate", icon: "backups", title: "Backups", body: "Snapshots of this environment, on a schedule or on demand, and a way to restore one. Take one before a risky change.", target: "nav-backups", section: "backups", place: "right" },
  { path: "operate", icon: "layers", title: "API versions", body: "Run a new version of your API next to the current one and move people across when it is ready, instead of changing the live one in place. The API reference switches between them; Versions beside it releases one.", target: "nav-explorer", section: "explorer", place: "right" },
  { path: "operate", icon: "overview", title: "Status page", body: "A public page showing how each of your project's services is doing, with 90 days of history. Nothing private is on it.", target: "nav-status", section: "status", place: "right" },
  wrapUp("operate", "You can run it with confidence", "Look at Logs when something seems off, and take a backup before the next big change.", { cta: { label: "Open Logs", section: "logs" } }),
];

export const stepsOf = (path) => STEPS.filter((step) => step.path === path);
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
const CHAPTER_PATH = { around: "basics", build: "api", services: "auth", automate: "automate", operate: "operate" };

/** Ask the mounted guide to open: the list of guides, or one guide when `path` (or an old `chapter`) is given. */
export function startTour(detail = {}) {
  window.dispatchEvent(new CustomEvent("pawabase:tour", { detail: { ...detail, path: detail.path || CHAPTER_PATH[detail.chapter] || null } }));
}
