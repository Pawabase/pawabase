# Realtime

Realtime is realtime for a Pawabase instance. Apps subscribe to channels, see who is present, read recent messages, and hear when records change.

Port **41827**.

## What it does

- A WebSocket at `/realtime/v1/socket`
- Server-sent events at `/realtime/v1/sse`
- Publish, presence and history over HTTP
- Record changes on `resource:<name>` when a resource has realtime turned on
- Live queries: a list that updates as matching rows change
- Channel rules: who may join, publish or read history
- Limits on connections, channels and messages

Studio manages channel rules under `/realtime/v1/manage/realtime-channels`.

## Run

```bash
uv run uvicorn realtime.app:app --port 41827
```

## Test

```bash
uv run pytest
```
