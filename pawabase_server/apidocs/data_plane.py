"""Complete documentation for an environment's compiled API (tables, custom routes, Python routes).

Sillo already emits request and response schemas from the definitions.  What it cannot know is how the API behaves around them, so this
adds it to the OpenAPI document after it is built:

* **Examples** for every request body and success response, derived from the table's own fields.
* **Every response a caller can receive** (400, 401, 403, 404, 409, 422, 429, 500, 503) with the body shape that is *actually sent*.
* **Query parameters**: one ``filter[column]`` per field, with the operators, and examples for ``sort``, ``select`` and ``expand``.
* **Custom routes**: the success and error responses a route's flow can produce, read from its ``response.return`` and ``error.raise``
  steps, with body shapes traced back to the tables the flow reads.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from pawabase_server.apidocs import errors as err
from pawabase_server.apidocs.examples import DATE, TIMESTAMP, ULID, example_for
from pawabase_server.apidocs.flow_contract import FlowContract, analyse_flow
from pawabase_server.data.store import FILTER_OPERATORS, MAX_PAGE_SIZE

if TYPE_CHECKING:
    from pawabase_server.environments.state import EnvironmentState

REST = re.compile(r"^/rest/v\d+")
OPERATOR_HELP = {
    "eq": "equals (the default)",
    "neq": "does not equal",
    "gt": "greater than",
    "gte": "greater than or equal",
    "lt": "less than",
    "lte": "less than or equal",
    "like": "SQL LIKE pattern (case-sensitive), `%` is the wildcard",
    "ilike": "SQL LIKE pattern, case-insensitive",
    "in": "any of a comma-separated list",
    "nin": "none of a comma-separated list",
    "is": "is `null`, `true` or `false`",
    "isnot": "is not `null`, `true` or `false`",
}
FILTER_HELP = (
    "Only records whose `{column}` matches. A bare value means equals (`filter[{column}]={sample}`); put an operator and a dot "
    "in front to compare (`filter[{column}]=gte.{sample}`). See the operator list in this endpoint's description."
)
FILTER_SECTION = (
    "**Filtering.** `filter[column]=value` keeps records where the column equals the value; `filter[column]=op.value` uses an operator. "
    "Several filters combine with AND. Operators: "
    + "; ".join(f"`{op}` {OPERATOR_HELP[op]}" for op in FILTER_OPERATORS)
    + ".\n\n**Sorting and paging.** `sort=-created_at,name` orders newest first, then by name; `page` and `per_page` (at most "
    + str(MAX_PAGE_SIZE)
    + ") choose the slice. **Shaping.** `select` returns only the named columns; `expand` embeds related records."
)


def _json_content(response: dict[str, Any]) -> dict[str, Any]:
    return response.get("content", {}).get("application/json", {})


def _success_example(document: dict[str, Any], response: dict[str, Any]) -> None:
    """Attach an ``examples`` entry to a success response from its schema."""
    media = _json_content(response)
    if not media or "example" in media or "examples" in media:
        return
    schema = media.get("schema")
    if schema:
        media["example"] = example_for(document, schema)


def _describe_response(response: dict[str, Any], description: str) -> None:
    response["description"] = description


def _operation_for(path_item: dict[str, Any], method: str) -> dict[str, Any] | None:
    operation = path_item.get(method)
    return operation if isinstance(operation, dict) else None


def _record_properties(spec: Any) -> dict[str, dict[str, Any]]:
    """The system columns every record carries, which the generated read schema leaves undescribed."""
    properties: dict[str, dict[str, Any]] = {
        spec.primary_key: {
            "description": "The record's unique id. Assigned by the server; send it in the URL, never in a body.",
            "readOnly": True,
        }
    }
    if getattr(spec, "timestamps", False):
        properties["created_at"] = {
            "type": "string",
            "format": "date-time",
            "readOnly": True,
            "description": "When the record was created (UTC).",
        }
        properties["updated_at"] = {
            "type": "string",
            "format": "date-time",
            "readOnly": True,
            "description": "When the record was last changed (UTC).",
        }
    return properties


def _field_filter_parameters(spec: Any) -> list[dict[str, Any]]:
    parameters = []
    for name, field in list(spec.field_map.items())[:60]:
        kind = field.get("type", "string")
        sample = {
            "integer": "10",
            "number": "9.5",
            "boolean": "true",
            "date": DATE,
            "datetime": TIMESTAMP,
        }.get(kind, "value")
        schema: dict[str, Any] = {"type": "string"}
        if field.get("enum"):
            sample = str(field["enum"][0])
            schema["enum"] = []  # values are free text because of the operator prefix
            schema.pop("enum")
        parameters.append(
            {
                "name": f"filter[{name}]",
                "in": "query",
                "required": False,
                "schema": schema,
                "description": FILTER_HELP.format(column=name, sample=sample)
                + (
                    f" Allowed values: {', '.join(map(str, field['enum']))}."
                    if field.get("enum")
                    else ""
                ),
                "example": sample,
            }
        )
    return parameters


def _set_parameter_docs(operation: dict[str, Any], resource: Any, spec: Any) -> None:
    columns = [name for name in spec.field_map][:3]
    sort_example = f"-{columns[0]}" if columns else "-created_at"
    relations = [relation["name"] for relation in (spec.relations or [])]
    help_text = {
        "page": ("Page number, starting from 1.", 1),
        "per_page": (f"Records per page, 1 to {MAX_PAGE_SIZE}. Default 20.", 20),
        "sort": (
            "Comma-separated columns to order by. Prefix a column with `-` for descending: `sort=-created_at,name`.",
            sort_example,
        ),
        "select": (
            "Comma-separated columns to return, to keep the response small. The id is always included.",
            ",".join(columns[:2]) or "id",
        ),
        "expand": (
            "Comma-separated relations to include inline. "
            + (
                f"This table has: {', '.join(f'`{name}`' for name in relations)}."
                if relations
                else "This table defines no relations."
            ),
            relations[0] if relations else None,
        ),
    }
    for parameter in operation.get("parameters", []):
        if parameter.get("in") != "query" or parameter.get("name") not in help_text:
            continue
        text, example = help_text[parameter["name"]]
        parameter["description"] = text
        if example is not None:
            parameter["example"] = example


def _writable_fields_note(spec: Any) -> str:
    writable = sorted(spec.writable())
    return ", ".join(f"`{name}`" for name in writable) if writable else "none"


def _unique_fields(spec: Any) -> list[str]:
    return [name for name, field in spec.field_map.items() if field.get("unique")]


def _responses_for_table(
    operation: str,
    *,
    name: str,
    spec: Any,
    success: dict[str, Any],
    unique: list[str],
    sample_body: Any,
    first_column: str,
) -> dict[str, Any]:
    """The complete response map for a table operation."""
    result: dict[str, Any] = dict(success)
    if operation == "list":
        result["400"] = err.bad_request("", envelope_body=True)
        result["400"]["description"] = (
            "A `sort`, `select` or `filter[...]` names a column the table does not have, or `expand` names a missing relation."
        )
        result["400"]["content"]["application/json"]["examples"] = {
            "unknown_filter": {
                "summary": "Unknown filter column",
                "value": err.envelope("bad_request", "cannot filter on unknown field 'nope'"),
            },
            "unknown_sort": {
                "summary": "Unknown sort column",
                "value": err.envelope("bad_request", "cannot sort on unknown field 'nope'"),
            },
            "unknown_select": {
                "summary": "Unknown select column",
                "value": err.envelope("bad_request", f"{name} has no field 'nope'"),
            },
            "unknown_expand": {
                "summary": "Unknown relation",
                "value": f"{name} has no relation 'nope'",
            },
        }
    elif operation == "get":
        result["400"] = err.bad_request(f"{name} has no relation 'nope'")
        result["400"]["description"] = (
            "`select` or `expand` names something the table does not have."
        )
    result["401"] = err.unauthenticated()
    forbidden = err.forbidden(
        "policy 'staff_only' refused",
    )
    if operation == "create":
        forbidden["content"]["application/json"]["examples"]["quota"] = {
            "summary": "Plan database allowance used up",
            "value": err.envelope(
                "quota_exceeded",
                "This project's plan allows 500 MB of database storage; it has 512 MB.",
                details={"limit": "max_database_bytes", "allowed": 524288000, "used": 536870912},
                hint="Remove some, or move the project to a larger plan.",
            ),
        }
    result["403"] = forbidden
    if operation in ("get", "update", "delete"):
        result["404"] = err.not_found()
    if operation in ("create", "update"):
        result["409"] = err.conflict("", unique=True)
        result["409"]["description"] = "A value that must be unique already exists" + (
            f" ({', '.join(f'`{field}`' for field in unique)})." if unique else "."
        )
        result["413"] = {
            "description": "The request body is larger than the plan's request size limit.",
            "content": {
                "application/json": {
                    "schema": err.ERROR_ENVELOPE,
                    "examples": {
                        "too_large": {
                            "summary": "Body too large",
                            "value": {"error": "payload_too_large", "limit": 1048576},
                        }
                    },
                }
            },
        }
        result["422"] = err.validation(body_example=sample_body)
    elif operation == "list" or operation == "get":
        result["422"] = err.validation(query=True)
    result["429"] = err.rate_limited()
    result["500"] = err.server_error()
    result["503"] = err.unavailable()
    return dict(sorted(result.items()))


def _document_table(
    spec_doc: dict[str, Any],
    path_item: dict[str, Any],
    resource: Any,
    spec: Any,
    *,
    collection: bool,
) -> None:
    name = resource.name
    methods = ("get", "head", "post") if collection else ("get", "head", "patch", "put", "delete")
    unique = _unique_fields(spec)
    first_column = next(iter(spec.field_map), "id")
    for method in methods:
        operation = _operation_for(path_item, method)
        if operation is None:
            continue
        kind = {
            ("get", True): "list",
            ("head", True): "list",
            ("post", True): "create",
            ("get", False): "get",
            ("head", False): "get",
            ("patch", False): "update",
            ("put", False): "update",
            ("delete", False): "delete",
        }[(method, collection)]
        success: dict[str, Any] = {}
        for status, response in (operation.get("responses") or {}).items():
            if status.startswith("2"):
                success[status] = response
        # Request examples first: minimal valid body for create, one field for update.
        request = operation.get("requestBody")
        sample_body: Any = None
        if request:
            media = request.get("content", {}).get("application/json")
            if media:
                schema = media.get("schema")
                full = example_for(spec_doc, schema, required_only=False)
                minimal = example_for(spec_doc, schema, required_only=True)
                writable = spec.writable()
                full = (
                    {k: v for k, v in (full or {}).items() if k in writable}
                    if isinstance(full, dict)
                    else full
                )
                if kind == "update" and isinstance(full, dict) and full:
                    key = next(iter(full))
                    minimal = {key: full[key]}
                    full = {key: full[key]}
                sample_body = full if kind == "update" else (minimal or full)
                media["examples"] = {
                    "minimal" if kind == "create" else "update": {
                        "summary": "Only the required fields"
                        if kind == "create"
                        else "Change one field; the rest stay as they are",
                        "value": minimal if kind == "create" else full,
                    },
                    **(
                        {"complete": {"summary": "Every writable field", "value": full}}
                        if kind == "create" and full != minimal
                        else {}
                    ),
                }
                media.pop("example", None)
                request["description"] = (
                    f"The fields of the new {name} record. Fields you leave out take their default or `null`. "
                    f"Writable fields: {_writable_fields_note(spec)}. Unknown fields are rejected with 422."
                    if kind == "create"
                    else f"Only the fields to change. Fields you leave out are not touched. Writable fields: {_writable_fields_note(spec)}."
                )
                request["required"] = True
        for response in success.values():
            media = _json_content(response)
            if media and "examples" not in media:
                schema = media.get("schema")
                media["examples"] = {
                    "record": {
                        "summary": "A typical response",
                        "value": example_for(spec_doc, schema) if schema else {},
                    }
                }
                media.pop("example", None)
            if kind == "list":
                _describe_response(
                    response,
                    f"A page of {name}. `data` holds the records; `total` is the number of matching records, or `null` when a per-row policy makes it unknowable.",
                )
            elif kind == "get":
                _describe_response(response, f"The {name} record.")
            elif kind == "create":
                _describe_response(
                    response,
                    "The record that was created, including its generated `id` and timestamps.",
                )
            elif kind == "update":
                _describe_response(response, "The record after the change.")
            elif kind == "delete":
                _describe_response(response, "Deleted. There is no response body.")
        if method == "head":
            for response in success.values():
                response["description"] = (
                    "The same status and headers a GET would return, without a body."
                )
        operation["responses"] = (
            _responses_for_table(
                kind,
                name=name,
                spec=spec,
                success=success,
                unique=unique,
                sample_body=sample_body,
                first_column=first_column,
            )
            if method != "head"
            else {
                **success,
                "401": err.unauthenticated(),
                "403": err.forbidden("policy 'staff_only' refused"),
                "429": err.rate_limited(),
                "500": err.server_error(),
            }
        )
        if kind == "list" and method == "get":
            _set_parameter_docs(operation, resource, spec)
            operation["description"] = "\n\n".join(
                part
                for part in (
                    resource.description or f"Lists the records of the {name} table.",
                    FILTER_SECTION,
                )
                if part
            )
            existing = {param.get("name") for param in operation.get("parameters", [])}
            operation.setdefault("parameters", []).extend(
                param for param in _field_filter_parameters(spec) if param["name"] not in existing
            )
        elif kind == "get":
            _set_parameter_docs(operation, resource, spec)
        for parameter in operation.get("parameters", []):
            if parameter.get("in") == "path" and parameter.get("name") == "id":
                parameter["description"] = f"The {name} record's id."
                parameter["example"] = (
                    ULID
                    if spec.id_type == "ulid"
                    else (1 if spec.id_type == "integer" else "9b2f…")
                )
                parameter["required"] = True


def _enrich_schema(spec_doc: dict[str, Any], resource: Any, spec: Any) -> None:
    """Describe the system columns on the table's read schema."""
    schemas = spec_doc.get("components", {}).get("schemas", {})
    from sillo.helpers.strings import pascal_case

    schema = schemas.get(pascal_case(resource.name))
    if not schema:
        return
    properties = schema.setdefault("properties", {})
    for key, extra in _record_properties(spec).items():
        current = properties.get(key, {})
        if "type" not in current and "anyOf" not in current:
            current = (
                {"type": "string", "format": "date-time"}
                if key.endswith("_at")
                else {"type": "string"}
            )
        properties[key] = {**current, **extra, "title": key}
    if resource.description:
        schema["description"] = resource.description
    for field_name, field in spec.field_map.items():
        sub = properties.get(field_name)
        if sub is not None and field.get("description") and "description" not in sub:
            sub["description"] = field["description"]


