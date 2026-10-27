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
    OUT.write_text(json.dumps(dict(sorted(contracts.items())), indent=1, ensure_ascii=False) + "\n")
    observed = sum(1 for c in contracts.values() if c["observed"])
    print(f"{len(contracts)} operations, {observed} with recorded traffic -> {OUT}")


if __name__ == "__main__":
    sys.exit(main())
