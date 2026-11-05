"""AI blocks: ask a model, embed text, search by meaning, and answer a question from your own data."""

from __future__ import annotations

import json
import re
from typing import Any

from pawabase_server.flows.engine import FlowError
from pawabase_server.flows.registry import Block, BlockResult

MAX_CONTEXT_CHARS = 24_000
ANSWER_SYSTEM = (
    "Answer the question using only the context below. If the context does not contain the answer, say you do not know. "
    "Be concise."
)


def _text(response: dict[str, Any]) -> str:
    choice = (response.get("choices") or [{}])[0]
    return str((choice.get("message") or {}).get("content") or "")


def _json_of(text: str) -> Any:
    """The JSON in a model's answer: the whole text, or the first fenced or bare object or array in it."""
    try:
        return json.loads(text)
    except ValueError:
        pass
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    for candidate in ([fenced.group(1)] if fenced else []) + [
        text[text.find(c) :] for c in "{[" if c in text
    ]:
        try:
            return json.JSONDecoder().raw_decode(candidate.strip())[0]
        except ValueError:
            continue
    raise FlowError("the model did not answer with JSON", code="bad_output")


def _messages(config: dict[str, Any]) -> list[dict[str, Any]]:
    messages = config.get("messages")
    if messages is not None:
        if not isinstance(messages, list) or not messages:
            raise FlowError("messages must be a non-empty list", code="bad_config")
        return messages
    prompt = config.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise FlowError("ask the model something: set prompt or messages", code="bad_config")
    out = []
    if config.get("system"):
        out.append({"role": "system", "content": str(config["system"])})
    out.append({"role": "user", "content": prompt})
    return out


def _settings(config: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {}
    for key in ("temperature", "max_tokens"):
        if config.get(key) is not None:
            body[key] = config[key]
    return body


class Chat(Block):
    """Asks a chat model and returns its answer."""

    key = "ai.chat"
    title = "Ask a model"
    category = "ai"
    config = [
        {
            "name": "model",
            "type": "string",
            "required": True,
            "description": "A model alias from the AI gateway",
        },
        {"name": "prompt", "type": "text", "description": "What to ask. Or use messages."},
        {"name": "system", "type": "text", "description": "Instructions for the model"},
        {
            "name": "messages",
            "type": "json",
            "description": "A full conversation, instead of a prompt",
        },
        {"name": "temperature", "type": "number"},
        {"name": "max_tokens", "type": "integer"},
        {
            "name": "json",
            "type": "boolean",
            "default": False,
            "description": "Expect JSON back and return it as `json`",
        },
    ]

    async def run(self, config, run):
        body = {"messages": _messages(config), **_settings(config)}
        if config.get("json"):
            body["response_format"] = {"type": "json_object"}
        response = await run.runtime.ai_chat(config["model"], body)
        text = _text(response)
        choice = (response.get("choices") or [{}])[0]
        output = {
            "text": text,
            "message": choice.get("message"),
            "finish_reason": choice.get("finish_reason"),
            "usage": response.get("usage"),
        }
        if config.get("json"):
            output["json"] = _json_of(text)
        return BlockResult(output=output)


class Embed(Block):
    """Turns text into vectors."""

    key = "ai.embed"
    title = "Embed text"
    category = "ai"
    config = [
        {
            "name": "model",
            "type": "string",
            "required": True,
            "description": "An embedding model alias",
        },
        {
            "name": "input",
            "type": "json",
            "required": True,
            "description": "A string, or a list of strings",
        },
    ]

    async def run(self, config, run):
        given = config.get("input")
        texts = [given] if isinstance(given, str) else given
        if not isinstance(texts, list) or not texts or not all(isinstance(t, str) for t in texts):
            raise FlowError("input must be a string or a list of strings", code="bad_config")
        answer = await run.runtime.ai_embed(config["model"], texts)
        return BlockResult(
            output={
                "vector": answer["vectors"][0],
                "vectors": answer["vectors"],
                "usage": answer["usage"],
            }
        )


class Search(Block):
    """Finds the records closest in meaning to some text (or a vector)."""

    key = "ai.search"
    title = "Search by meaning"
    category = "ai"
    config = [
        {"name": "resource", "type": "string", "required": True},
        {"name": "text", "type": "text", "description": "What to look for. Or use vector."},
        {"name": "vector", "type": "json"},
        {
            "name": "field",
            "type": "string",
            "description": "The vector field, when the resource has several",
        },
        {"name": "limit", "type": "integer", "default": 5},
        {"name": "metric", "type": "string", "default": "cosine", "enum": ["cosine", "l2", "ip"]},
        {"name": "max_distance", "type": "number"},
        {"name": "filters", "type": "json", "description": "Equality filters, {field: value}"},
    ]

    async def run(self, config, run):
        found = await run.runtime.resource_similar(
            config["resource"],
            text=config.get("text"),
            vector=config.get("vector"),
            field=config.get("field"),
            metric=config.get("metric") or "cosine",
            limit=int(config.get("limit") or 5),
            max_distance=config.get("max_distance"),
            filters=config.get("filters") or {},
        )
        return BlockResult(output=found)


class Answer(Block):
    """Answers a question from your own records: searches by meaning, then has a model answer from what it found."""

    key = "ai.answer"
    title = "Answer from my data"
    category = "ai"
    config = [
        {"name": "question", "type": "text", "required": True},
        {
            "name": "resource",
            "type": "string",
            "required": True,
            "description": "The resource to search",
        },
        {
            "name": "model",
            "type": "string",
            "required": True,
            "description": "The chat model that writes the answer",
        },
        {
            "name": "fields",
            "type": "array",
            "items": {"type": "string"},
            "required": True,
            "description": "Fields to show the model",
        },
        {
            "name": "field",
            "type": "string",
            "description": "The vector field, when the resource has several",
        },
        {"name": "top_k", "type": "integer", "default": 4},
        {"name": "max_distance", "type": "number"},
        {"name": "system", "type": "text", "description": "Replaces the default instructions"},
        {"name": "filters", "type": "json"},
    ]

    async def run(self, config, run):
        question = config.get("question")
        if not isinstance(question, str) or not question.strip():
            raise FlowError("there is no question to answer", code="bad_config")
        fields = config.get("fields") or []
        found = await run.runtime.resource_similar(
            config["resource"],
            text=question,
            field=config.get("field"),
            limit=int(config.get("top_k") or 4),
            max_distance=config.get("max_distance"),
            filters=config.get("filters") or {},
        )
        sources = found["data"]
        blocks, used = [], 0
        for number, row in enumerate(sources, 1):
            block = f"[{number}] " + "\n".join(
                f"{f}: {row[f]}" for f in fields if row.get(f) not in (None, "")
            )
            if used + len(block) > MAX_CONTEXT_CHARS:
                break
            blocks.append(block)
            used += len(block)
        system = (
            (config.get("system") or ANSWER_SYSTEM)
            + "\n\nContext:\n"
            + ("\n\n".join(blocks) or "(nothing found)")
        )
        response = await run.runtime.ai_chat(
            config["model"],
            {
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": question},
                ]
            },
        )
        return BlockResult(
            output={"text": _text(response), "sources": sources, "usage": response.get("usage")}
        )


