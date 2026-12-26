# runner

`runner.wasm` is the one program every function runs in: a JavaScript engine (StarlingMonkey, through Spin's build tools) with our code around it. Core gives
it a call as one message (`sandbox::pack`: the head as JSON, the function's code, the request's body); it loads the code, calls it with a web `Request` and the
context, and answers with a web `Response`. Nobody's function is ever built into it, so a deploy is a row in the database.

| File | What |
|---|---|
| `src/first.js` | loaded before everything else: what the engine lacks |
| `src/index.js` | takes a call apart, runs it, sends back the answer, the logs and errors |
| `src/context.js` | the second argument of a function: `env`, `user`, `pawabase`, `admin`, `can`, `sql`, `cache`, `emit`, `queue` |
| `src/crypto.js` | WebCrypto that the engine lacks, on `@noble/hashes` |
| `src/node.js` | the few Node modules npm packages expect |

What the context asks for goes to `http://pawabase.internal`, which the sandbox answers itself (`sandbox::Host`); it is never on a network.

## Building it

Needed only when something here changed. With Node 22 or later:

```sh
cd runner
npm ci
npm run build                      # writes dist/runner.wasm
cp dist/runner.wasm runner.wasm    # this is the file that is committed
rm -r dist build
cargo test -p pawabase-sandbox -p pawabase-functions
```

A server makes machine code of it once, the first time (about a minute), and keeps that in its data folder. `functions::process::prepare` does it ahead of time,
for a container image.
