"""``<ENV>_STORAGE_*`` beats the instance's store; an older install's ``infra.storage`` still works, deprecated."""

import logging

import httpx
import pytest

ENV = "/platform/v1/envs/development"


@pytest.fixture
def overrides():
    return {"s3_endpoint": "http://base:9000", "s3_prefix": "acme/", "backend": "s3"}


@pytest.fixture
def outbound():
    def nesto(request):
        assert request.headers["x-environment"] == "development"
        return httpx.Response(200, json={"value": "from-nesto"}) if request.url.path == "/env/v1/secrets/S3_SECRET/value" else httpx.Response(404)

    return httpx.MockTransport(nesto)


async def config_of(api):
    await api.studio.request_raw("POST", f"{ENV}/buckets", json={"name": "media"})
    return api.binx.storage.config(await api.db(lambda: api.binx.states.load("development")))


async def test_variables_are_laid_over_the_default(api, monkeypatch):
    monkeypatch.setenv("DEVELOPMENT_STORAGE_ENDPOINT", "http://minio.internal:9000")
    monkeypatch.setenv("DEVELOPMENT_STORAGE_BUCKET", "acme")
    monkeypatch.setenv("DEVELOPMENT_STORAGE_PATH_STYLE", "false")
    config = await config_of(api)
    assert config["driver"] == "s3" and config["bucket"] == "acme"
    assert config["endpoint"] == "http://minio.internal:9000" and config["path_style"] is False
    assert config["region"] == "us-east-1"


async def test_one_variable_changes_only_that_setting(api, monkeypatch):
    monkeypatch.setenv("DEVELOPMENT_STORAGE_PREFIX", "tenants/acme")
    config = await config_of(api)
    assert config["prefix"] == "tenants/acme" and config["endpoint"] == "http://base:9000"


async def test_legacy_infra_storage_still_works_and_variables_win_over_it(api, monkeypatch, caplog):
    await api.environments("development", infra={"storage": {"endpoint": "http://old:9000", "bucket": "old"}})
    with caplog.at_level(logging.WARNING, logger="binx.storage"):
        config = await config_of(api)
    assert config["driver"] == "s3" and config["bucket"] == "old"
    assert "infra.storage is deprecated" in caplog.text
    monkeypatch.setenv("DEVELOPMENT_STORAGE_BUCKET", "new")
    config = await config_of(api)
    assert config["bucket"] == "new" and config["endpoint"] == "http://old:9000"


async def test_a_secret_reference_is_read_from_nesto(api, monkeypatch):
    monkeypatch.setenv("DEVELOPMENT_STORAGE_SECRET_KEY", "secret://S3_SECRET")
    monkeypatch.setenv("DEVELOPMENT_STORAGE_ACCESS_KEY", "secret://MISSING")
    monkeypatch.setenv("S3_SECRET", "from-env")
    config = await config_of(api)
    assert config["secret_key"] == "from-env" and config["access_key"] == ""
