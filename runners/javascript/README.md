# JavaScript runner

`runner.wasm` is the one program every function runs in: a JavaScript engine (StarlingMonkey, through Spin's build tools) with our code around it. Core gives
it a call as one message (`sandbox::pack`: the head as JSON, the function's code, the request's body); it loads the code, calls it with a web `Request` and the
context, and answers with a web `Response`. Nobody's function is ever built into it, so a deploy is a row in the database.

| File | What |
|---|---|
| `src/setup.js` | loaded before everything else: what the engine lacks |
| `src/index.js` | takes a call apart, runs it, sends back the answer, the logs and errors |
| `src/context.js` | the second argument of a function: `env`, `user`, `pawabase`, `admin`, `can`, `sql`, `cache`, `emit`, `queue` |
| `src/logs.js` | gathers what a function writes with `console` |
| `src/node/index.js` | every Node module a function may import, by name |
| `src/node/crypto.js` | hashing, signing and random values of `node:crypto`, on `@noble/hashes` |
| `src/node/process.js`, `async-hooks.js` | the few of Node's modules written here |
| `src/node/polyfill.js` | what the browser versions of Node's modules lack |
| `src/node/missing.js` | stand-ins for what a sandbox cannot do, such as files and sockets |

What the context asks for goes to `http://pawabase.internal`, which the sandbox answers itself (`sandbox::Host`); it is never on a network.

## Building it

Needed only when something here changed. With Node 22 or later:

```sh
cd runners/javascript
npm ci
npm run build                      # writes dist/runner.wasm
cp dist/runner.wasm runner.wasm    # this is the file that is committed
rm -r dist build
cargo test -p pawabase-sandbox -p pawabase-functions
```

A server makes machine code of it once, the first time (about a minute), and keeps that in its data folder. `functions::process::prepare` does it ahead of time,
for a container image.
