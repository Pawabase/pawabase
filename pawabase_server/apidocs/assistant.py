"""The published reference's assistant: readers ask about the API with their own AI key ("bring your own model").

The reader picks a provider and pastes a key on the page. The key comes with each question, is used for that one call and is never
stored or logged: the page keeps it in memory, and closing the panel forgets it. The answer comes from the published reference alone
(what the reader can already see), so nothing of the owner's is given away and nothing is billed to them. Questions are still limited
per hour, for the whole environment (the owner's ``ai.per_hour``) and per reader address, because the page is public.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

import httpx
from pydantic_ai import Agent
from pydantic_ai.exceptions import ModelHTTPError
from sillo.exceptions import HTTPException

from pawabase_server.ai import providers
from pawabase_server.ai.catalog import PROVIDERS

#: Characters of reference the model is given: enough for a few dozen tables, small enough for any model.
BRIEF_LIMIT = 24_000
MAX_QUESTION = 2_000
MAX_TURNS = 8
PER_ADDRESS_HOUR = 30
HOUR = 3600.0

#: The providers a reader can bring a key for. Not "OpenAI-compatible": a reader-chosen address would let anyone aim this server
#: at any host.
READER_PROVIDERS = ("openai", "anthropic", "gemini", "groq", "mistral", "xai")
MAX_KEY = 400

_asked: dict[str, list[float]] = {}
logger = logging.getLogger("pawabase.docs")

INSTRUCTIONS = """\
You answer questions about one API for the developers using it. Everything you know about the API is in the reference below; \
if it isn't there, say you don't know and suggest asking the API's owner. Never invent endpoints, fields or behaviour.

Prefer the official SDKs in examples, and use them exactly as the cheat sheet shows: JavaScript `@pawabase/client` \
and Python `pawabase`. Use placeholders for keys (pb_pk_your_key), never real ones. Keep answers short and practical: \
a sentence or two, then a code block when code helps. Use Markdown code fences with a language."""

SDK_SHEET = """\
SDK cheat sheet (exact):
JavaScript: import { createClient } from "@pawabase/client";
  const pawabase = createClient({ url, project, environment, apiKey: "pb_pk_your_key" });
  await pawabase.from("t").eq("col", v).order("created_at", "desc").perPage(20)  -> { data, ... }
  await pawabase.from("t").get(id); .create({ ... }); .update(id, { ... }); .delete(id)
  await pawabase.auth.signUp({ email, password }); await pawabase.auth.signInWithPassword({ email, password })
  await pawabase.storage.from("bucket").upload("path/file.png", file)
  await pawabase.routes.post("/orders/ID/pay", body)  (also get/put/patch/delete; path under /rest/v1)
  await pawabase.flows.run("name", input)
  const channel = pawabase.realtime.channel("room"); channel.on("message", fn); await channel.subscribe()
Python: from pawabase import Pawabase
  pb = Pawabase(url, "pb_pk_your_key", project=project, environment=environment)
  pb.from_("t").eq("col", v).per_page(20).execute(); pb.from_("t").get(id); .create(**values); .update(id, **values); .delete(id)
  pb.auth.sign_up(email=..., password=...); pb.auth.sign_in_with_password(email=..., password=...)
  pb.storage.from_("bucket").upload("path/file.png", data, content_type="image/png")
  pb.routes.post("/orders/ID/pay", **body); pb.flows.invoke("name", **input)