class RunAgent(Block):
    """Hands a job to an agent and continues with its answer."""

    key = "ai.agent"
    title = "Run an agent"
    category = "ai"
    config = [
        {"name": "agent", "type": "string", "required": True},
        {"name": "input", "type": "text", "required": True, "description": "What to ask it"},
        {"name": "thread", "type": "string", "description": "Carry on an earlier conversation"},
        {
            "name": "wait",
            "type": "boolean",
            "default": True,
            "description": "Off, the flow carries on at once. Start another flow from the agent.run.finished event.",
        },
        {
            "name": "as_user",
            "type": "boolean",
            "default": False,
            "description": "Hold its tools to the rules of the user who started this flow",
        },
    ]

    async def run(self, config, run):
        wait = config.get("wait")
        return BlockResult(
            output=await run.runtime.agent_run(
                config["agent"],
                config["input"],
                thread=config.get("thread") or None,
                wait=True if wait is None else bool(wait),
                as_user=bool(config.get("as_user")),
            )
        )


class SearchKnowledge(Block):
    """Finds the passages in a knowledge base that best answer a question."""

    key = "ai.knowledge.search"
    title = "Search a knowledge base"
    category = "ai"
    config = [
        {"name": "base", "type": "string", "required": True},
        {"name": "query", "type": "text", "required": True},
        {"name": "limit", "type": "integer", "default": 5},
    ]

    async def run(self, config, run):
        found = await run.runtime.knowledge_search(
            config["base"], config["query"], limit=int(config.get("limit") or 5)
        )
        return BlockResult(output={"results": found})


class AddKnowledge(Block):
    """Adds text to a knowledge base. The same source added again replaces what was there."""

    key = "ai.knowledge.add"
    title = "Add to a knowledge base"
    category = "ai"
    config = [
        {"name": "base", "type": "string", "required": True},
        {"name": "text", "type": "text", "required": True},
        {"name": "title", "type": "string"},
        {
            "name": "source",
            "type": "string",
            "description": "What identifies it, so adding it again replaces it",
        },
        {
            "name": "owner_id",
            "type": "string",
            "description": "Only this user's searches will find it",
        },
    ]

    async def run(self, config, run):
        return BlockResult(
            output=await run.runtime.knowledge_add(
                config["base"],
                config["text"],
                title=config.get("title") or "",
                source_ref=config.get("source") or "",
                owner_id=config.get("owner_id") or "",
            )
        )


BLOCKS = [Chat, Embed, Search, Answer, RunAgent, SearchKnowledge, AddKnowledge]
