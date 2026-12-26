import { describe, expect, it } from "vitest";
import { reported, sourceName, verdict } from "./words";

const totals = (more) => ({ out: 0, failed: 0, bounced: 0, complained: 0, ...more });
const on = { configured: true };

describe("mail in words", () => {
  it("says first when nothing can be sent", () => {
    expect(verdict(totals({ out: 5 }), { configured: false }).tone).toBe("warn");
    expect(verdict(totals(), { configured: true, suppressed: true }).words).toMatch(/paused/);
  });
  it("counts what bounced as not arrived", () => {
    expect(verdict(totals(), on).words).toBe("No mail in this period");
    expect(verdict(totals({ out: 10 }), on)).toEqual({ tone: "ok", words: "All mail is going out" });
    expect(verdict(totals({ out: 9, bounced: 1, failed: 1 }), on)).toEqual({ tone: "bad", words: "20% of mail did not arrive" });
    expect(verdict(totals({ out: 1000, bounced: 1 }), on).words).toBe("Mail is going out. Less than 1% of mail did not arrive");
  });
  it("names what sent a message", () => {
    expect(sourceName("idhub")).toBe("Sign-in");
    expect(sourceName("my_app")).toBe("My app");
  });
  it("reads the provider's reports, naming the person when there are several", () => {
    const events = [{ type: "message.sent" }, { type: "message.bounced", recipient: "a@x.com", detail: "full", at: "now" }];
    expect(reported({ to: ["a@x.com"], provider_response: { events } })).toEqual([{ at: "now", label: "Bounced", tone: "bad", detail: "full" }]);
    expect(reported({ to: ["a@x.com", "b@x.com"], provider_response: { events } })[0].detail).toBe("a@x.com: full");
    expect(reported({ to: [] })).toEqual([]);
  });
});
