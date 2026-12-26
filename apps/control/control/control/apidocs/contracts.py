"""Apply the generated response contracts to the server's OpenAPI document.

``contracts.json`` (built by ``scripts/build_api_contracts.py``) holds, per operation, the success bodies observed or read from source, and
every error a handler can raise.  This module turns them into complete OpenAPI response objects, with schemas and examples, and adds the
responses every operation shares (401, 403, 404, 422, 429, 500) when the contract does not already say more.
"""

from __future__ import annotations

import copy
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from control.control.apidocs import errors as err
from control.control.apidocs.examples import example_for
from control.control.apidocs.field_docs import describe_schema
from control.control.apidocs.request_bodies import fix_body

CONTRACTS = Path(__file__).with_name("contracts.json")
METHODS = ("get", "post", "put", "patch", "delete")
STATUS_TEXT = {
    200: "Success.",
    201: "Created. The body is the new object.",
    202: "Accepted. The work continues in the background.",
    204: "Success. There is no response body.",
    302: "Redirect. Follow the `Location` header.",
}
ERROR_TEXT = {
    400: "The request is invalid.",
    401: "Authentication is required or the credentials are not valid.",
    403: "The caller is authenticated but may not do this.",
    404: "The thing the request refers to does not exist.",
    405: "That method is not supported on this path.",
    409: "The request conflicts with the current state.",
    410: "The thing existed but is gone.",
    413: "The request body is too large.",
    422: "The request failed validation.",
    423: "The account is locked.",
    429: "Too many requests. Wait before retrying.",
    500: "Something failed on the server.",
    501: "This is not supported by this installation.",
    502: "An upstream service failed.",
    503: "A dependency of this request is unavailable. Retry shortly.",
}
SCHEMAS = {
    "string": err.ERROR_STRING,
    "envelope": err.ERROR_ENVELOPE,
    "validation": err.VALIDATION_ARRAY,
    "detail": err.DETAIL_STRING,
}


@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    try:
        return json.loads(CONTRACTS.read_text())
    except FileNotFoundError:
        return {}


def _media(
    schema: dict[str, Any] | None, example: Any, summary: str = "A typical response"
) -> dict[str, Any]:
    media: dict[str, Any] = {
        "schema": schema if schema else {"type": "object", "additionalProperties": True}
    }
    if example is not None:
        media["examples"] = {"typical": {"summary": summary, "value": example}}
    return media


def _success(status: str, entry: dict[str, Any], method: str) -> dict[str, Any]:
    code = int(status)
    response: dict[str, Any] = {"description": STATUS_TEXT.get(code, "Success.")}
    if code == 302:
        response["headers"] = {
            "Location": {"description": "Where to go next.", "schema": {"type": "string"}}
        }
    if code in (204, 302):
        return response
    kind = entry.get("media", "application/json")
    if "json" not in kind:
        binary = not kind.startswith("text/") and "javascript" not in kind
        response["content"] = {
            kind: {"schema": {"type": "string", **({"format": "binary"} if binary else {})}}
        }
        return response
    schema, example = entry.get("schema"), entry.get("example")
    if example is None and schema and schema.get("properties"):
        # Nothing has called it yet: the shape read from the handler, filled with realistic values.
        response["content"] = {
            kind: _media(schema, example_for({}, schema), "The shape of the response")
        }
        return response
    response["content"] = {kind: _media(schema, example)}
    return response


DEFAULT_MESSAGES = {
    400: "the request is not valid",
    401: "Authentication required",
    403: "you may not do this",
    404: "Not found",
    409: "already exists",
    410: "this is no longer available",
    413: "the request body is too large",
    422: "the value is not valid",
    423: "the account is locked",
    429: "too many requests; try again later",
    500: "Something went wrong on our side.",
    501: "not available on this installation",
    502: "the upstream service failed",
    503: "temporarily unavailable; try again shortly",
}


