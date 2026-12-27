// Passkeys in a real Chrome, with a security key that Chrome pretends to have.
// Start `cargo run -p ax1s-auth --example app` first, then:
//   node crates/auth/tests/browser.mjs [http://localhost:3000] [path to Chrome]
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import assert from "node:assert/strict";

const app = process.argv[2] ?? "http://localhost:3000";
const chrome = process.argv[3] ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const profile = mkdtempSync(join(tmpdir(), "ax1s-auth-"));
const browser = spawn(chrome, ["--headless=new", "--remote-debugging-port=0", "--no-first-run",
  `--user-data-dir=${profile}`, "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });

try {
  const port = await new Promise((found, failed) => {
    let said = "";
    browser.on("error", failed);
    setTimeout(() => failed(new Error(`Chrome did not start: ${said}`)), 20_000).unref();
    browser.stderr.on("data", (data) => {
      said += data;
      const match = said.match(/ws:\/\/127\.0\.0\.1:(\d+)\//);
      if (match) found(match[1]);
    });
  });
  const pages = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
  const socket = new WebSocket(pages.find((page) => page.type === "page").webSocketDebuggerUrl);
  await new Promise((open) => (socket.onopen = open));
  const waiting = new Map();
  let last = 0;
  socket.onmessage = ({ data }) => {
    const { id, result, error } = JSON.parse(data);
    const answer = waiting.get(id);
    if (answer) error ? answer[1](new Error(error.message)) : answer[0](result);
  };
  const call = (method, params = {}) => new Promise((...answer) => {
    waiting.set(++last, answer);
    socket.send(JSON.stringify({ id: last, method, params }));
  });
  const run = async (expression) => {
    const { result, exceptionDetails } = await call("Runtime.evaluate",
      { expression, awaitPromise: true, returnByValue: true, userGesture: true });
    if (exceptionDetails) throw new Error(JSON.stringify(exceptionDetails));
    return result.value;
  };
  const until = async (what) => {
    for (let i = 0; i < 100; i++) {
      const text = await run(`document.getElementById("show")?.textContent ?? ""`);
      if (text.includes(what)) return text;
      await new Promise((later) => setTimeout(later, 50));
    }
    throw new Error(`never saw ${what}: ${await run("document.body.innerText")}`);
  };

  await call("WebAuthn.enable");
  await call("WebAuthn.addVirtualAuthenticator", { options: { protocol: "ctap2",
    transport: "internal", hasResidentKey: true, hasUserVerification: true,
    isUserVerified: true, automaticPresenceSimulation: true } });
  await call("Page.enable");
  await call("Page.navigate", { url: app });
  await until("Sign in first.");

  await run(`document.forms[0].email.value = "ada@example.com";
    document.forms[0].password.value = "lamp river seven";
    document.querySelector('[value="/sign-up"]').click()`);
  await until('"user": "ada@example.com"');
  assert.equal(await run("document.cookie"), "", "scripts cannot read the cookie");
  await run(`document.getElementById("make").click()`);
  await until('"label": "This device"');
  await run(`document.getElementById("out").click()`);
  await until("Sign in first.");
  await run(`document.getElementById("use").click()`);
  const me = JSON.parse(await until('"passkey"'));
  assert.equal(me.user, "ada@example.com");
  assert.equal(me.devices[0].proofs[0][0], "passkey");
  assert.ok(me.passkeys[0].used);
  console.log("made a passkey, and signed in with it");
  socket.close();
} finally {
  browser.kill();
  await new Promise((gone) => browser.on("exit", gone));
  rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
