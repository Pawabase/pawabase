"""Readers for the platforms a project can be moved in from. Each one turns its platform into ``importer.model``."""

from __future__ import annotations

from typing import Any

from control.control.importer.model import Source, SourceError
from control.control.importer.sources.appwrite import AppwriteSource
from control.control.importer.sources.supabase import SupabaseSource

KINDS = ("supabase", "appwrite")

__all__ = ["KINDS", "SourceError", "open_source"]


def open_source(kind: str, credentials: dict[str, Any]) -> Source:
    """A reader for *kind*, not yet connected (connecting happens on first use)."""
    if kind == "supabase":
        return SupabaseSource(credentials)
    if kind == "appwrite":
        return AppwriteSource(credentials)
    raise SourceError(f"unknown source {kind!r}: use one of {', '.join(KINDS)}")
