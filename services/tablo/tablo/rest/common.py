"""Pieces shared by the compiled resource routes."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any

from gatekit import current_context, note, policy_context, principal_of, span
from sillo.auth import useAuth
from sillo.auth.exceptions import AuthenticationFailed, PermissionDenied

if TYPE_CHECKING:
    from tablo.definitions.state import EnvironmentState

PLAN_SCOPE_KEY = "pawabase.plan"


class PlanGate(useAuth):
    """A policy gate that decides what it can before a record is loaded.

    Conditions not involving ``record`` are decided here; a request no row could ever satisfy is refused before any query. The
    remainder (SQL filters and a per-row residual) is left on the request for the handler. The engine is the state's current one, so
    a policy changed in kessi counts without the API being compiled again.
    """

    def __init__(self, policy: Any, *, state: EnvironmentState, scope: str) -> None:
        super().__init__(required=False)
        self.policy = policy
        self.state = state
        self.scope_required = scope

    async def authenticate(self, ctx) -> bool:
        context = current_context(ctx)
        if context is not None and not context.allows_scope(self.scope_required):
            raise PermissionDenied(f"This API key lacks the {self.scope_required!r} scope")
        with span("policy", str(self.policy)) as step:
            plan = self.state.engine.plan(self.policy, policy_context(ctx))
            step.set(allowed=plan.allowed)
        ctx.scope[PLAN_SCOPE_KEY] = plan
        note("policy", plan.policy)
        if not plan.allowed:
            user = principal_of(ctx)
            if user is None or not user.is_authenticated:
                raise AuthenticationFailed("Authentication required")
            raise PermissionDenied(f"policy {plan.policy!r} refused")
        return True


def cache_key(ctx, *parts: Any) -> str:
    """A cache key that includes the caller, so cached reads never cross users."""
    user = principal_of(ctx)
    identity = user.identity if user is not None and user.is_authenticated else "anon"
    context = current_context(ctx)
    raw = json.dumps([identity, context.role if context else "none", *parts], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def error_body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    body = {"error": code, "message": message}
    if details is not None:
        body["details"] = details
    return body
