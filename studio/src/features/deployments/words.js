// What a deployment is called, and what someone can do about it.

export const STATES = {
  queued: ["Waiting its turn", "info"], running: ["Deploying", "info"], waiting: ["Needs approval", "warn"], done: ["Deployed", "green"],
  failed: ["Failed", "red"], skipped: ["Nothing to deploy", "neutral"], replaced: ["Replaced by a newer one", "neutral"], cancelled: ["Cancelled", "neutral"],
};
const KINDS = { first: "First deployment", push: "Push", manual: "By hand", rollback: "Went back" };

export const kindText = (d) => (d.kind === "pull" ? `Pull request #${d.pull}` : KINDS[d.kind] || d.kind);
export const stateOf = (d) => (d.kind === "pull" && d.state === "done" ? ["Checked", "green"] : d.kind === "pull" && d.state === "running" ? ["Checking", "info"] : STATES[d.state] || [d.state, "neutral"]);
export const isOpen = (d) => d.state === "queued" || d.state === "running";

/** How long it took: "8 s", "2 min 5 s". */
export function took(d) {
  if (!d.started_at || !d.finished_at) return "";
  const s = Math.max(1, Math.round((new Date(d.finished_at) - new Date(d.started_at)) / 1000));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min${s % 60 ? ` ${s % 60} s` : ""}`;
}

/** What it changed, or would: `[["Runs migrations", ["001_posts"]], …]`, only what is there. */
export function changes(d) {
  const s = d.summary || {};
  const before = d.kind === "pull" || d.state === "waiting" || d.state === "failed";
  const say = (would, did) => (before ? would : did);
  return [
    [before && !s.undone ? "Migrations to run" : "Migrations that ran", s.migrations], [say("Functions to add", "Functions added"), s.create],
    [say("Functions to update", "Functions updated"), s.update], [say("Functions to delete", "Functions deleted"), s.remove],
  ].filter(([, names]) => names?.length);
}

/** What can be done with one. `live` is the id of the one the project runs now, and `newest` the last that was not a pull request. */
export function actionsOf(d, { live, newest, manager }) {
  if (!manager) return [];
  if (d.state === "waiting") return ["approve", "cancel"];
  if (d.state === "queued") return ["cancel"];
  if (d.kind === "pull") return [];
  if (d.state === "done" && d.id !== live) return ["back"];
  if (d.state === "failed" && d.id === newest) return d.summary?.drift?.length ? ["replace"] : ["again"];
  return [];
}
