"""The allow-list that holds a project's session to its own environments: a path that is not known to be safe is refused."""

from pawabase_server.studio_api.scope import body_allowed, permitted


def test_the_rule_is_an_allow_list_that_fails_closed():
    envs = {"main", "mine-staging"}
    yes = [
        ("/", "GET"),
        ("/environments", "GET"),
        ("/envs/main", "GET"),
        ("/envs/main/flows", "GET"),
        ("/envs/main/flows/new", "GET"),
        ("/studio/api/platform/envs/main/resources", "POST"),
        ("/studio/api/platform/runtime", "GET"),
        ("/studio/api/platform/key-scopes", "GET"),  # the fixed list the API-keys page offers
        ("/studio/api/project/usage", "GET"),
        ("/studio/api/platform/usage", "GET"),
        ("/studio/api/gateway/usage", "GET"),
        ("/studio/api/auth/envs/main/users", "GET"),
        ("/studio/api/realtime/main/publish", "POST"),
        (
            "/studio/api/platform/envs",
            "POST",
        ),  # a new environment, filed under the session's own project
        ("/studio/api/object/main/avatars/a.png", "PUT"),
        ("/studio/api/object/main/avatars/a.png", "GET"),
        ("/studio/api/avatar/main/u1", "PUT"),
        ("/assets/main-abc.js", "GET"),
        ("/studio/api/platform/envs/main/code/install", "POST"),
        ("/studio/api/platform/envs/main/integrations", "GET"),
        ("/studio/api/platform/envs/main/integrations/bachs", "GET"),
        ("/studio/api/platform/envs/main/integrations/bachs/install", "POST"),
        ("/studio/api/platform/envs/main/audit", "GET"),  # the project's own history
        ("/studio/api/platform/envs/main/audit/export", "GET"),
    ]
    no = [
        ("/audit", "GET"),
        ("/studio/api/platform/audit", "GET"),  # the whole runtime's
        ("/studio/api/platform/envs/other-prod/audit", "GET"),
        ("/envs/other-prod", "GET"),
        ("/envs/other-prod/users", "GET"),
        ("/envs/main/promote", "POST"),
        ("/studio/api/platform/envs", "GET"),
        ("/studio/api/platform/envs/other-prod/keys", "GET"),
        ("/studio/api/platform/envs/main", "DELETE"),
        ("/studio/api/platform/envs/main/previews", "POST"),
        ("/studio/api/platform/envs/main/promote", "POST"),
        ("/studio/api/platform/envs/other-prod/code/install", "POST"),
        ("/studio/api/platform/envs/other-prod/integrations/bachs/install", "POST"),
        ("/studio/api/platform/workers", "GET"),
        ("/studio/api/platform/runtime", "POST"),
        ("/studio/api/platform/key-scopes", "POST"),
        ("/studio/api/platform/envs/../envs/other-prod/keys", "GET"),
        ("/studio/api/auth/envs/other-prod/users", "GET"),
        ("/studio/api/auth/users", "GET"),
        ("/studio/api/realtime/other-prod/publish", "POST"),
        ("/studio/api/telemetry/overview", "GET"),
        ("/studio/api/object/other-prod/avatars/a.png", "PUT"),
        ("/studio/api/avatar/other-prod/u1", "PUT"),
        ("/studio/api/unknown/x", "GET"),
        ("/internal/v1/anything", "GET"),
    ]
    for path, method in yes:
        assert permitted(path, method, envs), (method, path)
    for path, method in no:
        assert not permitted(path, method, envs), (method, path)


def test_an_environments_infra_cannot_be_written_from_a_confined_session():
    assert not body_allowed("/envs/main", "PATCH", {"infra": {"database_url": "postgres://x"}})
    assert not body_allowed("/envs", "POST", {"name": "x", "infra": {}})
    assert body_allowed("/envs/main", "PATCH", {"auth": {"site_url": "https://a.test"}})
    assert body_allowed("/envs/main/resources", "POST", {"infra": "a column named infra"})
