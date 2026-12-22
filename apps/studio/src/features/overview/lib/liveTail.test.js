import { describe, expect, it } from "vitest";
import { freshKeys, rowKey } from "@/features/overview/lib/liveTail";

const row = (id, extra = {}) => ({ request_id: id, method: "GET", path: "/rest/v1/orders", started_at: "2026-11-15T10:00:00Z", ...extra });

describe("a live tail of requests", () => {
  it("flashes nothing on the first load", () => {
    expect(freshKeys(null, [row("a"), row("b")]).size).toBe(0);
  });

  it("flashes only the rows that were not there before", () => {
    const seen = new Set(["a", "b"]);
    const fresh = freshKeys(seen, [row("c"), row("b"), row("a")]);
    expect([...fresh]).toEqual(["c"]);
  });

  it("flashes nothing when the list is unchanged", () => {
    expect(freshKeys(new Set(["a"]), [row("a")]).size).toBe(0);
  });

  it("names a row without a request id by when and what it was", () => {
    expect(rowKey(row(undefined, { started_at: "t1", method: "POST", path: "/x" }))).toBe("t1POST/x");
    expect(rowKey(row("abc"))).toBe("abc");
  });
});
