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
| `event`, `trigger` | What started it. `trigger.kind` is `call`, `event`, `schedule`, `webhook` or `queue`. |
| `env` | The project's values, and `PAWABASE_URL`, `PAWABASE_KEY`, `PAWABASE_PROJECT`. |

Anything on npm can be imported. A deploy installs what is new, writes the versions down and uses the same ones next time. Install scripts are never run.
Packages with native code, or that need a disk or raw sockets, cannot work; `node:crypto` hashes and signs but does not encrypt (use `crypto.subtle`).

## What starts one

- **A call** to `/functions/v1/<name>`, by anyone with the project's key, by signed-in people (or some roles), or by anyone at all.
- **An event**: `orders.created`, `orders.*`. Every change to a table with events on is one.
- **A schedule**: every so many seconds, or a cron expression in a time zone. Skipped while its last run is going.
- **A webhook** another service sends to `/webhooks/v1/<name>`. Stripe, Paystack, GitHub, Shopify, Slack and [Standard Webhooks](https://www.standardwebhooks.com) are checked by their signature.

Work that runs on its own is tried five times, over about 40 minutes. It is written down before the event is let go of, so stopping the service loses nothing;
a function may then see an event twice, and `event.id` tells. Functions that set each other off are stopped after five.

## Webhooks to other services

Other addresses can be told about events. Each message is signed as Standard Webhooks says (`webhook-id`, `webhook-timestamp`, `webhook-signature`), and tried eight times
over most of a day. An address nobody has answered at for three days is turned off.

## Limits

30 seconds and 64 MB a call (`FUNCTIONS_TIMEOUT`, `FUNCTIONS_MEMORY_MB`), and as many at once as fit the memory (`FUNCTIONS_AT_ONCE`); work that runs on its own
takes at most half of those places. Every call has a sandbox of its own that cannot reach the private network.

## Inside

`functions/` is the service, a folder for each thing it does, and `runner/` the program inside each sandbox.

| | |
| --- | --- |
| `app.py`, `container.py`, `settings.py` | Puts the addresses together; what every feature shares; the settings. |
| `definitions/` | Writing, deploying and trying functions, and going back to an earlier version. |
| `values/` | What functions find in `env`. |
| `deploy/` | From source to one script: `build.py` (esbuild), `packages.py` (npm), `semver.py`. |
| `calls/` | The public address, who may call, and running a function once. |
| `runtime/` | Spin, which runs the sandboxes and sleeps when nobody calls; how many run at once; what they may connect to. |
| `bridge/` | A running function's way into the project: `pawabase`, `admin`, `can`, `sql`, `cache`, `emit`, `queue`. |
| `triggers/`, `events/` | What starts a function, and what happened. |
| `jobs/`, `runs/` | Work nobody waits for: the queue, the worker, retries, history and replay; and what each run logged. |
| `webhooks/outgoing/`, `webhooks/incoming/` | Telling other services, and taking what they tell us. |
| `internal/` | A summary for control, and a copy for a backup. |
| `store/`, `common/` | The one SQLite file; times, errors and queries. |
| `copy.py`, `warm.py` | Commands: `python -m functions.copy save` or `load`, and what the image runs once while it is built. |

In a feature's folder `routes.py` is its addresses, `models.py` what is sent to them and `store.py` its tables. Only `store.py` files, `jobs/history.py` and
`internal/summary.py` write SQL.

```bash
uv sync && uv run pytest
uvx ruff check . && uvx ruff format .
cd runner && npm ci && npm run build
```
