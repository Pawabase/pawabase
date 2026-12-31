import { expect, test } from "vitest";
import { counted, folded, lines } from "./diff";
import { pageAt } from "./pages";
import { grouped, readLine } from "./words";

test("a diff keeps what stayed and folds what is far from a change", () => {
  const before = Array.from({ length: 20 }, (_, i) => `line ${i}`).join("\n");
  const all = lines(before, before.replace("line 10", "line ten"));
  expect(counted(all)).toEqual({ added: 1, removed: 1 });
  expect(folded(all, 1)).toEqual([["…", 9], [" ", "line 9"], ["-", "line 10"], ["+", "line ten"], [" ", "line 11"], ["…", 8]]);
  expect(folded(lines(before, before))).toEqual([]);
  expect(lines("", "a\n")).toEqual([["+", "a"]]);
  expect(counted(lines("a\nb\nc", "b\nc\nd"))).toEqual({ added: 1, removed: 1 });
});

test("steps after each other are one group", () => {
  const step = (text) => ({ type: "step", text });
  expect(grouped([step("a"), step("b"), { type: "note", text: "x" }, step("c")]).map((e) => e.type)).toEqual(["steps", "note", "steps"]);
});

test("the open table is named from the address", () => {
  const at = pageAt({ section: "tables", title: "Tables", url: "/tables?table=orders&tab=columns" });
  expect(at.label).toBe("the table orders");
  expect(at.page).toEqual({ section: "tables", title: "Tables", path: "/tables", table: { name: "orders", tab: "columns" } });
  expect(pageAt({ section: "logs", title: "Logs", url: "/logs" }).asks.length).toBeGreaterThan(0);
});

test("a described line is sorted into what it is", () => {
  expect(readLine("+ total (number, required)")).toMatchObject({ kind: "column", name: "total", type: "number", extra: "required" });
  expect(readLine("api list: on, owner")).toEqual({ kind: "api", op: "list", who: "owner" });
});
