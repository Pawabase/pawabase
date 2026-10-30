"""A refusal the service reports on purpose."""

from __future__ import annotations

from typing import Any


class AgentError(Exception):
    """What went wrong, with the HTTP status to answer with and a stable ``code`` for a caller to branch on."""

    def __init__(
        self, message: str, *, status: int = 400, code: str = "invalid", details: Any = None
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.details = details

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {"error": self.code, "message": self.message}
        if self.details is not None:
            out["details"] = self.details
        return out
