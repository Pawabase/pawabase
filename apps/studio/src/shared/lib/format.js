export function money(amount, currency = "NGN") {
  if (!amount) return "Free";
  return new Intl.NumberFormat("en-NG", { style: "currency", currency, maximumFractionDigits: 0 }).format(amount / 100);
}

export function date(iso) {
  return iso ? new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "—";
}

export function slugify(text) {
  return text.toLowerCase().trim().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40);
}

const VERBS = {
  "project.created": "created project", "project.deleted": "deleted project", "project.paused": "paused project", "project.studio_opened": "opened Studio for", "project.restored": "restored project", "project.resizing": "started changing the compute of", "project.resized": "changed the compute of", "project.resize_failed": "could not change the compute of", "project.moving_to_postgres": "started moving to Postgres", "project.moved_to_postgres": "moved to Postgres", "project.move_failed": "could not move to Postgres", "project.going_back": "started restoring an earlier moment of", "project.went_back": "restored an earlier moment of", "project.going_back_failed": "could not restore an earlier moment of",
  "billing.topped_up": "added money", "billing.settings_changed": "changed the spending limit or top-up", "billing.card_removed": "removed the saved card",
  "billing.addon_on": "switched on the add-on", "billing.addon_off": "switched off the add-on", "billing.state_changed": "billing is now",
  "org.created": "created the organization",
};

/** Targets that are references, not names: not shown after the verb. */
const NO_TARGET = new Set(["billing.topped_up", "billing.settings_changed", "billing.card_removed"]);

export function describe(entry) {
  const verb = VERBS[entry.action] || entry.action;
  const target = NO_TARGET.has(entry.action) ? "" : entry.target || "";
  return { who: entry.actor_email || "Pawabase", text: `${verb} ${target}`.trim() };
}

export const ROLES = ["owner", "admin", "member", "viewer"];
export const isManager = (role) => role === "owner" || role === "admin";
