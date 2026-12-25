import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { forward, serviceFor } from "./forward.server";
import type { StudioConfig } from "./config.server";

const at = { controlUrl: "http://control", logsUrl: "http://logs" };

describe("serviceFor", () => {
  it("knows Studio's own API and the logs, and nothing else", () => {
    expect(serviceFor(at, "/studio/api/platform/overview")).toBe("http://control/studio/api/platform/overview");
    expect(serviceFor(at, "/logs/v1/overview")).toBe("http://logs/v1/overview");
    for (const path of ["/internal/v1/x", "/ops/v1/manage/x", "/studio/v1/manage/x", "/logs/internal", "/rest/v1/orders", "/studio/%2e%2e/internal", "/studio/api%2f..%2f", "/healthz"])
      expect(serviceFor(at, path), path).toBeNull();
  });
});

describe("forward", () => {
  let got: { url?: string; headers: Record<string, unknown>; body: string };
  const server = createServer((request, response) => {
    let body = "";
    request.on("data", (part) => { body += part; });
    request.on("end", () => {
      got = { url: request.url, headers: request.headers, body };
      response.writeHead(201, { "Content-Type": "application/json", "X-Internal": "no", "X-Request-Id": "r1" }).end("{}");
    });
  });
  beforeAll(() => new Promise<void>((done) => { server.listen(0, "127.0.0.1", done); }));
  afterAll(() => { server.close(); });

  it("passes the key and the body on, and none of the headers only the gateway may write", async () => {
    const url = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
    const request = new Request("http://studio/studio/api/platform/x?a=1", { method: "POST", headers: { apikey: "k", "content-type": "application/json", "x-pb-role": "service_role", "x-pawabase-actor": "me", cookie: "c" }, body: '{"a":1}' });
    const answer = await forward({ controlUrl: url, logsUrl: url } as StudioConfig, request);
    expect([answer.status, answer.headers.get("x-request-id"), answer.headers.get("x-internal")]).toEqual([201, "r1", null]);
    expect([got.url, got.body, got.headers.apikey]).toEqual(["/studio/api/platform/x?a=1", '{"a":1}', "k"]);
    for (const name of ["x-pb-role", "x-pawabase-actor", "cookie"]) expect(got.headers[name]).toBeUndefined();
  });
});
