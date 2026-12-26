"""Saying no, in the shape every service answers with."""

from __future__ import annotations

from gatekit.errors import PawabaseError


def refuse(message: str, code: str, status: int = 422) -> PawabaseError:
    return PawabaseError(message, status=status, code=code)


def not_found(message: str) -> PawabaseError:
    return refuse(message, "not_found", 404)


def no_function(name: str) -> PawabaseError:
    return not_found(f"There is no function called {name}.")
