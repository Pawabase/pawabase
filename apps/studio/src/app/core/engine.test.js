import { describe, expect, it } from "vitest";
import { EVERYTHING, needsPostgres, pageGap } from "./engine";

const sqlite = { engine: "sqlite", needs_postgres: ["vector", "capture", "logs"], off: ["flowrun", "logs"] };

describe("what a project's database leaves out", () => {
  it("shows every page on Postgres, and before the engine is known", () => {
    for (const page of ["logs", "analytics", "flows", "realtime", "tables"]) {
      expect(pageGap(page, EVERYTHING)).toBeNull();
      expect(pageGap(page, undefined)).toBeNull();
    }
  });
  it("says a page needs Postgres rather than that it is off, when both are true", () => {
    expect(pageGap("logs", sqlite).title).toMatch(/need Postgres$/);
    expect(pageGap("traffic", sqlite).title).toMatch(/need Postgres$/);
  });
  it("says when a part was left out", () => {
    expect(pageGap("webhooks", sqlite).title).toMatch(/turned off$/);
    expect(pageGap("realtime", { ...sqlite, off: ["realtime"] })).toEqual({ title: "Realtime is turned off", why: "This project was set up without it, to keep it small." });
  });
  it("leaves the pages that work alone", () => {
    for (const page of ["tables", "users", "storage", "database", "policies", "realtime"]) expect(pageGap(page, sqlite)).toBeNull();
  });
  it("knows single features", () => {
    expect(needsPostgres("vector", sqlite)).toBe(true);
    expect(needsPostgres("vector", EVERYTHING)).toBe(false);
  });
});
