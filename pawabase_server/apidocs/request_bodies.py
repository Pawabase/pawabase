"""The real request body of routes that read it themselves.

Sillo documents a body from a route's ``request_model``.  A POST, PUT or PATCH without one gets a stand-in, ``{"example": "This is an
example request body"}``, which is wrong both ways: most such routes read no body at all, and the rest read one the stand-in doesn't
describe (they parse a model inside the handler, accept free-form JSON, or take a file).  ``fix_body`` replaces the stand-in with
what the handler really reads, written from the handlers, and removes it where nothing is read.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from pawabase_server.apidocs.examples import ULID
from pawabase_server.routes.data.agents import AgentDecideBody, AgentRunBody, KnowledgeSearchBody
from pawabase_server.routes.platform.agents import TextDocument

STAND_IN = {"example": "This is an example request body"}

#: Routes that validate the body with a model inside the handler.
MODELS: dict[str, type[BaseModel]] = {
    "POST /ai/v1/agents/{name}/runs": AgentRunBody,
    "POST /ai/v1/agent-runs/{run_id}/decide": AgentDecideBody,
    "POST /ai/v1/knowledge/{name}/search": KnowledgeSearchBody,
    "POST /ai/v1/knowledge/{name}/documents": TextDocument,
    "POST /platform/v1/envs/{env}/knowledge-bases/{name}/documents": TextDocument,
}

#: Routes that take a file as the raw body (or, where noted by the handler, a multipart ``file``).
BINARY = {
    "PUT /storage/v1/object/{bucket}/{key}": "The file's bytes. Set `Content-Type` to the file's type.",
    "PUT /platform/v1/envs/{env}/buckets/{bucket}/object": "The file's bytes, or a multipart form with the file in `file`. The object key is the `key` query parameter.",
    "PUT /auth/v1/user/avatar": "The picture's bytes (PNG, JPEG, WebP or GIF). Set `Content-Type` to the image type.",
    "PUT /platform/v1/envs/{env}/auth/users/{user_id}/avatar": "The picture's bytes (PNG, JPEG, WebP or GIF). Set `Content-Type` to the image type.",
    "PUT /admin/v1/envs/{env}/users/{user_id}/avatar": "The picture's bytes (PNG, JPEG, WebP or GIF). Set `Content-Type` to the image type.",
}

BUNDLE = {
    "description": "The blueprint zip, base64-encoded in `bundle`. The same fields can be sent as a multipart form (`file`, `variables`, `environments`), or the zip alone as an `application/zip` body.",
    "fields": {
        "bundle": "The blueprint zip, base64-encoded.",
        "variables": "Values for the blueprint's variables, as `{NAME: value}`. They never travel in the address.",
        "environments": "Names of the environments to create and install into.",
    },
}
RECORD = {"title": "Algebra", "enrolled": 0, "teacher_id": ULID}

#: Routes that read JSON without a model: an example and what each field means.  ``fields`` empty means free-form JSON.
JSON: dict[str, dict[str, Any]] = {
    "POST /ai/v1/chat/completions": {
        "description": "An OpenAI-compatible chat request. Settings other than these are passed to the provider as they are.",
        "example": {
            "model": "assistant",
            "messages": [
                {"role": "system", "content": "You answer in one sentence."},
                {"role": "user", "content": "What is a webhook?"},
            ],
            "temperature": 0.2,
            "max_tokens": 200,
        },
        "fields": {
            "model": "The alias of a chat model added to this environment.",
            "messages": "The conversation so far, oldest first, as `{role, content}` with role `system`, `user` or `assistant`.",
            "temperature": "How varied the answer is, from 0 (most predictable) to 2. Overrides the model's saved setting.",
            "max_tokens": "The longest answer to generate, in tokens.",
            "stream": "When `true`, the answer arrives as server-sent events in OpenAI's `chat.completion.chunk` shape.",
        },
        "required": ["model", "messages"],
    },
    "POST /ai/v1/embeddings": {
        "description": "An OpenAI-compatible embeddings request.",
        "example": {"model": "embed", "input": ["Shipping takes three days.", "Returns are free."]},
        "fields": {
            "model": "The alias of an embedding model added to this environment.",
            "input": "The text to turn into a vector, or a list of texts.",
        },
        "required": ["model", "input"],
    },
    "POST /auth/v1/anonymous": {
        "description": "Optional. Only needed when bot protection is on for guest sign-in; the pass can go in the `x-captcha-token` header instead.",
        "example": {"captcha_token": "pass_7d1f0c9b2a4e4c5f9d3e"},
        "fields": {"captcha_token": "The pass from the bot protection widget."},
    },
    "POST /flows/v1/{name}": {
        "description": "Any JSON. The flow receives it as `input`.",
        "example": {"order_id": ULID, "note": "Leave at the front desk."},
    },
    "POST /hooks/v1/{env}/{slug}": {
        "description": "Whatever the sending service posts. It is checked against the hook's signature header, then passed to its flow as it is.",
        "example": {
            "event": "payment.succeeded",
            "data": {"reference": "ord_1042", "amount": 2500},
        },
    },
    "POST /auth/v1/captcha/siteverify": {
        "description": "JSON, or a form body as Turnstile's and reCAPTCHA's server libraries send it. Call it from your server with a secret API key.",
        "example": {
            "response": "pass_7d1f0c9b2a4e4c5f9d3e",
            "remoteip": "192.0.2.1",
            "action": "signup",
        },
        "fields": {
            "response": "The pass the widget gave the browser. `token` is accepted too.",
            "remoteip": "The visitor's IP address, to check it is the one the pass was made for.",
            "action": "The action the pass must have been made for, such as `signup`.",
        },
        "required": ["response"],
    },
    "POST /platform/v1/envs/{env}/resources/{name}/records": {
        "description": "The new record's fields, by name. Fields left out take their default.",
        "example": RECORD,
    },
    "PATCH /platform/v1/envs/{env}/resources/{name}/records/{record_id}": {
        "description": "Only the fields to change, by name.",
        "example": {"enrolled": 31},
    },
    "POST /platform/v1/envs/{env}/knowledge-bases/{name}/sync": {
        "description": "The Notion connection to read pages from.",
        "example": {"connection": "notion"},
        "fields": {"connection": "The name of a Notion connection in this environment."},
        "required": ["connection"],
    },
    "POST /platform/v1/blueprints/plan": {
        **BUNDLE,
        "example": {"bundle": "UEsDBBQAAAAIA…", "variables": {"SUPPORT_EMAIL": "help@example.com"}},
    },
    "POST /platform/v1/blueprints/install": {
        **BUNDLE,
        "example": {
            "bundle": "UEsDBBQAAAAIA…",
            "variables": {"SUPPORT_EMAIL": "help@example.com"},
            "environments": ["staging"],
        },
    },
    "POST /platform/v1/envs/{env}/blueprint/install": {
        **BUNDLE,
        "example": {"bundle": "UEsDBBQAAAAIA…", "variables": {"SUPPORT_EMAIL": "help@example.com"}},
    },
}


def is_stand_in(operation: dict[str, Any]) -> bool:
    content = (operation.get("requestBody") or {}).get("content") or {}
    schema = (content.get("application/json") or {}).get("schema") or {}
    return len(content) == 1 and schema.get("example") == STAND_IN and not schema.get("properties")


def _json_type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    return {float: "number", str: "string", list: "array", dict: "object"}.get(
        type(value), "string"
    )


def fix_body(route: str, operation: dict[str, Any]) -> None:
    """Replace Sillo's stand-in body on *operation* with the one its handler reads, or remove it."""
    if not is_stand_in(operation):
        return
    if route in MODELS:
        schema = MODELS[route].model_json_schema()
        operation["requestBody"] = {
            "required": True,
            "content": {"application/json": {"schema": schema}},
        }
    elif route in BINARY:
        operation["requestBody"] = {
            "required": True,
            "description": BINARY[route],
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
        }
    elif route in JSON:
        entry = JSON[route]
        fields = entry.get("fields") or {}
        example = entry["example"]
        schema: dict[str, Any] = {"type": "object", "description": entry["description"]}
        if fields:
            schema["properties"] = {
                name: {"type": _json_type(example.get(name, "")), "description": text}
                for name, text in fields.items()
            }
            if entry.get("required"):
                schema["required"] = entry["required"]
        else:
            schema["additionalProperties"] = True
        operation["requestBody"] = {
            "required": bool(entry.get("required")) or not fields,
            "content": {
                "application/json": {
                    "schema": schema,
                    "examples": {"typical": {"summary": "A typical request", "value": example}},
                }
            },
        }
    else:
        operation.pop("requestBody", None)
