"""The OpenAPI document of one environment, complete."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from pawabase_server.apidocs.data_plane import document_data_plane
from pawabase_server.compiler.openapi_scope import add_apikey_security

if TYPE_CHECKING:
    from sillo import SilloApp

    from pawabase_server.environments.state import EnvironmentState


def environment_document(
    compiled: SilloApp, state: EnvironmentState, prefix: str
) -> dict[str, Any]:
    """Sillo's document for *compiled* with the API key scheme, examples and every possible response added."""
    spec = json.loads(compiled.build_openapi(prefix))
    return document_data_plane(add_apikey_security(spec), state)
