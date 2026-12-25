import { describe, expect, it } from "vitest";
import { pageGap } from "./parts";

describe("the parts a project leaves out", () => {
  it("shows every page when nothing is left out, or the server does not say", () => {
    for (const page of ["logs", "analytics", "flows", "realtime", "tables"]) {
      expect(pageGap(page, [])).toBeNull();
      expect(pageGap(page, undefined)).toBeNull();
    }
  });
  it("says when a part was left out, and leaves the other pages alone", () => {
    expect(pageGap("webhooks", ["flowrun"]).title).toMatch(/turned off$/);
    expect(pageGap("realtime", ["realtime"])).toEqual({ title: "Realtime is turned off", why: "This project was set up without it, to keep it small." });
    for (const page of ["tables", "users", "storage", "logs"]) expect(pageGap(page, ["flowrun"])).toBeNull();
  });
});
