import { describe, expect, it } from "vitest";
import { byHour, fileCall, gather, pointsOf, tableCall, tablesOf, toolCall } from "./services";

const row = (name, n, more = {}) => ({ name, n, errors: 0, client_errors: 0, avg_ms: 10, p95_ms: 20, bytes_out: 100, ...more });

describe("a service's routes, in its own words", () => {
  it("reads which table a call was for and what it did", () => {
    expect(tableCall("tablo GET /rest/v1/orders")).toEqual({ table: "orders", action: "list" });
    expect(tableCall("tablo GET /rest/v2/orders/:id")).toEqual({ table: "orders", action: "read" });
    expect(tableCall("tablo POST /rest/v1/orders").action).toBe("create");
    expect(tableCall("tablo PATCH /rest/v1/orders/:id").action).toBe("update");
    expect(tableCall("tablo DELETE /rest/v1/orders/:id").action).toBe("delete");
    for (const other of ["tablo GET (not found)", "tablo POST /rest/v1/manage/resources", "tablo GET /schemas/v1"]) expect(tableCall(other)).toBeNull();
  });

  it("adds a table's calls up, and leaves out what is not a table", () => {
    const rows = [row("tablo GET /rest/v1/orders", 30, { avg_ms: 10 }), row("tablo POST /rest/v1/orders", 10, { avg_ms: 50, errors: 2, p95_ms: 90 }), row("tablo GET /rest/v1/shop/summary", 99)];
    const [orders, ...rest] = tablesOf(rows, new Set(["orders"]));
    expect(rest).toEqual([]);
    expect(orders).toMatchObject({ table: "orders", n: 40, reads: 30, errors: 2, avg: 20, p95: 90, bytes: 200 });
  });

  it("reads which bucket a file call was for", () => {
    expect(fileCall("storage_api PUT /storage/v1/object/photos/:file")).toEqual({ bucket: "photos", action: "upload" });
    expect(fileCall("storage_api GET /storage/v1/object/public/photos/a")).toEqual({ bucket: "photos", action: "download" });
    expect(fileCall("storage_api GET /storage/v1/list/photos")).toEqual({ bucket: "photos", action: "other" });
    expect(fileCall("storage_api GET /storage/v1/manage/buckets")).toBeNull();
  });

  it("gathers routes over time", () => {
    const route = (name, n) => ({ name, n, refused: [0, 0], failed: [0, 1], bytes_in: [0, 0], bytes_out: [1, 1] });
    const groups = gather([route("tablo GET /rest/v1/a", [1, 2]), route("tablo POST /rest/v1/a", [3, 4]), route("tablo GET (not found)", [9, 9])], (name) => tableCall(name)?.table);
    expect(groups).toHaveLength(1);
    expect(groups[0]).toMatchObject({ key: "a", n: [4, 6], failed: [0, 2] });
    expect(pointsOf(["x", "y"], groups)).toEqual([{ t: "x", a: 4 }, { t: "y", a: 6 }]);
  });

  it("names the tools and counts by hour of the day", () => {
    expect(toolCall("control POST /mcp").tool).toBe("MCP server");
    const at = new Date(2026, 0, 5, 9, 30).toISOString(), next = new Date(2026, 0, 6, 9, 0).toISOString();
    expect(byHour([{ t: at, n: 2 }, { t: next, n: 3 }])[9]).toBe(5);
  });
});
