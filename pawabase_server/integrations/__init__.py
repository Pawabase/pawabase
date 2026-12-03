"""Integrations: ready-made replacements for code an app would otherwise write by hand.

An integration is a connection (the provider's keys, sealed and kept by Pawabase), the logic that makes it work (Pawabase's own code, so
nothing for the owner to open, change or delete), the project's own tables for its data, and interfaces for the project's own rules:
settings, a "before start" flow, and events. See :mod:`.bachs` for the first.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sillo import SilloApp

    from pawabase_server.environments.state import EnvironmentState
    from pawabase_server.platform import Platform


def reserved_routes(state: EnvironmentState) -> set[tuple[str, str]]:
    """Method and path pairs the installed integrations serve, which a project's own route may not take."""
    from pawabase_server.integrations import bachs, payments

    if bachs.KEY not in state.integrations:
        return set()
    out = set(payments.ROUTES)
    if bachs.SUBSCRIPTIONS in state.resources and bachs.PAYOUTS in state.resources:
        out |= set(payments.BILLING_ROUTES)
    return out


def register(app: SilloApp, state: EnvironmentState, problems: list[str]) -> None:
    """Add every installed integration's endpoints to the environment's compiled app."""
    from pawabase_server.integrations import bachs, payments

    if bachs.KEY in state.integrations:
        try:
            payments.register(app, state)
        except Exception as exc:  # noqa: BLE001 - one integration failing to compile must not take the environment down
            problems.append(f"integration {bachs.KEY}: {exc}")


async def handle_hook(
    platform: Platform, state: EnvironmentState, slug: str, raw: bytes, headers: dict[str, str]
) -> dict[str, Any] | None:
    """A delivery for an integration's webhook (``/hooks/v1/{env}/{slug}``), or ``None`` when no installed integration owns the slug."""
    from pawabase_server.integrations import bachs, payments

    if slug == bachs.HOOK_SLUG and bachs.KEY in state.integrations:
        return await payments.receive(platform, state, state.integrations[bachs.KEY], raw, headers)
    return None
