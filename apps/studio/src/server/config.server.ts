import { createPrivateKey, type KeyObject } from "node:crypto";

/** What this service is told by the instance's compose file. Read once, when the server starts. */
export interface StudioConfig {
  project: string;
  apiUrl: string;
  /** The services behind Studio's own calls, on the instance's private network. */
  controlUrl: string;
  logsUrl: string;
  password: string;
  kid: string;
  key: KeyObject | null;
}

const env = (name: string, fallback = ""): string => (process.env[name] ?? "").trim() || fallback;

/** PKCS#8 prefix of an Ed25519 private key: the 32-byte seed follows it, which is how Node accepts a bare seed. */
const ED25519_PKCS8 = Buffer.from("302e020100300506032b657004220420", "hex");

function load(): StudioConfig {
  // STUDIO_EDGE_PUBLIC_KEYS is "kid:key,kid:key": the first kid is the one that signs.
  const first = env("STUDIO_EDGE_PUBLIC_KEYS").split(",")[0] ?? "";
  const cut = first.lastIndexOf(":");
  const kid = env("STUDIO_EDGE_KID") || (cut > 0 ? first.slice(0, cut) : "");

  let key: KeyObject | null = null;
  const seed = env("STUDIO_EDGE_SEED");
  if (seed) {
    const raw = Buffer.from(seed.replace(/=+$/, ""), "base64url");
    if (raw.length !== 32) throw new Error("STUDIO_EDGE_SEED is not a 32-byte base64url seed");
    key = createPrivateKey({ key: Buffer.concat([ED25519_PKCS8, raw]), format: "der", type: "pkcs8" });
  }
  return { project: env("STUDIO_PROJECT", "local"), apiUrl: env("STUDIO_API_URL").replace(/\/+$/, ""), controlUrl: env("STUDIO_CONTROL_URL", "http://control:31748").replace(/\/+$/, ""), logsUrl: env("STUDIO_LOGS_URL", "http://logs:44219").replace(/\/+$/, ""), password: env("STUDIO_ADMIN_TOKEN"), kid, key };
}

let cached: StudioConfig | null = null;
export const config = (): StudioConfig => (cached ??= load());

/** Whether this instance has an operator sign-in at all (a seed, a password and a key id). */
export const canSignIn = (c: StudioConfig): boolean => Boolean(c.key && c.password && c.kid);
