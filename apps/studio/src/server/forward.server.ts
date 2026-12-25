import { json } from "./http.server";
import type { StudioConfig } from "./config.server";

/** What a browser may say to the services. Everything else stays here: above all ``x-pb-*``, which only the gateway may write. */
const ASKED = ["accept", "apikey", "authorization", "content-type", "content-length", "if-none-match", "if-range", "range"];
const ANSWERED = ["accept-ranges", "cache-control", "content-disposition", "content-range", "content-security-policy", "content-type", "etag", "last-modified", "referrer-policy", "retry-after", "x-content-type-options", "x-request-id"];

/**
 * The service that answers *path*, or null when Studio has no business there. Only Studio's own API and the logs: both check the operator's
 * ten-minute key on every request themselves, so this server adds no trust of its own.
 */
export function serviceFor(c: Pick<StudioConfig, "controlUrl" | "logsUrl">, path: string): string | null {
  if (/%2e|%2f|%5c|\\/i.test(path.split("/").slice(0, 4).join("/"))) return null;
  if (path === "/studio/session" || path === "/studio/status" || path === "/studio/realtime/ticket" || path.startsWith("/studio/api/")) return c.controlUrl + path;
  if (path.startsWith("/logs/v1/")) return c.logsUrl + path.slice("/logs".length);
  return null;
}

/** Hand one of Studio's calls to the service that answers it, straight over the instance's private network: not through the project's gateway. */
export async function forward(c: StudioConfig, request: Request, ip?: string): Promise<Response> {
  const url = new URL(request.url);
  const target = serviceFor(c, url.pathname);
  if (!target) return json({ error: "not_found", message: "There is nothing at this address." }, 404);
  const headers = new Headers();
  for (const name of ASKED) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  if (ip) headers.set("x-forwarded-for", ip);
  const body = request.method === "GET" || request.method === "HEAD" ? undefined : request.body;
  let answer: Response;
  try {
    answer = await fetch(target + url.search, { method: request.method, headers, body, signal: request.signal, redirect: "manual", duplex: "half" } as RequestInit);
  } catch {
    return json({ error: "unreachable", message: "The project's services did not answer. Try again in a moment." }, 502);
  }
  const kept = new Headers();
  for (const name of ANSWERED) {
    const value = answer.headers.get(name);
    if (value !== null) kept.set(name, value);
  }
  return new Response(answer.body, { status: answer.status, headers: kept });
}