HTTP: headers apikey, x-project-id, x-environment; Authorization: Bearer <token> for a signed-in person.
  Tables at /rest/v1/<table>[/<id>]; list takes filter[col]=op.value, sort=-col, per_page, page."""


def _schema_fields(document: dict[str, Any], schema: Any) -> list[str]:
    if isinstance(schema, dict) and "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        schema = (document.get("components") or {}).get("schemas", {}).get(name, {})
    required = set((schema or {}).get("required") or [])
    out = []
    for name, prop in ((schema or {}).get("properties") or {}).items():
        kinds = [
            p.get("type") for p in prop.get("anyOf", [prop]) if p.get("type") not in (None, "null")
        ]
        enum = next((p.get("enum") for p in prop.get("anyOf", [prop]) if p.get("enum")), None)
        kind = kinds[0] if kinds else "any"
        out.append(
            f"{name}:{kind}{'*' if name in required else ''}{'(' + '|'.join(map(str, enum)) + ')' if enum else ''}"
        )
    return out


def brief(reference: dict[str, Any]) -> str:
    """The published reference as text a model can read: the same facts the page shows."""
    document = reference.get("document") or {}
    lines = [
        f"API: {reference.get('title')}",
        f"Base URL: {reference.get('api_url')}  project: {reference.get('project')}  environment: {reference.get('environment')}",
    ]
    if reference.get("intro"):
        lines.append(f"About: {reference['intro']}")
    lines.append(SDK_SHEET)
    notes = reference.get("notes") or {}
    tables: dict[str, list[str]] = {}
    routes: list[str] = []
    services: list[str] = []
    for path, item in (document.get("paths") or {}).items():
        for method, op in item.items():
            if not isinstance(op, dict):
                continue
            label = f"{method.upper()} {path}"
            if op.get("x-pawabase-kind") in ("auth", "storage", "realtime", "ai"):
                services.append(f"- {label}: {op.get('summary') or ''}")
                continue
            if op.get("x-pawabase-kind") == "routes":
                body = (
                    op.get("requestBody", {})
                    .get("content", {})
                    .get("application/json", {})
                    .get("schema")
                )
                local = path.removeprefix("/rest/v1")
                extra = f" body {', '.join(_schema_fields(document, body))}" if body else ""
                note = notes.get(f"{method.upper()} {local}")
                routes.append(
                    f"- {label}: {op.get('summary') or ''}{extra}{' | ' + note if note else ''}"
                )
                continue
            name = path.removeprefix("/rest/v1/").split("/", 1)[0]
            entry = tables.setdefault(name, [])
            entry.append(label)
            if method == "post" and "{" not in path:
                body = (
                    op.get("requestBody", {})
                    .get("content", {})
                    .get("application/json", {})
                    .get("schema")
                )
                entry.insert(0, "columns " + ", ".join(_schema_fields(document, body)))
    if tables:
        lines.append("Tables (* required):")
        for name, entry in sorted(tables.items()):
            note = notes.get(name)
            lines.append(f"- {name}: {'; '.join(entry)}{' | ' + note if note else ''}")
    if routes:
        lines.append("Routes:")
        lines.extend(routes)
    flows = reference.get("flows") or []
    if flows:
        lines.append("Flows (POST /flows/v1/<name>, JSON body is the input):")
        for f in flows:
            note = notes.get(f"flow:{f['name']}")
            lines.append(
                f"- {f['name']}: {f.get('description') or ''} input {', '.join(f.get('input') or []) or 'any'}; who: {f['policy']}"
                + (f" | {note}" if note else "")
            )
    if services:
        lines.append("Platform endpoints (sign-in, storage, realtime, AI):")
        lines.extend(services)
    sections = reference.get("sections") or []
    if "auth" in sections:
        lines.append(
            "Sign-in: POST /auth/v1/signup {email,password}; POST /auth/v1/token {grant_type:password,email,password}."
        )
    if "storage" in sections:
        lines.append("Storage: PUT /storage/v1/object/<bucket>/<path> with the file as the body.")
    if "realtime" in sections:
        lines.append(
            "Realtime: WebSocket /realtime/v1/socket?apikey=..&project=..&environment=..; the SDK's realtime.channel()."
        )
    if reference.get("support"):
        lines.append(f"Owner contact: {reference['support']}")
    return "\n".join(lines)[:BRIEF_LIMIT]


def _limit(key: str, allowed: int, message: str) -> None:
    now = time.monotonic()
    recent = [t for t in _asked.get(key, []) if now - t < HOUR]
    if len(recent) >= allowed:
        raise HTTPException(status_code=429, detail=message, headers={"retry-after": "600"})
    recent.append(now)
    if len(_asked) > 20_000:
        _asked.clear()
    _asked[key] = recent


def clean_question(body: Any) -> tuple[str, list[dict[str, str]]]:
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="send {question, history}")
    question = body.get("question")
    if not isinstance(question, str) or not question.strip() or len(question) > MAX_QUESTION:
        raise HTTPException(
            status_code=422, detail=f"question is text of 1 to {MAX_QUESTION} characters"
        )
    history = []
    for turn in (body.get("history") or [])[-MAX_TURNS:]:
        if (
            isinstance(turn, dict)
            and turn.get("role") in ("user", "assistant")
            and isinstance(turn.get("text"), str)
        ):
            history.append({"role": turn["role"], "text": turn["text"][:4000]})
    return question.strip(), history


def providers_offered() -> list[dict[str, str]]:
    return [{"id": kind, "label": PROVIDERS[kind]["label"]} for kind in READER_PROVIDERS]


def clean_credentials(body: Any, *, model: bool = True) -> tuple[str, str, str]:
    """The reader's ``provider``, ``key`` and (for a question) ``model``. 422 naming what's wrong, never echoing the key."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="send JSON")
    kind = body.get("provider")
    if kind not in READER_PROVIDERS:
        raise HTTPException(
            status_code=422, detail=f"provider is one of {', '.join(READER_PROVIDERS)}"
        )
    key = body.get("key")
    if not isinstance(key, str) or not key.strip() or len(key) > MAX_KEY:
        raise HTTPException(status_code=422, detail="paste your provider's API key")
    chosen = body.get("model") if model else ""
    if model and (not isinstance(chosen, str) or not chosen.strip() or len(chosen) > 200):
        raise HTTPException(status_code=422, detail="choose a model")
    return kind, key.strip(), (chosen or "").strip()


