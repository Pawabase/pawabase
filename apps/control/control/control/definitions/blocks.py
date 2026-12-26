"""The flow blocks an environment can use: flowrun's catalogue, with a copy that ships with control for when flowrun can't be asked.

Reading ``.pwa`` needs to know every block's outputs and settings, and does so without waiting, so the catalogue is kept here and refreshed
before a plan or deploy.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from control.container import Control
from control.control.services import ServiceError, services_of

logger = logging.getLogger("control.control.blocks")
TTL = 300.0

_catalogue: list[dict[str, Any]] = json.loads((Path(__file__).parent / "blocks.json").read_text())
_by_key: dict[str, dict[str, Any]] = {b["key"]: b for b in _catalogue}
_read = 0.0


def catalogue() -> list[dict[str, Any]]:
    return _catalogue


def get(key: str) -> dict[str, Any] | None:
    return _by_key.get(key)


async def refresh(n: Control) -> None:
    """Ask flowrun which blocks it has (its extensions may add some), at most every five minutes."""
    global _catalogue, _by_key, _read
    if _read and time.monotonic() - _read < TTL:
        return
    if not n.has("flowrun"):
        return
    try:
        answer = await services_of(n).call("GET", "/platform/v1/blocks", timeout=5)
        rows = answer.get("data") if isinstance(answer, dict) else answer
        if not rows or not all(isinstance(r, dict) and r.get("key") and "handles" in r and "config" in r for r in rows):
            raise ValueError("not a catalogue")
    except (ServiceError, ValueError) as exc:
        logger.info("using the block catalogue control ships with: %s", exc)
        return
    _catalogue, _by_key, _read = rows, {b["key"]: b for b in rows}, time.monotonic()


def block_key(node: Mapping[str, Any]) -> str:
    """The block a node runs: ``data.block``, falling back to the node type."""
    return str((node.get("data") or {}).get("block") or node.get("type"))


def validate_flow(flow: Mapping[str, Any]) -> list[str]:
    """Problems that would stop *flow* from running. Empty when it can run."""
    problems: list[str] = []
    nodes = flow.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        return ["a flow needs at least one node"]
    by_id: dict[str, Mapping[str, Any]] = {}
    triggers = 0
    for node in nodes:
        node_id = node.get("id")
        if not node_id:
            problems.append("every node needs an id")
            continue
        if node_id in by_id:
            problems.append(f"duplicate node id {node_id!r}")
        by_id.setdefault(node_id, node)
        block = get(block_key(node))
        if block is None:
            problems.append(f"node {node_id!r} uses unknown block {block_key(node)!r}")
            continue
        triggers += bool(block.get("trigger"))
    for edge in flow.get("edges", []) or []:
        if edge.get("source") not in by_id or edge.get("target") not in by_id:
            problems.append(f"edge {edge.get('source')!r} → {edge.get('target')!r} references a missing node")
            continue
        key = block_key(by_id[edge["source"]])
        block = get(key)
        if block is not None:
            handle = edge.get("sourceHandle") or "next"
            if block["handles"] != ["*"] and handle not in block["handles"] and handle != "error":
                problems.append(f"block {key!r} has no {handle!r} output")
    if triggers == 0:
        problems.append("a flow needs a trigger block")
    return problems
