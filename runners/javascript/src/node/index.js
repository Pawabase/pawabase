/**
 * What `import … from "node:…"` finds: the parts of Node that npm packages lean on.
 *
 * They are loaded once, while the runner is built, and are part of every sandbox from its first
 * instruction, so importing them costs a call nothing.
 */
import assert from "assert";
import buffer from "buffer";
import events from "events";
import path from "path-browserify";
import querystring from "querystring-es3";
import stream from "stream-browserify";
import stringDecoder from "string_decoder";
import url from "url";
import util from "util";
import "./polyfill.js";
import { AsyncLocalStorage, AsyncResource } from "./async-hooks.js";
import crypto from "./crypto.js";
import { missing, WHY } from "./missing.js";
import { process } from "./process.js";

const { Buffer } = buffer;

const promisesOfTimers = {
  setTimeout: (ms, value) => new Promise((done) => setTimeout(() => done(value), ms)),
  setImmediate: (value) => new Promise((done) => setTimeout(() => done(value), 0)),
};
// Packages read these names when they are loaded. Asking for anything else over `http` refuses.
const http = {
  Agent: class {},
  METHODS: ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
  STATUS_CODES: {},
};

/** `base`, and `rest` for whatever `base` has not. */
const over = (base, rest) =>
  new Proxy(base, {
    get: (own, key) => (key in own ? own[key] : key === "default" ? undefined : rest[key]),
  });

/** Every module by its name, without `node:`. */
export const modules = {
  assert,
  "assert/strict": assert.strict,
  async_hooks: { AsyncLocalStorage, AsyncResource, executionAsyncId: () => 1 },
  buffer: { ...buffer, Blob: globalThis.Blob },
  crypto,
  events,
  path,
  "path/posix": path,
  process,
  punycode: {},
  querystring,
  stream,
  "stream/promises": stream.promises,
  "stream/web": { ReadableStream, WritableStream, TransformStream },
  string_decoder: stringDecoder,
  url,
  util,
  "util/types": util.types,
  constants: {},
  module: { createRequire: () => (name) => modules[name.replace(/^node:/, "")] ?? missing(name) },
  diagnostics_channel: { channel: () => ({ hasSubscribers: false, publish() {} }) },
  os: {
    EOL: "\n",
    platform: () => "linux",
    type: () => "Linux",
    arch: () => "wasm",
    release: () => "",
    hostname: () => "function",
    homedir: () => "/",
    tmpdir: () => "/tmp",
    cpus: () => [],
    endianness: () => "LE",
    totalmem: () => 0,
    freemem: () => 0,
  },
  perf_hooks: { performance },
  timers: {
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    setImmediate: (work, ...args) => setTimeout(work, 0, ...args),
    clearImmediate: clearTimeout,
  },
  "timers/promises": promisesOfTimers,
  tty: { isatty: () => false },
  http: over(http, missing("http")),
  https: over(http, missing("https")),
  zlib: missing("zlib"),
  v8: missing("v8"),
  vm: missing("vm"),
  // `http` and `https` are above, with their names; the others have nothing at all.
  ...Object.fromEntries(
    Object.keys(WHY)
      .filter((name) => !name.startsWith("http") || name === "http2")
      .map((name) => [name, missing(name)]),
  ),
};

/** Some packages take these from the air instead of importing them. */
export function globals() {
  Object.assign(globalThis, { Buffer, process, global: globalThis });
  globalThis.setImmediate ??= modules.timers.setImmediate;
  globalThis.clearImmediate ??= clearTimeout;
}
