import { describe, expect, it } from "vitest";
import { actionsOf, changes, stateOf, took } from "./words";

const about = { live: "b", newest: "d", manager: true };

describe("deployments", () => {
  it("offers only what can be done", () => {
    expect(actionsOf({ id: "a", state: "done", kind: "push" }, about)).toEqual(["back"]);
    expect(actionsOf({ id: "b", state: "done", kind: "push" }, about)).toEqual([]);
    expect(actionsOf({ id: "d", state: "failed", kind: "push" }, about)).toEqual(["again"]);
    expect(actionsOf({ id: "d", state: "failed", kind: "push", summary: { drift: ["hello"] } }, about)).toEqual(["replace"]);
    expect(actionsOf({ id: "c", state: "failed", kind: "push" }, about)).toEqual([]);
    expect(actionsOf({ id: "w", state: "waiting", kind: "push" }, about)).toEqual(["approve", "cancel"]);
    expect(actionsOf({ id: "p", state: "done", kind: "pull" }, about)).toEqual([]);
    expect(actionsOf({ id: "w", state: "waiting", kind: "push" }, { ...about, manager: false })).toEqual([]);
  });
  it("says what would change before it did, and what changed after", () => {
    const summary = { migrations: ["001"], create: [], update: ["hello"] };
    expect(changes({ kind: "pull", state: "done", summary })).toEqual([["Migrations to run", ["001"]], ["Functions to update", ["hello"]]]);
    expect(changes({ kind: "push", state: "done", summary })[0][0]).toBe("Migrations that ran");
    expect(stateOf({ kind: "pull", state: "done" })[0]).toBe("Checked");
  });
  it("says how long it took", () => {
    expect(took({ started_at: "2027-01-01T00:00:00Z", finished_at: "2027-01-01T00:02:05Z" })).toBe("2 min 5 s");
    expect(took({ started_at: null })).toBe("");
  });
});
