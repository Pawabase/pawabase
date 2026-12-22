"""The OpenAPI document of one environment, complete."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from control.control.apidocs.data_plane import document_data_plane
from control.control.apidocs.scope import add_apikey_security
from control.control.apidocs.state import EnvDocs

if TYPE_CHECKING:
    from sillo import SilloApp


def environment_document(compiled: SilloApp | dict[str, Any], state: EnvDocs, prefix: str) -> dict[str, Any]:
    """The environment's document with the API key scheme, examples and every possible response added."""
    spec = compiled if isinstance(compiled, dict) else json.loads(compiled.build_openapi(prefix))
    return document_data_plane(add_apikey_security(spec), state)
