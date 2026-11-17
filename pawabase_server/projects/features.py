"""Features a plan can switch off for a project.

A numeric limit cannot say "not on this plan": ``0`` means unlimited. A locked feature is a limit of its own, ``lock_<feature>: 1``, which
the plan sets and the project carries with its other limits. No ``lock_*`` key means the feature is allowed, so a self-hosted server, an
older project and a plan that predates this all keep everything.

The management plane (``/platform/v1/envs/{env}/…``) enforces the locks in one place, :func:`plan_gate`, from the table :data:`RULES`
rather than inside each route. A locked call answers ``403`` with the code ``plan_feature`` and the feature and plan that unlock it.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sillo import HttpContext

from pawabase_server.core.errors import PawabaseError, render

#: What each lockable feature is called, and the plan a customer moves to for it (``unlock`` is a plan name as the pricing page has it).
FEATURES: dict[str, tuple[str, str]] = {
    "backups": ("Backups and restore", "Starter"),
    "export": ("Data export", "Starter"),
    "request_details": ("Request details", "Starter"),
    "org_access": ("Organization roles, teams and domains", "Pro"),
    "bot_protection": ("Bot protection", "Pro"),
    "machines": ("Machine identities", "Pro"),
    "ai": ("AI gateway and agents", "Pro"),
    "promote": ("Promote and API versions", "Pro"),
    "sso": ("Enterprise SSO", "Business"),
}
LOCK_PREFIX = "lock_"


def lock_key(feature: str) -> str:
    return f"{LOCK_PREFIX}{feature}"


LOCK_KEYS = tuple(lock_key(name) for name in FEATURES)


def is_locked(limits: dict[str, Any] | None, feature: str) -> bool:
    """Whether a project with these *limits* has *feature* switched off."""
    return bool((limits or {}).get(lock_key(feature)))


def locked_features(limits: dict[str, Any] | None) -> list[str]:
    return [name for name in FEATURES if is_locked(limits, name)]


class FeatureLocked(PawabaseError):
    """The project's plan does not include this feature."""

    status = 403
    code = "plan_feature"

    def __init__(self, feature: str) -> None:
        label, plan = FEATURES[feature]
        super().__init__(
            f"{label} is not part of this project's plan.",
            hint=f"It starts on {plan}. Move the project to {plan} or above to use it.",
            details={"feature": feature, "label": label, "unlock": plan},
        )


@dataclass(frozen=True, slots=True)
class Rule:
    feature: str
    #: Matched against the path after ``/envs/{env}/``.
    path: re.Pattern[str]
    #: Methods that are locked; ``None`` locks every method. Reading a list stays open where the page needs it to draw itself.
    methods: frozenset[str] | None = None


def _rule(feature: str, pattern: str, methods: str | None = None) -> Rule:
    return Rule(feature, re.compile(pattern), frozenset(methods.split()) if methods else None)


WRITES = "POST PUT PATCH DELETE"
RULES: tuple[Rule, ...] = (
    _rule("backups", r"^(backup|restore|backup-schedule)(/|$)", "GET POST PUT PATCH DELETE"),
    _rule("backups", r"^snapshots/", None),
    _rule("backups", r"^snapshots$", WRITES),
    _rule("export", r"^resources/[^/]+/export$"),
    _rule("export", r"^blueprint(\.zip)?$"),
    # The list of requests stays open on every plan; opening one (its steps, logs, flows and events) is a paid feature.
    _rule("request_details", r"^requests/[^/]+$"),
    _rule("promote", r"^promote$"),
    _rule("promote", r"^previews(/|$)", WRITES),
    _rule("promote", r"^versions(/|$)", WRITES),
    _rule("ai", r"^(ai|agents|agent-runs|agent-tools|knowledge-bases|connections)(/|$)", WRITES),
    _rule("org_access", r"^auth/(org-roles|org-permissions|orgs)(/|$)", WRITES),
    _rule("machines", r"^auth/machines(/|$)", WRITES),
    _rule("bot_protection", r"^auth/captcha(/|$)", WRITES),
    _rule("sso", r"^auth/sso-connections(/|$)", WRITES),
)

ENV_PATH = re.compile(r"^(?:/platform/v1)?/envs/(?P<env>[^/]+)/(?P<rest>.*?)/?$")


def feature_for(method: str, path: str) -> tuple[str, str] | None:
    """The environment and the feature a management-plane call needs, or ``None`` when it needs none."""
    found = ENV_PATH.match(path)
    if found is None:
        return None
    for rule in RULES:
        if rule.path.search(found["rest"]) and (
            rule.methods is None or method.upper() in rule.methods
        ):
            return found["env"], rule.feature
    return None


def plan_gate(
    platform: Any,
) -> Callable[[HttpContext, Callable[[], Awaitable[Any]]], Awaitable[Any]]:
    """Middleware for the management router: refuse a call to a feature the environment's project has locked."""

    async def gate(ctx: HttpContext, call_next: Callable[[], Awaitable[Any]]):
        needed = feature_for(ctx.method, ctx.path)
        if needed is not None:
            env, feature = needed
            try:
                state = await platform.state(env)
            except Exception:  # an unknown environment is the route's own 404
                state = None
            if state is not None and is_locked(getattr(state, "project_limits", None), feature):
                return render(
                    ctx, FeatureLocked(feature), service="platform", debug=False, roots=()
                )
        return await call_next()

    return gate
