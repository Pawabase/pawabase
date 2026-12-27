/**
 * What the JavaScript engine lacks. This has to come before anything from npm: some packages read
 * these the moment they are loaded.
 */
globalThis.global = globalThis;
globalThis.process = {
  env: {},
  browser: false,
  nextTick: (work, ...args) => {
    queueMicrotask(() => work(...args));
  },
};
// Packages look for it when they are made, long before they connect.
globalThis.WebSocket ??= class WebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  constructor() {
    throw new Error("Functions cannot open a WebSocket: a call is over in seconds.");
  }
};
