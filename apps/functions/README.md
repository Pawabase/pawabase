# Functions

Your own JavaScript and TypeScript, run in this project: when it is called, when something happens, or by the clock.

```ts
import { z } from "zod";

export default async (request, { user, pawabase, queue }) => {
  if (!user?.hasRole("manager")) return new Response("Not allowed", { status: 403 });
  const { title } = z.object({ title: z.string() }).parse(await request.json());
  const task = await pawabase.from("tasks").create({ title });   // as whoever called: their policies apply
  await queue("tell-the-team", task);                            // runs on its own, and is tried again if it fails
  return task;
};
```

## What the code gets

The first argument is a standard `Request`; return a `Response`, a string or an object. The second argument:

| | |
| --- | --- |
| `user` | Who called, from their token: `id`, `email`, `roles`, `permissions`, `org`, `hasRole()`, `hasPermission()`. `null` when nobody is signed in. |
| `pawabase` | The [client](https://www.npmjs.com/package/@pawabase/client), acting as whoever called. |
| `admin` | The same, past every policy. Off until it is turned on for the function. |
| `can(policy, record?)` | Whether one of the project's policies lets the caller do something. |
| ``sql`…` `` | SQL on the project's own tables; values in `${}` are sent separately. Off until it is turned on. Policies do not apply, and changes made this way start no events unless the table captures them. |
| `cache` | `get`, `set(key, value, { ttl })`, `delete`, `increment(key, { by, ttl })`. Shared by the project's functions; `ttl` in seconds. |
| `queue(name, data, { delay })` | Runs a function later, on its own. |
| `emit(type, data)` | Sends an event, such as `order.paid`. |
| `event`, `trigger` | What started it. `trigger.kind` is `call`, `event`, `schedule` or `queue`. |
| `env` | The project's values, and `PAWABASE_URL`, `PAWABASE_KEY`, `PAWABASE_PROJECT`. |

Anything on npm can be imported. A deploy installs what is new, writes the versions down and uses the same ones next time. Install scripts are never run.
Packages with native code, or that need a disk or raw sockets, cannot work; `node:crypto` hashes and signs but does not encrypt (use `crypto.subtle`).

## What starts one

- **A call** to `/functions/v1/<name>`, by anyone with the project's key, by signed-in people (or some roles), or by anyone at all. A public function is how other services' webhooks come in.
- **An event**: `orders.created`, `orders.*`. Every change to a table with events on is one.
- **A schedule**: every so many seconds, or a cron expression in a time zone. Skipped while its last run is going.

Work that runs on its own is tried five times, over about 40 minutes. It is written down before the event is let go of, so stopping the service loses nothing;
a function may then see an event twice, and `event.id` tells. Functions that set each other off are stopped after five.

**Webhooks** tell other addresses about events, signed (`Pawabase-Signature: t=…,v1=<HMAC-SHA256 of "t.body">`) and tried eight times over most of a day.

## Limits

30 seconds and 64 MB a call (`FUNCTIONS_TIMEOUT`, `FUNCTIONS_MEMORY_MB`), and as many at once as fit the memory (`FUNCTIONS_AT_ONCE`); work that runs on its own
takes at most half of those places. Every call has a sandbox of its own that cannot reach the private network.

## Inside

`functions/` is the service: `routes.py` and `automation.py` (Studio's side), `build.py`, `packages.py` and `semver.py` (from source to one script), `runtime.py`
(Spin, which runs the sandboxes and sleeps when nobody calls), `bridge.py` (a running function's way into the project), `work.py` (events, schedules, retries, webhooks) and
`store.py` (one SQLite file). `runner/` is the program inside each sandbox.

```bash
uv sync && uv run pytest
cd runner && npm ci && npm run build
```
