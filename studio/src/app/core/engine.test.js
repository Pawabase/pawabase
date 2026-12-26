import { describe, expect, it } from "vitest";
import { EVERYTHING, needsPostgres, pageGap, sectionGap } from "./engine";

const sqlite = { engine: "sqlite", needs_postgres: ["vector", "capture", "engine_metrics"], off: ["functions"] };

describe("what a project's database leaves out", () => {
  it("shows every page on Postgres, and before the engine is known", () => {
    for (const page of ["logs", "analytics", "functions", "realtime", "tables"]) {
      expect(pageGap(page, EVERYTHING)).toBeNull();
      expect(pageGap(page, undefined)).toBeNull();
    }
  });
  it("shows logs, traffic and analytics on SQLite, except the figures of the Postgres server", () => {
    for (const page of ["logs", "traffic", "analytics", "observability"]) expect(pageGap(page, sqlite)).toBeNull();
    expect(sectionGap("engine_metrics", "PgBouncer needs Postgres", sqlite).title).toBe("PgBouncer needs Postgres");
    expect(sectionGap("engine_metrics", "PgBouncer needs Postgres", EVERYTHING)).toBeNull();
    expect(pageGap("logs", { ...sqlite, off: ["logs"] }).title).toMatch(/turned off$/);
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