# ── custom routes ────────────────────────────────────────────────────────────


def _route_items(state: EnvironmentState) -> dict[tuple[str, str], Any]:
    return {(route.method.upper(), route.path): route for route in state.routes}


def _object_schema(
    properties: dict[str, dict[str, Any]], required: list[str] | None = None
) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        **({"required": required} if required else {}),
    }


def _document_route(
    spec_doc: dict[str, Any],
    operation: dict[str, Any],
    route: Any,
    state: EnvironmentState,
    method: str,
) -> None:
    flow = state.flows.get(route.handler) if route.handler_type == "flow" else None
    contract: FlowContract | None = (
        analyse_flow(flow.definition, state, spec_doc) if flow is not None else None
    )
    responses: dict[str, Any] = dict(operation.get("responses") or {})
    success_status = "200"

    declared = [status for status in responses if status.startswith("2")]
    if declared:
        success_status = declared[0]
    body_schema = None
    if declared:
        body_schema = _json_content(responses[declared[0]]).get("schema")

    successes: list[tuple[str, dict[str, Any] | None, Any, str]] = []
    if contract and contract.successes:
        for ok in contract.successes:
            successes.append((str(ok.status), ok.schema, ok.example, ok.description))
    if not successes:
        successes.append((success_status, body_schema, None, "The flow's result, sent as JSON."))
    for status, schema, example, description in successes:
        entry = responses.get(status, {"description": description})
        entry["description"] = (
            description if not declared or schema is None else entry.get("description", description)
        )
        if schema is not None and not _json_content(entry).get("schema"):
            entry["content"] = {"application/json": {"schema": schema}}
        media = entry.setdefault("content", {"application/json": {}}).setdefault(
            "application/json", {}
        )
        if "schema" not in media:
            media["schema"] = {}
        value = example if example is not None else example_for(spec_doc, media.get("schema"))
        media["examples"] = {"typical": {"summary": "A typical response", "value": value}}
        responses[status] = entry
    # A route that ends without ``response.return`` answers with the flow's output.
    request = operation.get("requestBody")
    if request:
        media = request.get("content", {}).get("application/json")
        if media and "examples" not in media:
            media["examples"] = {
                "typical": {
                    "summary": "A valid request",
                    "value": example_for(spec_doc, media.get("schema")),
                }
            }
            media.pop("example", None)

    responses["401"] = err.unauthenticated()
    forbidden = err.forbidden(f"policy {route.policy or 'authenticated'!r} refused")
    responses["403"] = forbidden
    if contract:
        grouped: dict[int, list[Any]] = {}
        for failure in contract.failures:
            grouped.setdefault(failure.status, []).append(failure)
        for status, failures in grouped.items():
            if status == 401:
                continue
            entry = responses.get(str(status)) or {
                "description": "The flow refused or failed the request.",
                "content": {"application/json": {"schema": err.ERROR_ENVELOPE}},
            }
            media = entry["content"]["application/json"]
            examples = dict(media.get("examples") or {})
            for failure in failures:
                examples[failure.code or f"error_{len(examples)}"] = {
                    "summary": failure.message,
                    "value": err.envelope(failure.code or "error", failure.message),
                }
            media["examples"] = examples
            media["schema"] = err.ERROR_ENVELOPE
            entry["description"] = _failure_description(status)
            responses[str(status)] = entry
    if method in ("post", "put", "patch") and "422" not in responses:
        responses["422"] = err.validation()
    elif method == "get" and any(p.get("in") == "query" for p in operation.get("parameters", [])):
        responses.setdefault("422", err.validation(query=True))
    if "404" not in responses and "{" in route.path:
        responses["404"] = err.not_found("Not found")
    responses["429"] = err.rate_limited()
    responses["500"] = err.server_error()
    operation["responses"] = dict(sorted(responses.items()))

    operation["description"] = _route_description(route, contract)
    if route.policy:
        operation.setdefault("x-policy", route.policy)


