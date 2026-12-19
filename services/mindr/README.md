# Mindr

Mindr is AI for a Pawabase instance: a model gateway, agents, knowledge bases, and Pawa, the builder.

Port **52861**.

## What it does

- Connect model providers and expose models under aliases
- OpenAI-shaped chat and embeddings at `/ai/v1`
- A playground, usage and recent gateway calls
- Vector fields: embed records and search a resource by meaning
- Agents with tools, runs, and approve-or-decline when a run waits
- Knowledge bases: add documents, search them
- Pawa: conversations that propose changes, wait for a yes, and can put a change back
- Saved connections an agent or flow can use

Apps call `/ai/v1`, `/agents`, `/agent-runs` and `/knowledge`. Studio manages providers, agents, knowledge bases and the builder under `/platform/v1/envs/{env}/`.

## Run

```bash
uv run uvicorn mindr.app:app --port 52861
```

## Test

```bash
uv run pytest
```
