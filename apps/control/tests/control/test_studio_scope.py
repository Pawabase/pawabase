"""The allow-list that holds a project's session to its own instance: a path that is not known to be safe is refused."""

from control.control.studio.scope import body_allowed, permitted


def test_the_rule_is_an_allow_list_that_fails_closed():
    yes = [
        ("/", "GET"),
        ("/assets/main-abc.js", "GET"),
        ("/studio/realtime/ticket", "GET"),
        ("/studio/api/platform/resources", "POST"),
        ("/studio/api/platform/runtime", "GET"),
        ("/studio/api/platform/key-scopes", "GET"),
        ("/studio/api/project/usage", "GET"),
        ("/studio/api/platform/usage", "GET"),
        ("/studio/api/gateway/usage", "GET"),
        ("/studio/api/auth/users", "GET"),
        ("/studio/api/realtime/publish", "POST"),
        ("/studio/api/object/avatars/a.png", "PUT"),
        ("/studio/api/object/avatars/a.png", "GET"),
        ("/studio/api/avatar/u1", "PUT"),
        ("/studio/api/platform/code/install", "POST"),
        ("/studio/api/platform/integrations", "GET"),
        ("/studio/api/platform/integrations/bachs/install", "POST"),
        ("/studio/api/platform/audit", "GET"),
        ("/studio/api/platform/audit/export", "GET"),
    ]
    no = [
        ("/studio/api/platform/../keys", "GET"),
        ("/studio/api/unknown/x", "GET"),
        ("/studio/api", "GET"),
        ("/internal/v1/anything", "GET"),
        ("/admin/v1/users", "GET"),
    ]
    for path, method in yes:
        assert permitted(path, method), (method, path)
    for path, method in no:
        assert not permitted(path, method), (method, path)


def test_the_projects_infra_cannot_be_written_from_a_confined_session():
    assert not body_allowed("/settings", "PATCH", {"infra": {"database_url": "postgres://x"}})
    assert body_allowed("/settings", "PATCH", {"auth": {"site_url": "https://a.test"}})
    assert body_allowed("/resources", "POST", {"infra": "a column named infra"}) is False
