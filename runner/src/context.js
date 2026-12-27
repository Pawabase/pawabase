/**
 * The second argument a function gets: who asked, what started it, and its ways into the project.
 *
 * All of them go to Core over `http://pawabase.internal`, an address only the sandbox knows. Core
 * knows this call by a word that stops working when the call ends. The code never holds a key or a
 * password.
 */
import { createClient } from "@pawabase/client";

/** Taken before the function's code runs, which may put its own `fetch` in place. */
const own = globalThis.fetch;

/** Makes the context of one call from the head Core sent. */
export function context(head) {
  const { url, word } = head.bridge || {};
  /** Asks Core for something. Throws with Core's own words when it says no. */
  async function ask(what, body) {
    const reply = await own(`${url}/${what}`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-call": word },
      body: JSON.stringify(body),
    });
    const said = reply.status === 204 ? null : await reply.json();
    if (!reply.ok)
      throw Object.assign(new Error(said?.error?.message || said?.message || `${what} failed`), {
        status: reply.status,
      });
    return said;
  }
  /** The project's client, asking as whoever called or as the project itself. */
  const client = (as) =>
    createClient({
      url: head.env.PAWABASE_URL || "http://localhost",
      project: head.env.PAWABASE_PROJECT,
      apiKey: head.env.PAWABASE_KEY || "none",
      persistSession: false,
      fetch: (address, init = {}) => {
        const asked = new Request(address, init),
          to = new URL(asked.url),
          headers = new Headers(asked.headers);
        headers.delete("apikey");
        // Core knows who called, and adds what is needed.
        headers.delete("authorization");
        headers.set("x-call", word);
        return own(`${url}/${as}${to.pathname}${to.search}`, { ...init, headers });
      },
    });
  const user = head.user && { ...head.user };
  // Not listed when the user is turned into JSON
  if (user)
    Object.defineProperties(user, {
      hasRole: { value: (role) => user.roles.includes(role) },
      hasPermission: {
        value: (name) => user.permissions.includes(name) || user.permissions.includes("*"),
      },
    });
  // Made when first used: most functions need one of them, or neither.
  const held = {};
  return {
    env: head.env,
    path: head.path,
    user,
    trigger: head.trigger,
    event: head.event ?? null,
    /** The project's client, as whoever called: their policies apply. */
    get pawabase() {
      return (held.caller ??= client("caller"));
    },
    /** The same client as the project itself, past every policy. Off until it is allowed for the function. */
    get admin() {
      return (held.admin ??= client("admin"));
    },
    /** Whether the caller passes a policy. */
    can: async (policy, record) => (await ask("can", { policy, record })).allowed,
    /** Runs SQL. As a template, what is put in goes as parameters and never into the text. */
    sql: async (text, ...values) =>
      (
        await ask(
          "sql",
          Array.isArray(text)
            ? { text: text.reduce((made, part, i) => `${made}$${i}${part}`), params: values }
            : { text, params: values[0] ?? [] },
        )
      ).rows,
    /** Values kept for a while, shared by every call. `ttl` in seconds. */
    cache: {
      get: async (key) => (await ask("cache", { do: "get", key })).value,
      set: async (key, value, { ttl } = {}) => {
        await ask("cache", { do: "set", key, value, ttl });
      },
      delete: async (key) => {
        await ask("cache", { do: "delete", key });
      },
      increment: async (key, { by = 1, ttl } = {}) =>
        (await ask("cache", { do: "increment", key, by, ttl })).value,
    },
    /** Says that something happened. Triggers and webhooks hear it. */
    emit: async (type, data = {}) => (await ask("emit", { type, data })).id,
    /** Runs a function later, on its own. `delay` in seconds; `key`: with the same key it is queued once. */
    queue: async (name, data = {}, { delay = 0, retries, key } = {}) =>
      (await ask("queue", { name, data, delay, retries, key })).id,
  };
}
