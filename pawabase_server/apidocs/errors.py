"""The error bodies Pawabase really sends, and the response entries that document them.

Four shapes reach a caller, depending on who refused the request:

* **Gateway envelope** ``{"error": code, "message": ...}``: the gateway (bad key, firewall, quota, rate limit) and the data plane's own
  failures (unknown filter field, unique violation, a flow's ``error.raise``).
* **Bare string**: a framework ``HTTPException`` (``"Not found"``, ``"Authentication required"``).
* **Validation array**: a request body that failed validation (422), one entry per field.
* **Query validation** ``{"detail": [...]}``: a bad query parameter (422) and framework-level refusals such as 405.

Each helper returns an OpenAPI response object with a schema and named examples, ready to drop into ``responses``.
"""

from __future__ import annotations

from typing import Any

#: The ``error`` codes of the envelope, with what each means to a caller.
GATEWAY_CODES: dict[str, str] = {
    "missing_api_key": "No API key was sent. Send it in the `apikey` header.",
    "invalid_api_key": "The API key is unknown, revoked, expired or malformed.",
    "key_service_unavailable": "Keys could not be checked just now. Retry shortly.",
    "origin_not_allowed": "The key does not allow requests from this browser origin.",
    "host_environment_mismatch": "The key belongs to a different environment than this address serves.",
    "firewall_blocked": "A firewall rule blocked the request.",
    "ip_banned": "The caller's address is temporarily blocked.",
    "firewall_rate_limited": "A firewall rate rule was exceeded.",
    "rate_limit_exceeded": "The key or route rate limit was exceeded. Wait `retry_after` seconds.",
    "request_quota_exceeded": "The plan's request quota is used up.",
    "bandwidth_quota_exceeded": "The plan's monthly bandwidth is used up.",
    "bad_request": "The request is well formed but cannot be served (unknown field in `sort`/`filter`/`select`, bad SQL).",
    "unique_violation": "A value that must be unique already exists.",
    "constraint_violation": "The database refused the change because it breaks a constraint.",
    "database_unavailable": "The environment's database could not be reached.",
    "payload_too_large": "The request body is larger than the plan allows.",
    "method_not_allowed": "That method is not allowed on this path.",
    "internal_error": "Something went wrong on the server. Quote `request_id` to support.",
    "not_found": "Nothing is served at that address.",
}

ERROR_ENVELOPE: dict[str, Any] = {
    "type": "object",
    "title": "ErrorEnvelope",
    "description": "The JSON error body sent by the gateway and the data plane.",
    "required": ["error"],
    "properties": {
        "error": {
            "type": "string",
            "description": "A stable, machine-readable code to branch on.",
            "examples": ["invalid_api_key"],
        },
        "message": {"type": "string", "description": "What went wrong, for a person."},
        "request_id": {
            "type": "string",
            "description": "Quote this when contacting support. Also sent as the `x-request-id` header.",
        },
        "details": {
            "description": "Anything structured that helps: the offending columns, the limit that was hit.",
        },
        "hint": {"type": "string", "description": "What to try next."},
        "retry_after": {
            "type": "integer",
            "description": "Seconds to wait before retrying (429 and 503).",
        },
    },
    "additionalProperties": True,
}

ERROR_STRING: dict[str, Any] = {
    "type": "string",
    "title": "ErrorMessage",
    "description": "A plain-text message. The body is the JSON string itself, not an object.",
}

VALIDATION_ARRAY: dict[str, Any] = {
    "type": "array",
    "title": "ValidationErrors",
    "description": "One entry per invalid field of the request body.",
    "items": {
        "type": "object",
        "required": ["type", "loc", "msg"],
        "properties": {
            "type": {
                "type": "string",
                "description": "The failure kind, such as `missing` or `string_type`.",
            },
            "loc": {
                "type": "array",
                "items": {"oneOf": [{"type": "string"}, {"type": "integer"}]},
                "description": "Path to the offending field.",
            },
            "msg": {"type": "string", "description": "A readable explanation."},
            "input": {"description": "The value that failed."},
            "url": {
                "type": "string",
                "description": "Link to the validation rule's documentation.",
            },
        },
    },
}

QUERY_VALIDATION: dict[str, Any] = {
    "type": "object",
    "title": "QueryValidationError",
    "required": ["detail"],
    "properties": {"detail": VALIDATION_ARRAY},
    "description": "A query parameter failed validation.",
}

DETAIL_STRING: dict[str, Any] = {
    "type": "object",
    "title": "Detail",
    "required": ["detail"],
    "properties": {"detail": {"type": "string"}},
}


def _response(description: str, schema: dict[str, Any], examples: dict[str, Any]) -> dict[str, Any]:
    return {
        "description": description,
        "content": {
            "application/json": {
                "schema": schema,
                "examples": {
                    name: {"summary": summary, "value": value}
                    for name, (summary, value) in examples.items()
                },
            }
        },
    }


def envelope(code: str, message: str | None = None, **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"error": code, "message": message or GATEWAY_CODES.get(code, "")}
    body.update(extra)
    return body


# ── ready-made entries ─────────────────────────────────────────────────────