def _upstream_status(error: BaseException) -> int:
    """What the provider itself answered. (The gateway turns a provider's 401 into 502, since there the key is the server's; here
    it is the reader's, so a 401 is theirs to fix.)"""
    while isinstance(error, ExceptionGroup) and error.exceptions:
        error = error.exceptions[-1]
    if isinstance(error, ModelHTTPError):
        return error.status_code
    if isinstance(error, providers.ProviderError):
        said = re.search(r"answered (\d{3})", error.message or "")
        return int(said.group(1)) if said else error.status
    return getattr(providers.refusal(error), "status", 502)


def _refused(kind: str, error: BaseException) -> HTTPException:
    """The provider's refusal in the reader's words. Its text is never passed on or logged: it can quote the key."""
    status = _upstream_status(error)
    name = PROVIDERS[kind]["label"]
    logger.info(
        "docs assistant: %s refused a reader's call (%s, %s)", name, status, type(error).__name__
    )
    if status in (401, 403):
        return HTTPException(
            status_code=401, detail=f"{name} didn't accept that key. Check it and try again."
        )
    if status == 404:
        return HTTPException(
            status_code=404, detail=f"That model isn't available with this {name} key."
        )
    if status == 429:
        return HTTPException(
            status_code=429,
            detail=f"{name} says this key is over its limit right now. Wait a moment, or use another key.",
        )
    return HTTPException(
        status_code=502, detail=f"{name} couldn't answer just now. Try again in a moment."
    )


async def models(kind: str, key: str) -> list[dict[str, str]]:
    """The chat models the reader's key can use: also the check that the key works."""
    async with httpx.AsyncClient(timeout=providers.TIMEOUT) as client:
        try:
            found = await providers.list_models(client, kind, providers.address_of(kind), key)
        except Exception as error:  # noqa: BLE001 - any refusal, reworded without the provider's text
            raise _refused(kind, error) from None
    return [
        {"id": m["id"], "label": m.get("label") or m["id"]}
        for m in found
        if m.get("kind") == "chat"
    ]


async def ask(
    *,
    env: str,
    ai: dict[str, Any],
    reference: dict[str, Any],
    question: str,
    history: list[dict[str, str]],
    address: str,
    kind: str,
    key: str,
    model: str,
) -> dict[str, Any]:
    """One answer, with the reader's own key and model. 404 when the owner hasn't switched the assistant on; 429 past the limits."""
    if not ai.get("enabled"):
        raise HTTPException(status_code=404, detail="This reference has no assistant.")
    _limit(
        f"env:{env}",
        ai.get("per_hour") or 60,
        "The assistant has answered as many questions as it may this hour. Try again later.",
    )
    _limit(
        f"who:{env}:{address}",
        min(PER_ADDRESS_HOUR, ai.get("per_hour") or 60),
        "You've asked a lot this hour. Try again in a while.",
    )
    instructions = INSTRUCTIONS
    if ai.get("instructions"):
        instructions += f"\n\nThe API's owner adds:\n{ai['instructions']}"
    conversation = "".join(
        f"{'Reader' if t['role'] == 'user' else 'You'}: {t['text']}\n\n" for t in history
    )
    prompt = f"{conversation}Reader: {question}" if conversation else question
    async with httpx.AsyncClient(timeout=providers.TIMEOUT) as client:
        chat = providers.chat_model(
            kind,
            model,
            address=providers.address_of(kind),
            custom_address="",
            key=key,
            client=client,
            params={"temperature": 0.2, "max_tokens": 1200},
            retries=False,
        )
        agent = Agent(
            chat, instructions=f"{instructions}\n\n--- The reference ---\n{brief(reference)}"
        )
        try:
            result = await agent.run(prompt)
        except Exception as error:  # noqa: BLE001 - the provider's refusal, reworded without its text
            raise _refused(kind, error) from None
    return {"answer": str(result.output)}
