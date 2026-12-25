import { generateKeyPairSync, verify } from "node:crypto";
import { describe, expect, it } from "vitest";
import { Failures, SESSION_SECONDS, samePassword, signSession } from "./session.server";
import type { StudioConfig } from "./config.server";

describe("signSession", () => {
  const { privateKey, publicKey } = generateKeyPairSync("ed25519");
  const config: StudioConfig = { project: "p", apiUrl: "", controlUrl: "http://control", logsUrl: "http://logs", password: "x", kid: "k1", key: privateKey };

  it("signs a short-lived service-role key that verifies with the public key", () => {
    const token = signSession(config, 1_000_000_000);
    const [head, body, sig] = token.split(".");
    expect(JSON.parse(Buffer.from(head, "base64url").toString())).toEqual({ alg: "EdDSA", typ: "JWT", kid: "k1" });
    const claims = JSON.parse(Buffer.from(body, "base64url").toString());
    expect(claims).toMatchObject({ sub: "operator@self-hosted", role: "service_role", exp: 1_000_000 + SESSION_SECONDS, nbf: 1_000_000 - 5 });
    expect(verify(null, Buffer.from(`${head}.${body}`), publicKey, Buffer.from(sig, "base64url"))).toBe(true);
  });
});

describe("samePassword", () => {
  it("accepts only the exact password", () => {
    expect(samePassword("secret", "secret")).toBe(true);
    expect(samePassword("secre", "secret")).toBe(false);
    expect(samePassword("", "secret")).toBe(false);
  });
});

describe("Failures", () => {
  it("blocks an address after five misses and forgets them after a minute", () => {
    const f = new Failures();
    for (let i = 0; i < 5; i++) f.add("1.1.1.1", 0);
    expect(f.blocked("1.1.1.1", 1_000)).toBe(true);
    expect(f.blocked("2.2.2.2", 1_000)).toBe(false);
    expect(f.blocked("1.1.1.1", 61_000)).toBe(false);
  });
});
