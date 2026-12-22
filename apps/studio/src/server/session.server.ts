import { randomBytes, sign, timingSafeEqual } from "node:crypto";
import { type StudioConfig } from "./config.server";

/** How long an operator's key lives. The app asks for a new one before it runs out. */
export const SESSION_SECONDS = 600;

const b64 = (value: string | Buffer): string => Buffer.from(value).toString("base64url");

/** A service-role key for the operator, signed with the instance's own key (EdDSA). The project's server accepts it for fifteen minutes at most. */
export function signSession(c: StudioConfig, now = Date.now()): string {
  const seconds = Math.floor(now / 1000);
  const head = b64(JSON.stringify({ alg: "EdDSA", typ: "JWT", kid: c.kid }));
  const body = b64(JSON.stringify({ sub: "operator@self-hosted", jti: randomBytes(8).toString("hex"), role: "service_role", exp: seconds + SESSION_SECONDS, nbf: seconds - 5 }));
  const signing = `${head}.${body}`;
  return `${signing}.${b64(sign(null, Buffer.from(signing), c.key!))}`;
}

/** Compares in constant time, so the time taken says nothing about how much of a guess was right. */
export function samePassword(given: string, wanted: string): boolean {
  const a = Buffer.from(given);
  const b = Buffer.from(wanted);
  return a.length === b.length && timingSafeEqual(a, b);
}

const WINDOW_MS = 60_000;
const LIMIT = 5;

/** Slows guessing down: five wrong passwords from one address and it waits a minute. */
export class Failures {
  private seen = new Map<string, number[]>();

  blocked(ip: string, now = Date.now()): boolean {
    const recent = (this.seen.get(ip) ?? []).filter((t) => now - t < WINDOW_MS);
    if (recent.length) this.seen.set(ip, recent);
    else this.seen.delete(ip);
    return recent.length >= LIMIT;
  }

  add(ip: string, now = Date.now()): void {
    this.seen.set(ip, [...(this.seen.get(ip) ?? []), now]);
  }
}
