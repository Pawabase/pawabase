"""``secret://NAME`` in a storage setting is the process environment variable ``NAME``."""

import pytest

from tests.conftest import MANAGE


@pytest.fixture
def overrides():
    return {
        "s3_endpoint": "http://base:9000",
        "s3_prefix": "acme/",
        "backend": "s3",
        "s3_secret_key": "secret://S3_SECRET",
        "s3_access_key": "secret://MISSING",
    }


async def config_of(api):
    await api.studio.request_raw("POST", f"{MANAGE}/buckets", json={"name": "media"})
    return api.storage_api.storage.config(await api.db(lambda: api.storage_api.states.load()))


async def test_a_secret_reference_is_read_from_the_process_environment(api, monkeypatch):
    monkeypatch.setenv("S3_SECRET", "from-env")
    config = await config_of(api)
    assert config["secret_key"] == "from-env" and config["access_key"] == ""
    assert config["endpoint"] == "http://base:9000" and config["prefix"] == "acme/"
