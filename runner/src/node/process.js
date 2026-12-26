/**
 * `node:process`, as much of it as means something in a sandbox.
 *
 * There is one program, no terminal and no signals, so most of it answers with something harmless:
 * packages read these when they are loaded, and must not fail on it.
 */
export const process = {
  env: {},
  argv: ["node", "function"],
  version: "v22.0.0",
  versions: { node: "22.0.0" },
  platform: "linux",
  arch: "wasm",
  pid: 1,
  title: "function",
  exitCode: 0,
  browser: false,
  cwd: () => "/",
  uptime: () => performance.now() / 1000,
  memoryUsage: () => ({ rss: 0, heapTotal: 0, heapUsed: 0, external: 0, arrayBuffers: 0 }),
  nextTick: (work, ...args) => {
    queueMicrotask(() => work(...args));
  },
  emitWarning: (warning) => console.warn(String(warning)),
  exit: () => {
    throw new Error("A function ends by returning, not with process.exit().");
  },
  hrtime: Object.assign(
    (since) => {
      const now = performance.now(),
        s = Math.floor(now / 1000),
        n = Math.floor((now % 1000) * 1e6);
      return since
        ? n < since[1]
          ? [s - since[0] - 1, n - since[1] + 1e9]
          : [s - since[0], n - since[1]]
        : [s, n];
    },
    { bigint: () => BigInt(Math.floor(performance.now() * 1e6)) },
  ),
  on() {
    return this;
  },
  once() {
    return this;
  },
  off() {
    return this;
  },
  removeListener() {
    return this;
  },
  emit: () => false,
  listenerCount: () => 0,
  stdout: { write: (text) => (console.log(String(text).replace(/\n$/, "")), true), isTTY: false },
  stderr: { write: (text) => (console.error(String(text).replace(/\n$/, "")), true), isTTY: false },
};
