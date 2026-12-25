"""A stand-in for the mail service: messages held in a list, answered the way ``/internal/v1/mail`` does."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx

WAITING = ("queued", "sending")


class FakeMail:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.provider: dict[str, Any] = {"configured": False, "suppressed": True, "provider": "none", "sendly": None}

    def add(self, **fields: Any) -> dict[str, Any]:
        now = datetime.now(UTC).isoformat()
        row = {"id": f"mail-{len(self.rows) + 1}", "to": [], "subject": "", "template": None, "status": "sent", "error": None, "source": "api", "attempts": 1,
               "created_at": now, "updated_at": now, "provider_response": None, **fields}  # fmt: skip
        self.rows.append(row)
        return row

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, query = request.url.path, request.url.params
        body = json.loads(request.content) if request.content else {}
        since = [row for row in self.rows if row["created_at"] >= query.get("since", "")]
        if path == "/mail/v1/send":
            return httpx.Response(201, json={"id": self.add(**body, status="queued")["id"], "status": "queued"})
        if path == "/mail/v1/manage/mail/config":
            return httpx.Response(200, json=self.provider)
        if path == "/internal/v1/mail/summary":
            counts: dict[str, int] = {}
            for row in since:
                counts[row["status"]] = counts.get(row["status"], 0) + 1
            held = [row for row in self.rows if row["status"] in WAITING]
            return httpx.Response(200, json={"total": len(since), "by_status": counts, "waiting": len(held), "oldest_waiting": held[0]["created_at"] if held else None})
        if path == "/internal/v1/mail/messages":
            kept = [row for row in since if not query.get("status") or row["status"] in query["status"].split(",")]
            found = [row for row in reversed(kept) if query.get("q", "").lower() in (row["error"] or "").lower()]
            return httpx.Response(200, json={"total": len(kept), "data": found[: int(query.get("limit", 100))]})
        if path.startswith("/internal/v1/mail/messages/"):
            row = next((row for row in self.rows if row["id"] == path.rsplit("/", 1)[1]), None)
            return httpx.Response(200, json=row) if row else httpx.Response(404, json={"detail": "no such message"})
        if path == "/internal/v1/mail/erase":
            gone = [row for row in self.rows if body["email"] in row["to"]]
            for row in gone:
                row["to"] = ["erased"]
            return httpx.Response(200, json={"emails": len(gone)})
        if path.startswith("/mail/v1/manage/"):
            return httpx.Response(200, json={"data": []})
        return httpx.Response(404, json={"detail": "not found"})
