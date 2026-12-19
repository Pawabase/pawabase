"""What the issues module raises; routes turn these into 404 and 422 answers."""

from __future__ import annotations


class IssueNotFound(LookupError):
    """No issue (or occurrence) by that id in that environment."""


class InvalidChange(ValueError):
    """A triage change that does not make sense (ignore for a negative time, an unknown action)."""
