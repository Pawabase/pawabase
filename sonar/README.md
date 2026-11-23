# Sonar

A terminal app that shows every failure across the Pawabase platform as it happens, and the full trace behind any one of them.

```
make sonar                      # on the backend server, in /opt/pawabase
make sonar PROJECT=acme-shop    # only one project's failures
make sonar TRACE=job:146d23ea…  # open straight on one trace
```

The first run makes a read-only agent key for Sonar and keeps it in `.deploy/sonar.key`. It can only read: Sonar never changes anything.

## What you see

**The live feed.** At the top is one count per service for the window: API, jobs, flows, webhooks and mail. Below it are the failures,
newest first, polled every 3 seconds. On the right is the highlighted failure in full:

- its error kind and message
- the exact step it broke at, such as `key (secret.get)` in a flow or `db: INSERT INTO orders` in a request
- its project and environment
- its trace id

Under that is **Repeating most**: the failures that happen again and again, which is where to look first.

**A trace** (`enter` on a failure, or `t` and an id) shows everything connected to the failure as a waterfall:

- the request, with its spans
- the events it emitted
- the jobs it queued
- the flows those jobs ran, step by step
- the webhook deliveries the events caused

Failing parts are red. The panel on the right shows the chosen part's error, the step it broke at, where in your code (when a
traceback was kept), its detail and its logs.

## Keys

| Key | Feed | Trace |
| --- | --- | --- |
| `enter` | open the highlighted failure's trace | |
| `/` | search the error messages | |
| `p` | only one project (empty: all) | |
| `t` | open a trace by id: a request id, or `job:`, `flow:`, `event:`, `webhook:`, `mail:` and an id | |
| `1`–`5`, `0` | only API, jobs, flows, webhooks or mail; `0` for all | |
| `w` | the window: 15 min, 1 h, 6 h, 1 day, 7 days | |
| `space` | pause or resume the live feed | |
| `c` | clear every filter | |
| `e` | | jump to the next failing part |
| `y` | | copy the trace id |
| `esc` | close the prompt | back to the feed |
| `r` | reload | reload |
| `q` | quit | quit |

## From your own machine

Sonar talks only to the agent's HTTP API (`/agent/v1/traces/...`). From a laptop, reach the agent over an SSH tunnel and give it a read
key:

```
ssh -L 8090:127.0.0.1:8090 you@backend-server        # the agent listens on 127.0.0.1:8090 there
uv tool install ./sonar                              # or: pip install ./sonar
SONAR_KEY=pbag_… sonar --url http://127.0.0.1:8090
```

`SONAR_URL`, `SONAR_KEY`, `SONAR_KEY_FILE` and `SONAR_PROJECT` can be set instead of the flags.

## What it reads

Sonar records nothing itself. The agent joins what the platform already keeps, using the ids they share:

- request logs, with their spans
- job runs
- flow runs, with every step
- events
- webhook deliveries
- mail

A job of a flow that failed shows once, as the flow run, because that names the step that broke. The API is
`GET /agent/v1/traces/failures`, `/traces/top` and `/traces/{ref}`.