def _error(status: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    code = int(status)
    kinds = []
    for item in items:
        if item["kind"] not in kinds:
            kinds.append(item["kind"])
    schemas = [SCHEMAS.get(kind, err.ERROR_ENVELOPE) for kind in kinds]
    schema = schemas[0] if len(schemas) == 1 else {"oneOf": schemas}
    examples: dict[str, Any] = {}
    for index, item in enumerate(items):
        if item["value"] is None:
            continue
        value = item["value"]
        label = (
            value
            if isinstance(value, str)
            else (value.get("message") if isinstance(value, dict) else None)
        )
        key = (
            re.sub(r"[^a-z0-9]+", "_", str(label or f"example_{index}").lower()).strip("_")[:48]
            or f"example_{index}"
        )
        examples[key if key not in examples else f"{key}_{index}"] = {
            "summary": str(label or ERROR_TEXT.get(code, "Error"))[:120],
            "value": value,
        }
    if not examples:
        message = DEFAULT_MESSAGES.get(code, "error")
        examples["example"] = {"summary": ERROR_TEXT.get(code, "Error"), "value": message}
    media: dict[str, Any] = {"schema": schema, "examples": examples}
    return {"description": ERROR_TEXT.get(code, "Error."), "content": {"application/json": media}}


def _has_security(operation: dict[str, Any], document: dict[str, Any]) -> bool:
    security = operation.get("security", document.get("security"))
    return bool(security) and security != [{}]


def _defaults(
    path: str, method: str, operation: dict[str, Any], document: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    secured = _has_security(operation, document)
    if secured:
        result["401"] = err.unauthenticated(gateway=False)
        result["403"] = err.forbidden(
            "This action needs a secret API key or a Studio session.", gateway=False
        )
    if "{" in path and method != "post":
        result["404"] = err.not_found("no such record")
    if operation.get("requestBody"):
        result["422"] = err.validation()
    elif any(p.get("in") == "query" for p in operation.get("parameters", [])):
        result["422"] = err.validation(query=True)
    result["429"] = err.rate_limited()
    result["500"] = err.server_error()
    return result


def _replaceable(response: dict[str, Any]) -> bool:
    schema = (response.get("content") or {}).get("application/json", {}).get("schema") or {}
    return not schema or schema.get("title") == "JsonObject"


def _request_example(
    operation: dict[str, Any], document: dict[str, Any], contract: dict[str, Any]
) -> None:
    request = operation.get("requestBody")
    media = (request or {}).get("content", {}).get("application/json")
    if not media or media.get("examples"):
        return  # nothing to show, or written by hand (request_bodies)
    schema = media.get("schema") or {}
    observed = contract.get("request_example")
    has_fields = (
        bool(example_for(document, schema, required_only=False))
        if schema.get("properties") or schema.get("$ref")
        else False
    )
    value = example_for(document, schema) if has_fields else observed
    if observed is not None and not has_fields:
        value = observed
    if value is None:
        value = {}
    media["examples"] = {"typical": {"summary": "A typical request", "value": value}}
    if observed is not None and has_fields and observed != value:
        media["examples"]["observed"] = {"summary": "As the API was exercised", "value": observed}
    media.pop("example", None)


AREAS = (
    (
        "/platform/",
        "Management endpoint; needs a secret API key. A publishable key is refused.",
    ),
    (
        "/admin/",
        "User administration; needs a secret API key. Acts on every user of the environment.",
    ),
    (
        "/auth/",
        "End-user authentication. Send the API key in the `apikey` header; user endpoints also need `Authorization: Bearer`.",
    ),
    ("/storage/", "File storage. Object access follows the bucket's policies."),
    ("/realtime/", "Realtime. Channel access follows the channel's rules."),
    ("/functions/", "Functions. Calling one follows who it is open to; managing them needs a secret API key."),
    (
        "/hooks/",
        "Inbound webhook. Callers authenticate with the configured signature, not an API key.",
    ),
    (
        "/internal/",
        "Internal endpoint between Pawabase services. Needs a service token.",
    ),
)


def describe_operation(
    path: str, method: str, operation: dict[str, Any], contract: dict[str, Any]
) -> str:
    """A description for an operation whose handler has no docstring."""
    summary = (operation.get("summary") or "").rstrip(".")
    parts = [f"{summary}." if summary else ""]
    area = next((text for prefix, text in AREAS if path.startswith(prefix)), "")
    if area:
        parts.append(area)
    statuses = [int(status) for status in (contract.get("responses") or {})]
    if 302 in statuses:
        parts.append("Answers with a redirect.")
    return " ".join(part for part in parts if part)


def _describe_components(document: dict[str, Any]) -> None:
    for name, schema in (document.get("components", {}).get("schemas") or {}).items():
        if isinstance(schema, dict):
            describe_schema(schema, name)


def apply_contracts(document: dict[str, Any]) -> dict[str, Any]:
    # The schemas are JSON Schema (3.1): "examples" lists, type lists, "const".  Sillo labels the document 3.0.0.
    document["openapi"] = "3.1.0"
    _describe_components(document)
    contracts = load()
    if not contracts:
        return document
    for path, item in (document.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for method in (*METHODS, "head"):
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            route = f"{(method if method != 'head' else 'get').upper()} {path}"
            fix_body(route, operation)
            # Field descriptions don't depend on recorded traffic: a route added since the contracts were last built still explains its body.
            request_schema = (
                ((operation.get("requestBody") or {}).get("content") or {})
                .get("application/json", {})
                .get("schema")
            )
            if isinstance(request_schema, dict) and "$ref" not in request_schema:
                describe_schema(request_schema, request_schema.get("title"))
            contract = contracts.get(route)
            if not contract:
                if method != "head":
                    _request_example(operation, document, {})
                continue
            responses = dict(operation.get("responses") or {})
            documented: dict[str, Any] = {}
            for status, entry in (contract.get("responses") or {}).items():
                existing = responses.get(status)
                if existing is not None and not _replaceable(existing):
                    documented[status] = existing
                else:
                    documented[status] = _success(status, entry, method)
            if not any(status.startswith("2") for status in documented):
                documented["200"] = _success("200", {}, method)
            for status, items in (contract.get("errors") or {}).items():
                documented[status] = _error(status, items)
            for status, response in _defaults(path, method, operation, document).items():
                documented.setdefault(status, response)
            for status, response in responses.items():
                # Keep responses a route declared itself; drop the placeholder every operation was given.
                if status not in documented and not response.get("description", "").startswith(
                    "Response for status code"
                ):
                    documented[status] = response
            if method == "head":
                documented = {
                    status: {"description": "Same as the GET, without a body."}
                    if status.startswith("2")
                    else response
                    for status, response in documented.items()
                }
            operation["responses"] = dict(sorted(documented.items()))
            if str(operation.get("description", "")).startswith("Pawabase API operation at"):
                operation["description"] = describe_operation(path, method, operation, contract)
            if method != "head":
                _request_example(operation, document, contract)
    return document


def install(app: Any) -> None:
    """Make every OpenAPI document the application builds carry the contracts."""
    original = app.openapi.get_openapi

    def documented(*args: Any, **kwargs: Any) -> Any:
        return apply_contracts(copy.deepcopy(original(*args, **kwargs)))

    app.openapi.get_openapi = documented
