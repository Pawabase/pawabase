# functions

Runs your own JavaScript and TypeScript inside the project. A service of its own: it shares nothing with Flowrun, keeps its data in one SQLite file, and the other services run without it.

```ts
export default async (request, { env, user, path }) => {
  const { name = "world" } = request.method === "POST" ? await request.json() : {};
  return { message: `Hello, ${name}` };
};
```

Return a `Response`, a string, or anything that becomes JSON. `env` holds your values, `PAWABASE_URL`, `PAWABASE_KEY` (the publishable key) and `PAWABASE_PROJECT`; `user` is who is signed in, or null; `path` is what follows the function's name. `import { createClient } from "@pawabase/client"` works: `createClient({ url: env.PAWABASE_URL, apiKey: env.PAWABASE_KEY, project: env.PAWABASE_PROJECT })`. Other npm packages do not yet.

Turn it on with `PAWABASE_STACKS=functions bin/pawabase up`. It needs `FUNCTIONS_SERVICE_KEY` in `.env`, which `bin/pawabase setup` adds.

## Addresses

- `/functions/v1/<name>` calls a function, with any method and anything after the name.
- `/functions/v1/manage/functions` lists, makes, deploys and deletes them; `/try` runs code without deploying it; `/runs` is what they logged.
- `/functions/v1/manage/function-values` sets what they find in `env`. Values are sealed and never shown again.

Each function says who may call it: `key` (any of the project's keys), `user` (someone signed in) or `public` (anyone).

## How it works

[Spin](https://spinframework.dev) runs one small WebAssembly program, the runner (`runner/`), in a new sandbox for every call. The code, its values and the request go in with the call, so a deploy restarts nothing and a function never sees what another one left behind.

- A call may take `FUNCTIONS_TIMEOUT` seconds (30) and use `FUNCTIONS_MEMORY_MB` (64). `FUNCTIONS_AT_ONCE` (10) run at the same time.
- Spin cannot end a call that never pauses. When one runs out of time a new Spin takes over, and the old one is ended once its other calls are done.
- Functions reach any `https` address and the project's own, not private addresses.
- The runner is compiled when the image is built: it takes half a minute and more memory than a small server has. The result fits processors like the builder's; on a different one it is compiled again at the first start.

## Work on it

`uv run pytest` runs the tests; they answer for Spin. One that builds real code is skipped when `esbuild` is not installed.
