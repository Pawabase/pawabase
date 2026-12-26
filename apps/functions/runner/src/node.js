// What `import … from "node:…"` finds: the parts of Node that npm packages lean on. They are loaded once, while the runner is built, and are
// part of every sandbox from its first instruction, so importing them costs a call nothing.
import assert from "assert";
import buffer from "buffer";
import events from "events";
import path from "path-browserify";
import querystring from "querystring-es3";
import stream from "stream-browserify";
import stringDecoder from "string_decoder";
import url from "url";
import util from "util";
import crypto from "./crypto.js";

const { Buffer } = buffer;

export const process = {
  env: {}, argv: ["node", "function"], version: "v22.0.0", versions: { node: "22.0.0" }, platform: "linux", arch: "wasm", pid: 1, title: "function", exitCode: 0, browser: false,
  cwd: () => "/", uptime: () => performance.now() / 1000, memoryUsage: () => ({ rss: 0, heapTotal: 0, heapUsed: 0, external: 0, arrayBuffers: 0 }),
  nextTick: (work, ...args) => { queueMicrotask(() => work(...args)); },
  emitWarning: (warning) => console.warn(String(warning)),
  exit: () => { throw new Error("A function ends by returning, not with process.exit()."); },
  hrtime: Object.assign((since) => { const now = performance.now(), s = Math.floor(now / 1000), n = Math.floor((now % 1000) * 1e6); return since ? (n < since[1] ? [s - since[0] - 1, n - since[1] + 1e9] : [s - since[0], n - since[1]]) : [s, n]; }, { bigint: () => BigInt(Math.floor(performance.now() * 1e6)) }),
  on() { return this; }, once() { return this; }, off() { return this; }, removeListener() { return this; }, emit: () => false, listenerCount: () => 0,
  stdout: { write: (text) => (console.log(String(text).replace(/\n$/, "")), true), isTTY: false }, stderr: { write: (text) => (console.error(String(text).replace(/\n$/, "")), true), isTTY: false },
};

/** One call has a sandbox to itself, so the store that was set last is the call's. */
class AsyncLocalStorage {
  run(store, work, ...args) {
    const before = this.store;
    this.store = store;
    const back = () => { this.store = before; };
    try {
      const made = work(...args);
      if (typeof made?.then === "function") return made.finally(back);
      back();
      return made;
    } catch (error) { back(); throw error; }
  }
  exit(work, ...args) { return this.run(undefined, work, ...args); }
  enterWith(store) { this.store = store; }
  getStore() { return this.store; }
  disable() { this.store = undefined; }
}
class AsyncResource { runInAsyncScope(work, self, ...args) { return work.apply(self, args); } static bind(work) { return work; } emitDestroy() { return this; } }

/** A part of Node there is nothing behind in a sandbox. Importing it is fine, as packages do that for paths they never take; using it says why not. */
function missing(name) {
  const refuse = (what) => { throw new Error(`Functions cannot use ${what ? `${name}.${what}` : name}: ${WHY[name] || "a sandbox has no such thing"}.`); };
  const made = (what) => new Proxy(function () {}, { get: (own, key) => (key === "prototype" ? own.prototype : key === Symbol.toPrimitive ? () => what : undefined), apply: () => refuse(what), construct: () => refuse(what) });
  const found = {};
  return new Proxy(found, { get: (own, key) => (typeof key === "symbol" || key === "then" || key === "__esModule" ? own[key] : key === "default" ? found.self ??= missing(name) : own[key] ??= made(key)) });
}
const noDisk = "there is no disk", noSockets = "they reach the outside with fetch()", noPrograms = "they cannot start programs";
const WHY = { fs: noDisk, "fs/promises": noDisk, net: noSockets, tls: noSockets, dgram: noSockets, dns: noSockets, http: noSockets, https: noSockets, http2: noSockets, child_process: noPrograms, cluster: noPrograms, worker_threads: noPrograms };

const promisesOfTimers = { setTimeout: (ms, value) => new Promise((done) => setTimeout(() => done(value), ms)), setImmediate: (value) => new Promise((done) => setTimeout(() => done(value), 0)) };
Object.assign(util, { TextEncoder, TextDecoder });
util.promisify ??= (work) => (...args) => new Promise((done, fail) => work(...args, (error, value) => (error ? fail(error) : done(value))));
util.types ??= {};
util.types.isUint8Array ??= (value) => value instanceof Uint8Array;
Object.assign(url, { URL, URLSearchParams, fileURLToPath: (value) => new URL(value).pathname, pathToFileURL: (value) => new URL(`file://${value}`) });
stream.promises ??= { pipeline: (...parts) => new Promise((done, fail) => stream.pipeline(...parts, (error) => (error ? fail(error) : done()))) };

const http = { Agent: class {}, METHODS: ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"], STATUS_CODES: {} };
const over = (base, rest) => new Proxy(base, { get: (own, key) => (key in own ? own[key] : key === "default" ? undefined : rest[key]) });

export const modules = {
  assert, "assert/strict": assert.strict, async_hooks: { AsyncLocalStorage, AsyncResource, executionAsyncId: () => 1 }, buffer: { ...buffer, Blob: globalThis.Blob }, crypto, events, path, "path/posix": path, process, punycode: {},
  querystring, stream, "stream/promises": stream.promises, "stream/web": { ReadableStream, WritableStream, TransformStream }, string_decoder: stringDecoder, url, util, "util/types": util.types,
  constants: {}, module: { createRequire: () => (name) => modules[name.replace(/^node:/, "")] ?? missing(name) }, diagnostics_channel: { channel: () => ({ hasSubscribers: false, publish() {} }) },
  os: { EOL: "\n", platform: () => "linux", type: () => "Linux", arch: () => "wasm", release: () => "", hostname: () => "function", homedir: () => "/", tmpdir: () => "/tmp", cpus: () => [], endianness: () => "LE", totalmem: () => 0, freemem: () => 0 },
  perf_hooks: { performance }, timers: { setTimeout, clearTimeout, setInterval, clearInterval, setImmediate: (work, ...args) => setTimeout(work, 0, ...args), clearImmediate: clearTimeout }, "timers/promises": promisesOfTimers, tty: { isatty: () => false },
  http: over(http, missing("http")), https: over(http, missing("https")), zlib: missing("zlib"), v8: missing("v8"), vm: missing("vm"),
  ...Object.fromEntries(Object.keys(WHY).filter((name) => !name.startsWith("http") || name === "http2").map((name) => [name, missing(name)])),
};

/** Some packages take these from the air instead of importing them. */
export function globals() {
  Object.assign(globalThis, { Buffer, process, global: globalThis });
  globalThis.setImmediate ??= modules.timers.setImmediate;
  globalThis.clearImmediate ??= clearTimeout;
}
