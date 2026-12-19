"""Integration tokens must be usable externally without granting Pawabase access."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from kessi.control.environments.config import AuthConfig
from kessi.credentials.token_profiles import service as profiles
from tests.support.compat import TokenInvalid, verify_user_token


def profile(**changes):
    return {
        "name": "analytics",
        "audience": "analytics-api",
        "claims": [
            {"name": "user_id", "source": "user.id"},
            {"name": "email_verified", "source": "user.email_verified"},
            {"name": "roles", "source": "roles"},
            {"name": "plan", "source": "user.app_metadata.plan", "fallback": "free"},
        ],
        **changes,
    }


@pytest.mark.parametrize(
    "change",
    [
        {"ttl": 0},
        {"ttl": 3601},
        {"ttl": "300"},
        {"audience": " "},
        {"name": "Bad name"},
        {"claims": [{"name": "sub", "kind": "value", "value": "other-user"}]},
        {"claims": [{"name": "role", "source": "user.user_metadata.role"}]},
        {"claims": [{"name": "x", "source": "user.password"}]},
        {"claims": [{"name": "x"}, {"name": "x"}]},
        {"claims": [{"name": "x", "source": "user.id", "unexpected": True}]},
    ],
)
def test_invalid_profiles_are_rejected(change):
    with pytest.raises(ValueError):
        profiles.clean([profile(**change)])


def test_unique_names_and_limits():
    with pytest.raises(ValueError):
        profiles.clean([profile(), profile()])
    with pytest.raises(ValueError):
        profiles.clean([profile(name=f"p{i}") for i in range(51)])
    with pytest.raises(ValueError):
        profiles.clean(None)
    assert AuthConfig.from_api("dev", {"auth": {"token_profiles": [profile()]}}).token_profiles


def test_render_preserves_types_and_required_values():
    p = profiles.Profile.model_validate(profile())
    context = {
        "user": {"id": "one", "email_verified": False, "app_metadata": {}},
        "roles": ["reader"],
    }
    assert profiles.render(p, context) == {
        "user_id": "one",
        "email_verified": False,
        "roles": ["reader"],
        "plan": "free",
    }
    p = profiles.Profile.model_validate(
        profile(claims=[{"name": "plan", "source": "user.app_metadata.plan", "required": True}])
    )
    with pytest.raises(ValueError, match="required claim"):
        profiles.render(p, context)
    with pytest.raises(ValueError, match="8 KB"):
        profiles.render(p, {"user": {"app_metadata": {"plan": "x" * 9000}}})


async def test_issue_and_verify_with_public_jwks(akz):
    akz.api.auth = {"token_profiles": [profile()]}
    session = await akz.signup()
    response = await akz.http.post(
        "/auth/v1/token-profiles/issue",
        json={"profile": "analytics"},
        headers=akz.headers(token=session["access_token"]),
    )
    assert response.status_code == 200, response.text
    result = response.json()
    keys = await akz.http.get("/auth/v1/token-keys/development/jwks")
    assert keys.status_code == 200, keys.text
    key = jwt.PyJWK.from_dict(keys.json()["keys"][0])
    claims = jwt.decode(
        result["token"],
        key.key,
        algorithms=["EdDSA"],
        audience="analytics-api",
        issuer="http://gateway.test/auth/v1/token-profiles/development",
    )
    assert claims["sub"] == session["user"]["id"] == claims["user_id"]
    assert claims["sid"] == session["session_id"]
    assert claims["typ"] == "integration" and claims["plan"] == "free"
    assert claims["email_verified"] is False and claims["roles"] == []
    assert result["expires_in"] == 300
    assert jwt.get_unverified_header(result["token"])["kid"] == key.key_id
    assert "d" not in keys.json()["keys"][0]
    with pytest.raises(jwt.InvalidAudienceError):
        jwt.decode(result["token"], key.key, algorithms=["EdDSA"], audience="another-api")
    with pytest.raises(TokenInvalid):
        verify_user_token(result["token"], akz.settings.jwt_master_secret, env="development")
    assert profiles.jwks(akz.settings.jwt_master_secret, "production") != keys.json()


@pytest.mark.parametrize(
    "changes,expected",
    [
        ({"enabled": False}, 422),
        ({"require_org": True}, 422),
        ({"require_mfa": True}, 422),
        ({"claims": [{"name": "plan", "source": "user.app_metadata.plan", "required": True}]}, 422),
    ],
)
async def test_issuance_requirements(akz, changes, expected):
    akz.api.auth = {"token_profiles": [profile(**changes)]}
    session = await akz.signup()
    result = await akz.http.post(
        "/auth/v1/token-profiles/issue",
        json={"profile": "analytics"},
        headers=akz.headers(token=session["access_token"]),
    )
    assert result.status_code == expected, result.text


async def test_issuance_requires_live_session_and_known_profile(akz):
    from kessi.identity.sessions.models import SessionToken as JWTToken

    akz.api.auth = {"token_profiles": [profile()]}
    session = await akz.signup()
    path = "/auth/v1/token-profiles/issue"
    assert (
        await akz.http.post(path, json={"profile": "analytics"}, headers=akz.headers())
    ).status_code == 401
    headers = akz.headers(token=session["access_token"])
    assert (
        await akz.http.post(path, json={"profile": "unknown"}, headers=headers)
    ).status_code == 404
    await JWTToken.filter(family=session["session_id"], kind="refresh").update(
        expires_at=datetime.now(UTC) - timedelta(seconds=1)
    )
    assert (
        await akz.http.post(path, json={"profile": "analytics"}, headers=headers)
    ).status_code == 401


async def test_logout_blocks_new_integration_tokens(akz):
    akz.api.auth = {"token_profiles": [profile()]}
    session = await akz.signup()
    headers = akz.headers(token=session["access_token"])
    await akz.http.post("/auth/v1/logout", json={}, headers=headers)
    result = await akz.http.post(
        "/auth/v1/token-profiles/issue", json={"profile": "analytics"}, headers=headers
    )
    assert result.status_code == 401


async def test_admin_preview_is_unsigned_and_requires_admin(akz):
    session = await akz.signup()
    path = "/admin/v1/envs/development/token-profiles/preview"
    body = {"profile": profile(), "user_id": session["user"]["id"]}
    denied = await akz.http.post(
        path, json=body, headers=akz.headers(token=session["access_token"])
    )
    assert denied.status_code in (401, 403)
    result = await akz.admin.post(path, json=body)
    assert result["claims"]["user_id"] == session["user"]["id"]
    assert result["claims"]["typ"] == "integration"
    assert "token" not in result
    assert "d" not in result["signing"]["keys"][0]


async def test_org_claims_are_verified_against_current_membership(akz):
    from kessi.access.orgs.models import Membership, Organization
    from kessi.identity.accounts.models import User as AuthUser
    from kessi.identity.sessions.models import SessionInfo

    akz.api.auth = {
        "token_profiles": [
            profile(
                require_org=True,
                claims=[{"name": "role", "source": "membership.role", "required": True}],
            )
        ]
    }
    session = await akz.signup()
    user = await AuthUser.get(id=session["user"]["id"])
    org = await Organization.create(env="development", slug="acme", name="Acme")
    member = await Membership.create(organization=org, user=user, role="admin")
    await SessionInfo.filter(family=session["session_id"]).update(org="acme")
    headers = akz.headers(token=session["access_token"])
    response = await akz.http.post(
        "/auth/v1/token-profiles/issue", json={"profile": "analytics"}, headers=headers
    )
    assert response.status_code == 200, response.text
    claims = jwt.decode(response.json()["token"], options={"verify_signature": False})
    assert claims["role"] == "admin"
    await member.delete()
    denied = await akz.http.post(
        "/auth/v1/token-profiles/issue", json={"profile": "analytics"}, headers=headers
    )
    assert denied.status_code == 422


def test_mfa_profile_accepts_a_second_factor_session():
    config = AuthConfig(env="development", public_url="https://api.example.com")
    p = profiles.Profile.model_validate(profile(require_mfa=True, claims=[]))
    context = {"organization": {"slug": None}, "session": {"aal": "aal2"}}
    result = profiles.issue("secret", config, p, context, user_id="one", session_id="session")
    assert result["expires_in"] == p.ttl
