import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/app/core/api", () => ({ get: vi.fn() }));

import { get } from "@/app/core/api";
import { forgetWorkspaces, hasEdits, keepWorkspace, pullCode, workspaceOf } from "@/features/code/lib/pwaWorkspace";

describe("code workspace", () => {
  beforeEach(() => {
    forgetWorkspaces();
    get.mockReset();
    get.mockImplementation(async (path) => (path.endsWith("/code") ? { files: { "a.pwa": "x" }, revision: "r1" } : { version: 7 }));
  });

  it("reads once however many ask at the same moment", async () => {
    const [one, two] = await Promise.all([pullCode("/e/dev"), pullCode("/e/dev")]);
    expect(one).toBe(two);
    expect(one).toMatchObject({ revision: "r1", version: "r1" });
    expect(get.mock.calls.filter(([path]) => path.endsWith("/code"))).toHaveLength(1);
  });

  it("reads again after the earlier read finished", async () => {
    await pullCode("/e/dev");
    await pullCode("/e/dev");
    expect(get.mock.calls.filter(([path]) => path.endsWith("/code"))).toHaveLength(2);
  });

  it("keeps each environment apart", () => {
    keepWorkspace("/e/dev", { saved: { a: "1" }, buffers: { a: "2" } });
    expect(workspaceOf("/e/dev").buffers.a).toBe("2");
    expect(workspaceOf("/e/prod")).toBeNull();
  });

  it("knows an edit, a new file and a removed one", () => {
    expect(hasEdits({ saved: { a: "1" }, buffers: { a: "1" } })).toBe(false);
    expect(hasEdits({ saved: { a: "1" }, buffers: { a: "2" } })).toBe(true);
    expect(hasEdits({ saved: { a: "1" }, buffers: { a: "1", b: "" } })).toBe(true);
    expect(hasEdits({ saved: { a: "1" }, buffers: {} })).toBe(true);
  });
});
