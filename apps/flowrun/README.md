# Flowrun

Flowrun runs the work that happens after a request: flows, background jobs, schedules, custom routes, and webhooks in and out.

Port **46093**.

## What it does

- Visual flows: trigger, steps, retries, a run trace
- Invoke a flow at `/flows/v1/{name}`
- Custom HTTP routes compiled onto `/rest/vN`
- Event subscriptions that start a flow or call a function when something happens
- Outbound webhooks with signing secrets, delivery history, test sends and redelivery
- Inbound hooks at `/hooks/v1/{env}/{slug}`, with verification and replay
- Schedules: cron or interval, and run now
- The job queue: queued, running, failed, replay
- Workers and retry policies

Studio manages these under `/platform/v1/envs/{env}/` (`flows`, `routes`, `webhooks`, `inbound-hooks`, `schedules`, `jobs`, and the rest).

## Run

```bash
uv run uvicorn flowrun.app:app --port 46093
```

## Test

```bash
uv run pytest
```
