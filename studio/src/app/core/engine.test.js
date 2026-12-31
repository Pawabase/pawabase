import { describe, expect, it } from "vitest";
import { EVERYTHING, pageGap } from "./engine";

const without = (...off) => ({ ...EVERYTHING, off });

describe("what a project leaves out", () => {
  it("shows every page when nothing is left out, and before that is known", () => {
    for (const page of ["logs", "analytics", "functions", "realtime", "tables"]) {
      expect(pageGap(page, EVERYTHING)).toBeNull();
      expect(pageGap(page, undefined)).toBeNull();
    }
  });
  it("says when a part was left out", () => {
    expect(pageGap("logs", without("logs")).title).toMatch(/turned off$/);
    expect(pageGap("webhooks", without("functions")).title).toMatch(/turned off$/);
    expect(pageGap("realtime", without("realtime"))).toEqual({ title: "Realtime is turned off", why: "This project was set up without it, to keep it small." });
  });
  it("leaves the pages that work alone", () => {
    for (const page of ["tables", "users", "storage", "database", "policies", "realtime"]) expect(pageGap(page, without("functions"))).toBeNull();
  });
});
