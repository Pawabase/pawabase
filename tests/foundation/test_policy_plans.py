"""Remembered policy plans answer exactly what working them out each time answers, and never cross callers."""

import itertools
import time
from datetime import UTC, datetime, timedelta

import pytest

from pawabase_server.policies.engine import (
    ListPlan,
    PolicyEngine,
    evaluate,
    partial,
    policy_from_definition,
    pushdown,
)

POLICIES = {
    "owner_or_admin": {
        "condition": {"any": [{"owner": "owner_id"}, {"role": ["admin", "editor"]}]}
    },
    "team_reader": {
        "condition": {
            "all": [
                {"authenticated": True},
                {"org": "org_id"},
                {"any": [{"org_permission": "invoices.read"}, {"team": "finance"}]},
                {"ne": ["$record.status", "draft"]},
            ]
        }
    },
    "published": {
        "condition": {
            "any": [
                {"eq": ["$record.status", "published"]},
                {"all": [{"authenticated": True}, {"eq": ["$record.author_id", "$auth.user_id"]}]},
            ]
        }
    },
    "numbers": {
        "condition": {
            "all": [{"gte": ["$auth.claims.level", 2]}, {"eq": ["$auth.claims.flag", True]}]
        }
    },
}
REFS = [
    "public",
    "deny",
    "authenticated",
    "owner",
    "mfa",
    "org",
    "org_member",
    "role:admin",
    "permission:posts:write",
    "org_role:billing",
    "team:finance",
    *POLICIES,
    ["authenticated", "org_permission:invoices.read"],
]

USERS = [None, "U1", "U2"]
ROLES = [[], ["admin"], ["member"]]
ORGS = [None, ("O1", ["invoices.read"], []), ("O2", [], ["finance"])]
CLAIMS = [{}, {"level": 2, "flag": True}, {"level": 1, "flag": 1}, {"level": "2", "flag": "True"}]


def contexts():
    for user, roles, org, claims, service in itertools.product(
        USERS, ROLES, ORGS, CLAIMS, (False, True)
    ):
        auth = {
            "authenticated": user is not None,
            "user_id": user,
            "roles": roles,
            "permissions": [],
            "aal": "aal1",
            "claims": claims,
        }
        if org:
            auth.update(org_id=org[0], org_role="member", org_permissions=org[1], org_teams=org[2])
        yield {"auth": auth, "credential": {"is_service": service, "scopes": []}}


def fresh(engine, ref, context):
    """What planning answered before plans were remembered."""
    if context["credential"]["is_service"]:
        return ListPlan(True, policy="service")
    policy = engine.resolve_ref(ref)
    outcome = partial(policy.condition, context)
    if outcome is True:
        return ListPlan(True, policy=policy.name)
    if outcome is False:
        return ListPlan(False, policy=policy.name)
    filters, residual = pushdown(outcome)
    return ListPlan(True, filters=filters, residual=residual, policy=policy.name)


def engine():
    return PolicyEngine({name: policy_from_definition(name, d) for name, d in POLICIES.items()})


@pytest.mark.parametrize("ref", REFS, ids=[str(r) for r in REFS])
def test_a_remembered_plan_is_the_plan_worked_out_afresh(ref):
    remembered = engine()
    reference = engine()
    for _ in range(2):  # the second pass is served from memory
        for context in contexts():
            got = remembered.plan(ref, context)
            want = fresh(reference, ref, context)
            assert (got.allowed, got.filters, got.residual, got.policy) == (
                want.allowed,
                want.filters,
                want.residual,
                want.policy,
            ), context


def test_one_callers_plan_never_serves_another():
    policies = engine()
    ada = {"auth": {"authenticated": True, "user_id": "ADA"}, "credential": {"is_service": False}}
    bob = {"auth": {"authenticated": True, "user_id": "BOB"}, "credential": {"is_service": False}}
    assert policies.plan("owner", ada).filters == {"owner_id": "ADA"}
    assert policies.plan("owner", bob).filters == {"owner_id": "BOB"}
    assert policies.plan("owner", ada).filters == {"owner_id": "ADA"}


def test_changing_a_returned_plan_does_not_change_the_next_one():
    policies = engine()
    ada = {"auth": {"authenticated": True, "user_id": "ADA"}, "credential": {"is_service": False}}
    first = policies.plan("owner", ada)
    first.filters["owner_id"] = "SOMEONE ELSE"
    first.filters["extra"] = 1
    assert policies.plan("owner", ada).filters == {"owner_id": "ADA"}


def test_a_condition_on_the_clock_is_worked_out_every_time():
    policies = PolicyEngine(
        {
            "open": policy_from_definition(
                "open", {"condition": {"lt": ["$now", "$auth.claims.until"]}}
            )
        }
    )
    later = datetime.now(UTC) + timedelta(seconds=0.2)
    context = {
        "auth": {"authenticated": True, "claims": {"until": later}},
        "credential": {"is_service": False},
    }
    assert policies.plan("open", context).allowed
    time.sleep(0.3)
    assert not policies.plan("open", context).allowed


async def test_check_agrees_with_evaluating_the_condition():
    policies = engine()
    records = [
        {"owner_id": "U1", "status": "published", "org_id": "O1", "author_id": "U1"},
        {"owner_id": "U2", "status": "draft", "org_id": "O2", "author_id": "U3"},
    ]
    for ref in ["owner_or_admin", "team_reader", "published", "owner"]:
        policy = policies.resolve_ref(ref)
        for context in contexts():
            if context["credential"]["is_service"]:
                continue
            for record in records:
                full = {**context, "record": record}
                assert (await policies.check(ref, full)).allowed == evaluate(policy.condition, full)
