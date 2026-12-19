"""Who is calling: the verified claims of a person, a machine, or a service (a secret key).

Sillo resolves ``ctx.user`` by calling ``user_model.load_user(identity)`` with the
identity string a backend returned. Pawabase backends verify a token and return
its claims, JSON-encoded, as that identity. :meth:`Principal.load_user` turns them
back into an object. The claims are already verified, so nothing is fetched.
"""

from __future__ import annotations

import json
from typing import Any

from sillo.users.protocol import UserProtocol

PRINCIPAL_PREFIX = "pawabase:"


def encode_identity(kind: str, claims: dict[str, Any]) -> str:
    """Pack verified claims into the identity string a backend returns."""
    return PRINCIPAL_PREFIX + json.dumps({"kind": kind, "claims": claims}, default=str)


class Principal(UserProtocol):
    """An authenticated caller: an application user, or a service.

    Attributes:
        kind: ``user`` (an end user of your application) or ``service``
            (another Pawabase service, such as Studio).
        claims: The verified token claims.
    """

    def __init__(self, kind: str, claims: dict[str, Any]) -> None:
        self.kind = kind
        self.claims = claims

    # -- UserProtocol ------------------------------------------------------

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def identity(self) -> str:
        return str(self.claims.get("sub") or self.claims.get("svc") or "")

    @property
    def display_name(self) -> str:
        return str(self.claims.get("email") or self.identity)

    @property
    def user_id(self) -> str:
        """The user id, for policies (``$auth.user_id``)."""
        return self.identity

    @property
    def email(self) -> str | None:
        return self.claims.get("email")

    @property
    def roles(self) -> list[str]:
        return list(self.claims.get("roles") or [])

    @property
    def permissions(self) -> list[str]:
        return list(self.claims.get("perms") or [])

    @property
    def org(self) -> str | None:
        return self.claims.get("org")

    @property
    def org_id(self) -> str | None:
        return self.claims.get("org_id")

    @property
    def org_permissions(self) -> list[str]:
        return list(self.claims.get("org_perms") or [])

    @property
    def org_teams(self) -> list[str]:
        return list(self.claims.get("org_teams") or [])

    def has_org_permission(self, permission: str) -> bool:
        perms = self.org_permissions
        return permission in perms or "*" in perms

    @property
    def actor_type(self) -> str:
        """``user`` for a person, ``machine`` for a service or agent identity, ``service`` for another Pawabase service."""
        if self.kind == "service":
            return "service"
        actor = self.claims.get("actor")
        return str(actor.get("type", "user")) if isinstance(actor, dict) else "user"

    @property
    def is_machine(self) -> bool:
        return self.actor_type == "machine"

    def has_permission(self, permission: str) -> bool:
        if self.kind == "service" and "admin" in self.roles:
            return True
        perms = self.permissions
        return permission in perms or "*" in perms

    def has_role(self, role: str) -> bool:
        return role in self.roles

    def as_policy_context(self) -> dict[str, Any]:
        """What policies see under ``auth``."""
        return {
            "authenticated": True,
            "kind": self.kind,
            "user_id": self.identity,
            "email": self.email,
            "roles": self.roles,
            "permissions": self.permissions,
            "org": self.org,
            "org_role": self.claims.get("org_role"),
            "org_id": self.org_id,
            "org_permissions": self.org_permissions,
            "org_teams": self.org_teams,
            "org_app": self.claims.get("org_app") or {},
            "aal": self.claims.get("aal"),
            "session_id": self.claims.get("sid"),
            "actor_type": self.actor_type,
            "actor": self.claims.get("actor"),
            "claims": self.claims,
        }

    @classmethod
    async def load_user(cls, identity: str) -> Principal | None:
        if not identity.startswith(PRINCIPAL_PREFIX):
            return None
        data = json.loads(identity[len(PRINCIPAL_PREFIX) :])
        return cls(data["kind"], data["claims"])

    def __repr__(self) -> str:
        return f"<Principal {self.kind}:{self.identity}>"


ANONYMOUS_POLICY_CONTEXT: dict[str, Any] = {
    "authenticated": False,
    "kind": "anonymous",
    "user_id": None,
    "email": None,
    "roles": [],
    "permissions": [],
    "org": None,
    "org_role": None,
    "org_id": None,
    "org_permissions": [],
    "org_teams": [],
    "org_app": {},
    "aal": None,
    "session_id": None,
    "actor_type": None,
    "actor": None,
    "claims": {},
}


def policy_auth(user: Any) -> dict[str, Any]:
    """The ``auth`` policy context for whatever is on ``ctx.user``."""
    if isinstance(user, Principal):
        return user.as_policy_context()
    return dict(ANONYMOUS_POLICY_CONTEXT)
