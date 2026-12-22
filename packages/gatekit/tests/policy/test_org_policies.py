from gatekit.policy.engine import PolicyEngine


def test_policies_read_organization_permissions_and_scope_rows_to_the_organization():
    engine = PolicyEngine()
    inside = {
        "auth": {
            "authenticated": True,
            "org_id": "01ORG",
            "org_role": "billing",
            "org_permissions": ["invoices.write"],
            "org_teams": ["finance"],
        },
        "credential": {},
    }
    plan = engine.plan(["org", "org_permission:invoices.write"], inside)
    assert plan.allowed and plan.filters == {"org_id": "01ORG"} and plan.residual is None
    assert not engine.plan("org_permission:invoices.delete", inside).allowed
    assert engine.plan("team:finance", inside).allowed
    assert engine.plan({"org_role": ["billing", "admin"]}, inside).allowed
    owner = {"auth": {**inside["auth"], "org_permissions": ["*"]}, "credential": {}}
    assert engine.plan("org_permission:anything.at_all", owner).allowed
    personal = {"auth": {"authenticated": True, "org_id": None}, "credential": {}}
    assert not engine.plan("org", personal).allowed
    assert not engine.plan("org_member", personal).allowed