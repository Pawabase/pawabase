"""The server-wide API Explorer contract."""

from __future__ import annotations

import json

from pawabase_server.app import create_app
from pawabase_server.settings import Settings


def test_every_documented_operation_has_models_errors_and_description(tmp_path):
    app = create_app(
        Settings(
            _env_file=None,
            app_env="testing",
            database_url=f"sqlite://{tmp_path}/platform.db",
            db_generate_schemas=True,
        )
    )
    document = json.loads(app.build_openapi())
    operations = [
        operation
        for item in document["paths"].values()
        for method, operation in item.items()
        if method in {"get", "post", "put", "patch", "delete", "head", "options"}
    ]

    assert operations
    assert "/internal/v1/realtime/summary" in document["paths"]
    for operation in operations:
        assert operation["description"]
        assert any(200 <= int(status) < 300 for status in operation["responses"])
        assert {"400", "401", "403", "404", "409", "422", "429", "500"} <= set(
            operation["responses"]
        )
        if "requestBody" in operation:
            schema = operation["requestBody"]["content"]["application/json"]["schema"]
            assert schema.get("example") != {"example": "This is an example request body"}