def unauthenticated(
    *, gateway: bool = True, string: str | None = "Authentication required"
) -> dict[str, Any]:
    """401: no or bad credentials."""
    if gateway:
        return _response(
            "Authentication failed. The gateway sends an error envelope when the API key is missing or invalid.",
            ERROR_ENVELOPE,
            {
                "missing_api_key": (
                    "No API key",
                    envelope("missing_api_key", "Send a valid API key in the apikey header."),
                ),
                "invalid_api_key": (
                    "Unknown or revoked key",
                    envelope("invalid_api_key", "invalid API key"),
                ),
            },
        )
    return _response(
        "Authentication failed: no signed-in user, or the access token is invalid or expired.",
        ERROR_STRING,
        {"unauthenticated": ("No valid credentials", string or "Authentication required")},
    )


def forbidden(
    message: str = "You do not have permission to do this.", *, gateway: bool = True
) -> dict[str, Any]:
    """403: authenticated, but not allowed."""
    examples: dict[str, Any] = {"denied": ("Refused by a policy or role", message)}
    schema: dict[str, Any] = ERROR_STRING
    if gateway:
        schema = {"oneOf": [ERROR_STRING, ERROR_ENVELOPE]}
        examples["scope"] = (
            "Key lacks a scope or route",
            envelope("forbidden", "This API key is not allowed for this request."),
        )
    return _response(
        "The caller is known but may not do this: a policy refused it, or the API key lacks the scope.",
        schema,
        examples,
    )


def not_found(message: str = "Not found") -> dict[str, Any]:
    return _response(
        "The record or resource does not exist, or the caller may not see it.",
        ERROR_STRING,
        {"missing": ("Nothing there", message)},
    )


def conflict(message: str, *, unique: bool = False) -> dict[str, Any]:
    if unique:
        return _response(
            "A unique value already exists.",
            ERROR_ENVELOPE,
            {
                "unique_violation": (
                    "Duplicate value",
                    envelope(
                        "unique_violation",
                        "A record with the same code already exists.",
                        request_id="d72b109a-6878-4a64-a64e-3768dd92ee35",
                        details={"columns": ["code"]},
                    ),
                )
            },
        )
    return _response(
        "The request conflicts with the current state.",
        ERROR_STRING,
        {"conflict": ("Conflict", message)},
    )


def bad_request(message: str, *, envelope_body: bool = False) -> dict[str, Any]:
    if envelope_body:
        return _response(
            "The request is well formed but cannot be served.",
            {"oneOf": [ERROR_ENVELOPE, ERROR_STRING]},
            {"bad_request": ("Bad request", envelope("bad_request", message))},
        )
    return _response(
        "The request is invalid.", ERROR_STRING, {"bad_request": ("Bad request", message)}
    )


def validation(
    *, query: bool = False, loc: str = "name", body_example: Any = None
) -> dict[str, Any]:
    item = {
        "type": "missing",
        "loc": [loc],
        "msg": "Field required",
        "input": body_example if body_example is not None else {},
        "url": "https://errors.pydantic.dev/2.13/v/missing",
    }
    if query:
        return _response(
            "A query parameter is out of range or the wrong type.",
            QUERY_VALIDATION,
            {
                "bad_query": (
                    "Query parameter out of range",
                    {
                        "detail": [
                            {
                                "loc": ["query", "per_page"],
                                "msg": "Input should be less than or equal to 200",
                                "type": "less_than_equal",
                                "input": "9999",
                            }
                        ]
                    },
                )
            },
        )
    return _response(
        "The request body failed validation. The body is a bare array with one entry per invalid field.",
        VALIDATION_ARRAY,
        {
            "missing_field": ("A required field is absent", [item]),
            "unknown_field": (
                "A field the schema does not define",
                [
                    {
                        "type": "extra_forbidden",
                        "loc": ["bogus"],
                        "msg": "Extra inputs are not permitted",
                        "input": 1,
                        "url": "https://errors.pydantic.dev/2.13/v/extra_forbidden",
                    }
                ],
            ),
        },
    )


def rate_limited() -> dict[str, Any]:
    return _response(
        "Too many requests. Wait for `retry-after` seconds before trying again.",
        ERROR_ENVELOPE,
        {
            "rate_limit_exceeded": (
                "Rate limit hit",
                envelope(
                    "rate_limit_exceeded", "Too many requests. Retry in 12 seconds.", retry_after=12
                ),
            ),
            "request_quota_exceeded": (
                "Plan quota used up",
                envelope(
                    "request_quota_exceeded", "This project's request quota has been reached."
                ),
            ),
        },
    ) | {
        "headers": {
            "Retry-After": {"description": "Seconds to wait.", "schema": {"type": "integer"}}
        }
    }


def server_error() -> dict[str, Any]:
    return _response(
        "Something failed on the server. The body carries a `request_id` to quote to support.",
        ERROR_ENVELOPE,
        {
            "internal_error": (
                "Unexpected failure",
                envelope(
                    "internal_error",
                    "Something went wrong on our side.",
                    request_id="07d5f941-760e-46a7-978c-b076906bf9cd",
                ),
            )
        },
    )


def unavailable(
    message: str = "The environment's database could not be reached.",
) -> dict[str, Any]:
    return _response(
        "A dependency of this request is unavailable. Retry shortly.",
        ERROR_ENVELOPE,
        {"unavailable": ("Dependency down", envelope("database_unavailable", message))},
    )


def method_not_allowed() -> dict[str, Any]:
    return _response(
        "That method is not supported on this path. See the `Allow` header.",
        DETAIL_STRING,
        {"method": ("Wrong method", {"detail": "Method Not Allowed"})},
    )
