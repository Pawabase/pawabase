"""Regenerate ``pawabase_server/apidocs/contracts.json``, the response contracts of the hand-written API.

    PAWABASE_TRAFFIC=/path/to/traffic.jsonl python scripts/build_api_contracts.py

Two sources are merged for every operation:

* **Traffic**: JSON lines of real exchanges (``method``, ``path``, ``ctype``, ``req``, ``status``, ``resp``) recorded while the test suite
  and the contract exerciser drive the API.  Bodies are folded into one schema per status; the richest is the example.
* **Source**: what the handler's code says it can raise and return (``pawabase_server.apidocs.source_scan``), which covers statuses no
  test happened to trigger.

The file is checked in and reviewed like any other; ``tests/test_openapi.py`` fails when a route has no contract.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from pawabase_server.apidocs.curated import CURATED
from pawabase_server.apidocs.inference import best_example, clean_example, infer
from pawabase_server.apidocs.source_scan import scan
from pawabase_server.app import create_app
from pawabase_server.openapi import _walk
from pawabase_server.settings import Settings

OUT = Path(__file__).resolve().parent.parent / "pawabase_server" / "apidocs" / "contracts.json"
SKIP_METHODS = {"HEAD", "OPTIONS"}
MAX_ERROR_EXAMPLES = 4


def routes() -> list[tuple[str, str, Any]]:
    directory = tempfile.mkdtemp()
    app = create_app(
        Settings(
            _env_file=None,
            app_env="testing",
            database_url=f"sqlite://{directory}/p.db",
            db_generate_schemas=True,
        )
    )
    found = []
    for path, route in _walk(app.router):
        for method in sorted(route.methods - SKIP_METHODS):
            found.append((method, re.sub(r"\{([^}:]+):[^}]+\}", r"{\1}", path), route))
    return found


def matcher(operations: list[tuple[str, str, Any]]):
    compiled = [
        (
            method,
            path,
            re.compile("^" + re.sub(r"\{[^}/]+\}", "[^/]+", path) + "/?$"),
            path.count("{"),
        )
        for method, path, _ in operations
    ]

    def match(method: str, concrete: str) -> str | None:
        hits = sorted(
            (fixed, path) for m, path, rx, fixed in compiled if m == method and rx.match(concrete)
        )
        # The template with the fewest placeholders is the most specific one.
        return hits[0][1] if hits else None

    return match


def load_traffic(path: Path, match) -> dict[tuple[str, str], list[dict[str, Any]]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for line in path.read_text().splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        template = match(record["method"], record["path"])
        if template:
            grouped[(record["method"], template)].append(record)
    return grouped


def body_of(record: dict[str, Any], field: str, ctype_field: str) -> Any:
    raw = record.get(field) or ""
    if not raw:
        return None
    kind = record.get(ctype_field, "")
    if "json" not in kind and not raw.lstrip().startswith(("{", "[", '"')):
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def error_kind(body: Any) -> str:
    if isinstance(body, str):
        return "string"
    if isinstance(body, list):
        return "validation"
    if isinstance(body, dict) and "detail" in body:
        return "detail"
    return "envelope"


def contract_for(
    method: str, path: str, route: Any, records: list[dict[str, Any]]
) -> dict[str, Any]:
    facts = scan(route.handler)
    responses: dict[str, Any] = {}

    by_status: dict[int, list[Any]] = defaultdict(list)
    for record in records:
        body = body_of(record, "resp", "rtype")
        by_status[record["status"]].append(body)

    success = sorted(status for status in by_status if 200 <= status < 300)
    for status in success:
        samples = [body for body in by_status[status] if body is not None]
        entry: dict[str, Any] = {}
        kinds = {
            str(record.get("rtype") or "").split(";")[0].strip()
            for record in records
            if record["status"] == status
        } - {""}
        if kinds and not any("json" in kind for kind in kinds):
            entry["media"] = sorted(kinds)[0]  # a file, a script or a page: not JSON
            responses[str(status)] = entry
            continue
        if samples:
            entry["schema"] = infer(samples)
            entry["example"] = best_example(samples)
        responses[str(status)] = entry
    if not success:
        status = facts.success_status or 200
        entry = {}
        if status not in (204, 302) and facts.returned:
            entry["schema"] = facts.returned
        responses[str(status)] = entry
    elif facts.success_status and str(facts.success_status) not in responses:
        responses[str(facts.success_status)] = {}

    errors: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for status, bodies in by_status.items():
        if status < 400:
            continue
        for body in bodies:
            if body is None:
                continue
            kind = error_kind(body)
            seen = errors[str(status)]
            cleaned = clean_example(body)
            if (
                not any(item["value"] == cleaned for item in seen)
                and len(seen) < MAX_ERROR_EXAMPLES
            ):
                seen.append({"kind": kind, "value": cleaned})
    for raised in facts.raises:
        seen = errors[str(raised.status)]
        if (
            raised.message
            and not any(item["value"] == raised.message for item in seen)
            and len(seen) < MAX_ERROR_EXAMPLES + 3
        ):
            seen.append({"kind": "string", "value": raised.message})
        elif not raised.message and not seen:
            seen.append({"kind": "string", "value": None})
    contract: dict[str, Any] = {"responses": responses}
    if errors:
        contract["errors"] = dict(sorted(errors.items()))

    requests = [
        body_of(record, "req", "ctype")
        for record in records
        if 200 <= record["status"] < 300 and "json" in record.get("ctype", "")
    ]
    requests = [body for body in requests if isinstance(body, (dict, list)) and body]
    if requests:
        contract["request_example"] = best_example(requests)
    contract["observed"] = len(records)
    return contract


def _has_success_example(contract: dict[str, Any] | None) -> bool:
    return bool(contract) and any(
        status.startswith("2") and entry.get("example") is not None
        for status, entry in contract["responses"].items()
    )


#: Operations that only ever answer with a redirect (to the identity provider).
ONLY_REDIRECTS = ("GET /auth/v1/authorize/{env}/{provider}",)

#: Operations that return the same view as another one the suite does drive (checked against the handlers).
SAME_BODY = {
    "PUT /auth/v1/user/avatar": "GET /auth/v1/user",
    "PUT /admin/v1/envs/{env}/users/{user_id}/avatar": "GET /admin/v1/envs/{env}/users/{user_id}",
    "DELETE /admin/v1/envs/{env}/users/{user_id}/avatar": "GET /admin/v1/envs/{env}/users/{user_id}",
    "PUT /platform/v1/envs/{env}/auth/users/{user_id}/avatar": "GET /platform/v1/envs/{env}/auth/users/{user_id}",
    "DELETE /platform/v1/envs/{env}/auth/users/{user_id}/avatar": "GET /platform/v1/envs/{env}/auth/users/{user_id}",
    "GET /platform/v1/envs/{env}/agent-runs/{run_id}": "POST /platform/v1/envs/{env}/agents/{name}/runs",
    "POST /ai/v1/agents/{name}/runs": "POST /platform/v1/envs/{env}/agents/{name}/runs",
    "GET /ai/v1/agent-runs/{run_id}": "POST /platform/v1/envs/{env}/agents/{name}/runs",
    "POST /ai/v1/agent-runs/{run_id}/decide": "POST /platform/v1/envs/{env}/agent-runs/{run_id}/decide",
    "POST /ai/v1/knowledge/{name}/search": "POST /platform/v1/envs/{env}/knowledge-bases/{name}/search",
    "POST /ai/v1/knowledge/{name}/documents": "POST /platform/v1/envs/{env}/knowledge-bases/{name}/documents",
    "GET /ai/v1/knowledge/{name}/documents/{document_id}": "POST /platform/v1/envs/{env}/knowledge-bases/{name}/documents",
    "GET /platform/v1/envs/{env}/knowledge-bases/{name}/documents/{document_id}": "POST /platform/v1/envs/{env}/knowledge-bases/{name}/documents",
    "PATCH /platform/v1/envs/{env}/ai/providers/{name}": "POST /platform/v1/envs/{env}/ai/providers",
    "GET /platform/v1/envs/{env}/ai/providers/{name}": "POST /platform/v1/envs/{env}/ai/providers",
}


def _twins(key: str) -> list[str]:
    """Operations that answer with the same body as *key*."""
    method, path = key.split(" ", 1)
    found = [SAME_BODY[key]] if key in SAME_BODY else []
    auth, admin = "/platform/v1/envs/{env}/auth/", "/admin/v1/envs/{env}/"
    if path.startswith(auth):
        found.append(f"{method} {admin}{path[len(auth) :]}")
    elif path.startswith(admin):
        found.append(f"{method} {auth}{path[len(admin) :]}")
    if path.endswith("/{key}"):
        base = path[: -len("/{key}")]
        found += [f"POST {base}", f"GET {base}/{{name}}", f"PUT {base}/{{name}}"]
    return found


def main() -> None:
    traffic_file = os.environ.get("PAWABASE_TRAFFIC")
    operations = routes()
    match = matcher(operations)
    traffic = load_traffic(Path(traffic_file), match) if traffic_file else {}
    contracts: dict[str, Any] = {}
    for method, path, route in operations:
        contracts[f"{method} {path}"] = contract_for(
            method, path, route, traffic.get((method, path), [])
        )
    for key, contract in contracts.items():
        if _has_success_example(contract):
            continue
        twin = next((t for t in _twins(key) if _has_success_example(contracts.get(t))), None)
        if twin:  # the same handler mounted elsewhere, or the record a create returns: it answers the same body
            for status, entry in contracts[twin]["responses"].items():
                if status.startswith("2") and entry.get("example") is not None:
                    contract["responses"] = {
                        **{s: e for s, e in contract["responses"].items() if not s.startswith("2")},
                        (status if key.split(" ")[0] == "POST" else "200"): dict(entry),
                    }
                    break
    for key, curated in CURATED.items():
        if key not in contracts:
            raise SystemExit(f"curated contract for an operation that does not exist: {key}")
        for status, entry in curated["responses"].items():
            current = contracts[key]["responses"].get(status)
            if current and current.get("example") is not None:
                continue  # recorded traffic wins
            example = entry.get("example")
            merged = dict(entry)
            if example is not None and not isinstance(example, str):
                merged["schema"] = infer([example])
                merged["example"] = clean_example(example)
            elif isinstance(example, str):
                merged["schema"] = {"type": "string"}
            contracts[key]["responses"][status] = merged
    for key in ONLY_REDIRECTS:
        contracts[key]["responses"].pop("200", None)
    OUT.write_text(json.dumps(dict(sorted(contracts.items())), indent=1, ensure_ascii=False) + "\n")
    observed = sum(1 for c in contracts.values() if c["observed"])
    print(f"{len(contracts)} operations, {observed} with recorded traffic -> {OUT}")


if __name__ == "__main__":
    sys.exit(main())
