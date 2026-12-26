import { describe, expect, it } from "vitest";
import { AGENTS, agentOf, onlyHere, setupPrompt } from "@/features/agents/clients";

const url = "https://api.acme.test/mcp/v1/shop";

describe("connecting an agent", () => {
  it("gives every agent the project's address and never a key", () => {
    for (const agent of AGENTS) {
      const all = [agent.code(url), ...(agent.more?.(url) || []).map((m) => m.code)];
      for (const code of all) {
        expect(code, agent.id).toContain(url);
        expect(code, agent.id).not.toMatch(/pbp_|Bearer|Authorization|undefined/);
      }
      expect(agent.where && agent.then, agent.id).toBeTruthy();
      if (agent.language === "json") expect(() => JSON.parse(agent.code(url)), agent.id).not.toThrow();
    }
    expect(new Set(AGENTS.map((a) => a.id)).size).toBe(AGENTS.length);
    expect(setupPrompt(url, "Shop")).toContain(url);
  });
  it("falls back to the first agent for one it doesn't know", () => {
    expect(agentOf("gone").id).toBe(AGENTS[0].id);
  });
  it("knows an address only this computer can open", () => {
    expect(onlyHere("http://localhost:8088/mcp/v1/x")).toBe(true);
    expect(onlyHere("http://127.0.0.1:8088/mcp/v1/x")).toBe(true);
    expect(onlyHere(url.replace("acme.test", "acme.com"))).toBe(false);
  });
});
