import type { StudioConfig } from "./config.server";

/** A JSON answer that browsers and proxies never keep. */
export function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", "Cache-Control": "no-store", ...headers } });
}

/** Where the project's API is: what the instance says, else the address this request came in on. */
export function apiUrlFor(c: StudioConfig, request: Request): string {
  if (c.apiUrl) return c.apiUrl;
  const url = new URL(request.url);
  const proto = request.headers.get("x-forwarded-proto") === "https" ? "https" : url.protocol.replace(":", "");
  return `${proto}://${request.headers.get("host") ?? url.host}`;
}
