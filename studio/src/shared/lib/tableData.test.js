import { describe, expect, it } from "vitest";
import { countOf, filterOptions, filterRows } from "@/shared/lib/tableData";

const rows = [
  { name: "welcome", tags: ["mail", "users"], enabled: true, definition: { nodes: [{ block: "trigger.http" }] } },
  { name: "digest", tags: ["mail"], enabled: false },
];
const names = (found) => found.map((r) => r.name);

describe("filterRows", () => {
  it("needs every word, wherever it is in the row", () => {
    expect(names(filterRows(rows, { query: "MAIL welc" }))).toEqual(["welcome"]);
    expect(names(filterRows(rows, { query: "trigger" }))).toEqual(["welcome"]);
  });
  it("does not match field names", () => expect(filterRows(rows, { query: "enabled" })).toEqual([]));
  it("looks only where text(row) says", () => expect(filterRows(rows, { query: "mail", text: (r) => r.name })).toEqual([]));
  it("applies picked filters together, over one value or many", () => {
    const filters = [{ of: (r) => r.tags }, { of: (r) => (r.enabled ? "on" : "off") }];
    expect(names(filterRows(rows, { filters, picked: { 0: "mail" } }))).toEqual(["welcome", "digest"]);
    expect(names(filterRows(rows, { filters, picked: { 0: "mail", 1: "off" } }))).toEqual(["digest"]);
  });
});

it("lists a filter's choices from the rows", () => {
  expect(filterOptions({ of: (r) => r.tags }, rows)).toEqual([["mail", "Mail"], ["users", "Users"]]);
});

it("counts in words", () => {
  expect([countOf(1, "policies"), countOf(1, "flows"), countOf(1, "searches"), countOf(2, "keys"), countOf(1, "deliveries"), countOf(1, "schedules"), countOf(1, "addresses")]).toEqual(["1 policy", "1 flow", "1 search", "2 keys", "1 delivery", "1 schedule", "1 address"]);
});
