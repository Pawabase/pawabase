import pytest

from pawabase_server.core.clients import ServiceError
from pawabase_server.db.models import Environment


async def test_token_profiles_are_validated_and_saved_with_environment_auth(api):
    path = "/platform/v1/envs/development"
    good = {
        "name": "analytics",
        "audience": "analytics-api",
        "claims": [{"name": "user_id", "source": "user.id"}],
    }
    await api.studio.patch(path, json={"auth": {"token_profiles": [good]}})
    env = await Environment.get(name="development")
    assert env.auth["token_profiles"][0]["ttl"] == 300
    with pytest.raises(ServiceError) as caught:
        await api.studio.patch(path, json={"auth": {"token_profiles": [{**good, "ttl": 9999}]}})
    assert caught.value.status == 422
    env = await Environment.get(name="development")
    assert env.auth["token_profiles"][0]["ttl"] == 300