def _failure_description(status: int) -> str:
    return {
        400: "The flow rejected the request as invalid.",
        403: "The flow refused the caller.",
        404: "The flow could not find what the request refers to.",
        409: "The request conflicts with the current state.",
        422: "The flow rejected the input.",
    }.get(status, "The flow failed the request.")


def _route_description(route: Any, contract: FlowContract | None) -> str:
    parts = [route.description.strip()] if route.description and route.description.strip() else []
    parts.append(f"Policy: `{route.policy or 'authenticated'}`. Runs the `{route.handler}` flow.")
    if getattr(route, "rate_limit", None):
        limit = route.rate_limit
        if limit.get("limit"):
            parts.append(
                f"Limited to {limit['limit']} requests per {limit.get('window', 60)} seconds per caller."
            )
    if getattr(route, "cache_ttl", 0):
        parts.append(
            f"Successful GET responses are cached for {route.cache_ttl} seconds per caller."
        )
    if contract and contract.notes:
        parts.extend(contract.notes)
    return "\n\n".join(parts)


# ── entry point ──────────────────────────────────────────────────────────────


def document_data_plane(spec_doc: dict[str, Any], state: EnvironmentState) -> dict[str, Any]:
    """Add examples, parameters and every possible response to a compiled environment document."""
    routes = _route_items(state)
    for path, path_item in list((spec_doc.get("paths") or {}).items()):
        if not isinstance(path_item, dict) or not REST.match(path):
            continue
        segments = [part for part in path.split("/") if part]
        local = "/" + "/".join(segments[2:])
        name = segments[2] if len(segments) > 2 else ""
        resource = state.resources.get(name)
        spec = state.specs.get(name) if resource else None
        is_collection = len(segments) == 3
        is_item = len(segments) == 4 and segments[3] == "{id}"
        if resource is not None and spec is not None and (is_collection or is_item):
            _enrich_schema(spec_doc, resource, spec)
            _document_table(spec_doc, path_item, resource, spec, collection=is_collection)
            continue
        for method in ("get", "post", "put", "patch", "delete"):
            operation = _operation_for(path_item, method)
            route = routes.get((method.upper(), local))
            if operation is not None and route is not None:
                _document_route(spec_doc, operation, route, state, method)
            elif operation is not None:
                _document_python_route(spec_doc, operation, method)
    return spec_doc


def _document_python_route(
    spec_doc: dict[str, Any], operation: dict[str, Any], method: str
) -> None:
    """Routes written in Python (``routes.py``): fill what the author left out."""
    responses: dict[str, Any] = dict(operation.get("responses") or {})
    if not any(status.startswith("2") for status in responses):
        responses["200"] = {
            "description": "Successful response.",
            "content": {
                "application/json": {"schema": {"type": "object", "additionalProperties": True}}
            },
        }
    for status, response in responses.items():
        if status.startswith("2"):
            _success_example(spec_doc, response)
    responses.setdefault("401", err.unauthenticated())
    responses.setdefault("403", err.forbidden())
    if method in ("post", "put", "patch"):
        responses.setdefault("422", err.validation())
    responses.setdefault("429", err.rate_limited())
    responses.setdefault("500", err.server_error())
    operation["responses"] = dict(sorted(responses.items()))
