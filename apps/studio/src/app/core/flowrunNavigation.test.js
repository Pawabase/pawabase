import { describe, expect, it } from "vitest";
import { FLOWRUN_GROUPS, FLOWRUN_PAGES, FLOWRUN_SECTIONS, flowrunItemOpen } from "./flowrunNavigation";
import { EVERYTHING, hasFlowrun, hasMail, hasPage, pageGap } from "./engine";

const items = FLOWRUN_GROUPS.flatMap((group) => group.items);
const open = (section, search) => items.filter((item) => flowrunItemOpen(item, section, search)).map(([, name]) => name);

describe("Flowrun's second sidebar", () => {
  it("marks exactly one entry for each of its pages", () => {
    for (const section of FLOWRUN_SECTIONS) expect(open(section)).toHaveLength(1);
    expect(open("events")).toEqual(["Events"]);
    expect(open("webhook-deliveries")).toEqual(["Deliveries"]);
    expect(open("webhook-deliveries", "?section=insights")).toEqual(["Insights"]);
    expect(open("flows", "?section=runs")).toEqual(["Flows"]);
    expect(open("tables")).toEqual([]);
  });
  it("names every page, and holds only pages that need Flowrun", () => {
    expect(new Set(FLOWRUN_PAGES.map(([page]) => page))).toEqual(new Set(items.map(([page]) => page)));
    for (const section of FLOWRUN_SECTIONS) expect(pageGap(section, { ...EVERYTHING, off: ["flowrun"] })).not.toBeNull();
  });
  it("is there unless the project was set up without it", () => {
    expect(hasFlowrun(EVERYTHING)).toBe(true);
    expect(hasFlowrun(undefined)).toBe(true);
    expect(hasFlowrun({ ...EVERYTHING, off: ["logs"] })).toBe(true);
    expect(hasFlowrun({ ...EVERYTHING, off: ["flowrun"] })).toBe(false);
  });
});

describe("a project without Mail", () => {
  const without = { ...EVERYTHING, off: ["mail"] };
  it("does not show it, and keeps everything else", () => {
    expect(hasMail(EVERYTHING) && hasMail(undefined)).toBe(true);
    expect(hasMail(without)).toBe(false);
    expect(hasPage("mail", without)).toBe(false);
    for (const page of ["data", "users", "flowrun", "flows", "integrations", "secrets"]) expect(hasPage(page, without)).toBe(true);
    expect(hasPage("functions", { ...EVERYTHING, off: ["functions"] })).toBe(false);
    expect(pageGap("mail", without).title).toBe("Mail is turned off");
  });
  it("still opens pages of parts that are off for another reason", () => {
    expect(hasPage("logs", { ...EVERYTHING, off: ["logs"] })).toBe(true);
    expect(hasPage("flows", { ...EVERYTHING, off: ["flowrun"] })).toBe(false);
  });
});
