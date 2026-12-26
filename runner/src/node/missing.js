/**
 * Stand-ins for the parts of Node that have nothing behind them in a sandbox.
 *
 * Importing one is fine: packages do that for paths they never take. Using it throws an error that
 * says why it cannot work, instead of "undefined is not a function".
 */

const noDisk = "there is no disk",
  noSockets = "they reach the outside with fetch()",
  noPrograms = "they cannot start programs";
/** Why each of them cannot work, for the error. */
export const WHY = {
  fs: noDisk,
  "fs/promises": noDisk,
  net: noSockets,
  tls: noSockets,
  dgram: noSockets,
  dns: noSockets,
  http: noSockets,
  https: noSockets,
  http2: noSockets,
  child_process: noPrograms,
  cluster: noPrograms,
  worker_threads: noPrograms,
};

/** A stand-in for the module `name`. Whatever is asked of it is there, and refuses when used. */
export function missing(name) {
  const refuse = (what) => {
    throw new Error(
      `Functions cannot use ${what ? `${name}.${what}` : name}: ${WHY[name] || "a sandbox has no such thing"}.`,
    );
  };
  const made = (what) =>
    new Proxy(function () {}, {
      get: (own, key) =>
        key === "prototype" ? own.prototype : key === Symbol.toPrimitive ? () => what : undefined,
      apply: () => refuse(what),
      construct: () => refuse(what),
    });
  const found = {};
  return new Proxy(found, {
    get: (own, key) =>
      typeof key === "symbol" || key === "then" || key === "__esModule"
        ? own[key]
        : key === "default"
          ? (found.self ??= missing(name))
          : (own[key] ??= made(key)),
  });
}
