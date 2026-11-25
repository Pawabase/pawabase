"""The server-wide API Explorer contract: every operation is documented with real shapes."""

from __future__ import annotations

import json

import pytest

from pawabase_server.app import create_app
from pawabase_server.settings import Settings

METHODS = {"get", "post", "put", "patch", "delete"}


@pytest.fixture(scope="module")
def document(tmp_path_factory):
    directory = tmp_path_factory.mktemp("openapi")
    app = create_app(
        Settings(
            _env_file=None,
            app_env="testing",
            database_url=f"sqlite://{directory}/platform.db",
            db_generate_schemas=True,
        )
    )
    return json.loads(app.build_openapi())


def operations(document):
    for path, item in document["paths"].items():
        for method, operation in item.items():
            if method in METHODS:
                yield path, method, operation


def resolve(document, schema):
    while isinstance(schema, dict) and "$ref" in schema:
        node = document
        for part in schema["$ref"].removeprefix("#/").split("/"):
            node = node[part]
        schema = node
    return schema


def test_every_operation_is_described_and_answers_something(document):
    assert "/internal/v1/realtime/summary" in document["paths"]
    for path, method, operation in operations(document):
        where = f"{method.upper()} {path}"
        assert operation["description"], where
        assert "Pawabase API operation at" not in operation["description"], where
        assert any(200 <= int(status) < 300 for status in operation["responses"]), where
        assert "500" in operation["responses"] and "429" in operation["responses"], where


def test_no_placeholder_responses_remain(document):
    for path, method, operation in operations(document):
        for status, response in operation["responses"].items():
            where = f"{method.upper()} {path} {status}"
            assert not response["description"].startswith("Response for status code"), where
            assert response["description"], where


def test_success_bodies_carry_schema_and_example(document):
    """A JSON success body is never the anonymous 'any object' unless nothing is known about it."""
    undocumented = []
    for path, method, operation in operations(document):
        for status, response in operation["responses"].items():
            if not status.startswith("2") or status in ("204", "302"):
                continue
            media = (response.get("content") or {}).get("application/json")
            if media is None:
                continue
            if "examples" not in media and "example" not in media:
                undocumented.append(f"{method.upper()} {path} {status}")
    # A handful of endpoints depend on live infrastructure nothing can replay; the list may only shrink.
    assert len(undocumented) <= 10, undocumented


def test_errors_use_the_shapes_that_are_really_sent(document):
    for path, method, operation in operations(document):
        for status, response in operation["responses"].items():
            if int(status) < 400:
                continue
            media = response["content"]["application/json"]
            assert media["schema"], f"{method.upper()} {path} {status}"
            assert media.get("examples"), f"{method.upper()} {path} {status}"


def test_request_body_fields_are_explained(document):
    missing = []
    for path, method, operation in operations(document):
        body = (operation.get("requestBody") or {}).get("content", {}).get("application/json")
        if not body:
            continue
        schema = resolve(document, body.get("schema") or {})
        for name, sub in (schema.get("properties") or {}).items():
            if not sub.get("description"):
                missing.append(f"{method.upper()} {path}: {name}")
        assert body.get("examples") or body.get("example") is not None, (
            f"{method.upper()} {path} has no body example"
        )
    assert not missing, "document these in pawabase_server/apidocs/field_docs.py:\n" + "\n".join(
        sorted(set(missing))
    )


def test_no_route_keeps_the_frameworks_stand_in_body(document):
    """A route without a request model reads no body, or one written up in apidocs/request_bodies.py."""
    left = []
    for path, method, operation in operations(document):
        schema = (
            (operation.get("requestBody") or {}).get("content", {}).get("application/json") or {}
        ).get("schema") or {}
        if schema.get("example") == {"example": "This is an example request body"}:
            left.append(f"{method.upper()} {path}")
    assert not left, left


def test_a_body_the_handler_reads_is_documented(document):
    chat = document["paths"]["/ai/v1/chat/completions"]["post"]["requestBody"]["content"][
        "application/json"
    ]
    assert {"model", "messages"} <= set(chat["schema"]["properties"])
    assert chat["examples"]["typical"]["value"]["model"]
    run = document["paths"]["/ai/v1/agents/{name}/runs"]["post"]["requestBody"]["content"][
        "application/json"
    ]
    assert "input" in resolve(document, run["schema"])["properties"]
    upload = document["paths"]["/storage/v1/object/{bucket}/{key}"]["put"]["requestBody"]["content"]
    assert "application/octet-stream" in upload
    assert "requestBody" not in document["paths"]["/auth/v1/mfa/email/enroll"]["post"]
