"""Configuration comes from environment variables: `<ENV>_<KEY>` first, `PAWABASE_<KEY>` second.

Older installs kept database and storage settings on the environment (`infra`). Those keep
working, deprecated, and an environment variable beats them. Mail is the one exception: it
is read from the environment only.
"""

import logging

import pytest

ENV = "/platform/v1/envs/development"


async def state_of(api, env="development"):
    api.platform.envs.forget(env)
    return await api.platform.state(env)


# ── data ─────────────────────────────────────────────────────────────────


async def test_the_default_data_database_is_one_per_environment(api):
    state = await state_of(api)
    assert state.database_url().endswith("/development.db")


async def test_an_environment_variable_sets_the_data_database(api, monkeypatch, tmp_path):
    monkeypatch.setenv("DEVELOPMENT_DATA_URL", f"sqlite://{tmp_path}/own.db")
    assert (await state_of(api)).database_url() == f"sqlite://{tmp_path}/own.db"


async def test_legacy_infra_database_url_still_works_and_is_deprecated(api, tmp_path, caplog):
    await api.studio.patch(ENV, json={"infra": {"database_url": f"sqlite://{tmp_path}/legacy.db"}})
    with caplog.at_level(logging.WARNING, logger="pawabase.api"):
        url = (await state_of(api)).database_url()
    assert url == f"sqlite://{tmp_path}/legacy.db"
    assert "infra.database_url is deprecated" in caplog.text
    assert "DEVELOPMENT_DATA_URL" in caplog.text


async def test_an_environment_variable_beats_legacy_infra(api, monkeypatch, tmp_path):
    await api.studio.patch(ENV, json={"infra": {"database_url": f"sqlite://{tmp_path}/legacy.db"}})
    monkeypatch.setenv("DEVELOPMENT_DATA_URL", f"sqlite://{tmp_path}/new.db")
    assert (await state_of(api)).database_url() == f"sqlite://{tmp_path}/new.db"


# ── storage ──────────────────────────────────────────────────────────────


async def test_storage_defaults_to_the_platform_default(api):
    config = api.platform.storage._config(await state_of(api))
    assert config["driver"] == "local"


async def test_storage_variables_are_laid_over_the_default(api, monkeypatch):
    monkeypatch.setenv("DEVELOPMENT_STORAGE_ENDPOINT", "http://minio.internal:9000")
    monkeypatch.setenv("DEVELOPMENT_STORAGE_BUCKET", "acme")
    monkeypatch.setenv("DEVELOPMENT_STORAGE_ACCESS_KEY", "ak")
    monkeypatch.setenv("DEVELOPMENT_STORAGE_SECRET_KEY", "sk")
    monkeypatch.setenv("DEVELOPMENT_STORAGE_PATH_STYLE", "false")
    config = api.platform.storage._config(await state_of(api))
    assert config["driver"] == "s3"  # an endpoint on a local-by-default deployment means S3
    assert config["bucket"] == "acme"
    assert config["endpoint"] == "http://minio.internal:9000"
    assert config["path_style"] is False
    assert config.get("region", "us-east-1") == "us-east-1"  # what the driver uses when it is unset


async def test_one_storage_variable_changes_only_that_setting(api, monkeypatch):
    monkeypatch.setenv("DEVELOPMENT_STORAGE_PREFIX", "tenants/acme")
    config = api.platform.storage._config(await state_of(api))
    assert config["driver"] == "local" and config["prefix"] == "tenants/acme"


async def test_legacy_infra_storage_still_works_and_variables_win_over_it(api, monkeypatch, caplog):
    await api.studio.patch(
        ENV, json={"infra": {"storage": {"endpoint": "http://old:9000", "bucket": "old"}}}
    )
    with caplog.at_level(logging.WARNING, logger="pawabase.api"):
        config = api.platform.storage._config(await state_of(api))
    assert config["driver"] == "s3" and config["bucket"] == "old"
    assert "infra.storage is deprecated" in caplog.text
    monkeypatch.setenv("DEVELOPMENT_STORAGE_BUCKET", "new")
    config = api.platform.storage._config(await state_of(api))
    assert config["bucket"] == "new" and config["endpoint"] == "http://old:9000"


# ── mail ─────────────────────────────────────────────────────────────────


async def test_mail_is_suppressed_until_a_host_is_configured(api):
    config = api.platform.mail._config(await state_of(api))
    assert config.suppress_send is True


async def test_mail_comes_from_the_environment_variables(api, monkeypatch):
    monkeypatch.setenv("PAWABASE_MAIL_HOST", "smtp.global.example")
    monkeypatch.setenv("PAWABASE_MAIL_FROM", "hello@global.example")
    api.platform.settings.mail_host = "smtp.global.example"
    api.platform.settings.mail_from = "hello@global.example"
    config = api.platform.mail._config(await state_of(api))
    assert (config.smtp_host, config.default_from, config.suppress_send) == (
        "smtp.global.example",
        "hello@global.example",
        False,
    )
    assert config.smtp_port == 587 and config.use_tls is True and config.use_ssl is False


async def test_an_environments_mail_variables_beat_the_global_ones(api, monkeypatch):
    api.platform.settings.mail_host = "smtp.global.example"
    monkeypatch.setenv("DEVELOPMENT_MAIL_HOST", "smtp.dev.example")
    monkeypatch.setenv("DEVELOPMENT_MAIL_PORT", "465")
    monkeypatch.setenv("DEVELOPMENT_MAIL_USERNAME", "dev-user")
    monkeypatch.setenv("DEVELOPMENT_MAIL_PASSWORD", "dev-pass")
    config = api.platform.mail._config(await state_of(api))
    assert config.smtp_host == "smtp.dev.example" and config.smtp_port == 465
    assert config.use_ssl is True and config.use_tls is False
    assert (config.smtp_username, config.smtp_password) == ("dev-user", "dev-pass")


async def test_mail_suppress_stops_sending_even_with_a_host(api, monkeypatch):
    monkeypatch.setenv("DEVELOPMENT_MAIL_HOST", "smtp.dev.example")
    monkeypatch.setenv("DEVELOPMENT_MAIL_SUPPRESS", "true")
    assert api.platform.mail._config(await state_of(api)).suppress_send is True


async def test_a_password_can_name_one_of_the_environments_secrets(api, monkeypatch):
    await api.studio.put(f"{ENV}/secrets/SMTP_PASSWORD", json={"value": "from-the-vault"})
    monkeypatch.setenv("DEVELOPMENT_MAIL_HOST", "smtp.dev.example")
    monkeypatch.setenv("DEVELOPMENT_MAIL_PASSWORD", "secret://SMTP_PASSWORD")
    assert api.platform.mail._config(await state_of(api)).smtp_password == "from-the-vault"


async def test_a_provider_saved_in_studio_beats_the_variables(api, monkeypatch):
    """An environment brings its own provider; variables are only the fallback."""
    monkeypatch.setenv("DEVELOPMENT_MAIL_HOST", "smtp.variable.example")
    await api.studio.patch(
        ENV,
        json={
            "infra": {
                "mail": {"host": "smtp.saved.example", "port": 465, "from": "hi@saved.example"}
            }
        },
    )
    config = api.platform.mail._config(await state_of(api))
    assert (config.smtp_host, config.smtp_port, config.default_from) == (
        "smtp.saved.example",
        465,
        "hi@saved.example",
    )
    assert config.use_ssl is True and config.suppress_send is False
    described = await api.studio.get(f"{ENV}/mail/config")
    assert described["source"] == "saved" and described["configured"] is True


# ── limits ───────────────────────────────────────────────────────────────


async def test_a_limit_is_the_environments_own_or_the_deployments(api, monkeypatch):
    assert api.platform.limit("development", "MAX_USERS", 7) == 7
    monkeypatch.setenv("DEVELOPMENT_MAX_USERS", "3")
    assert api.platform.limit("development", "MAX_USERS", 7) == 3
    assert api.platform.limit("staging", "MAX_USERS", 7) == 7


async def test_usage_reports_the_limits_an_environment_runs_under(api, monkeypatch):
    monkeypatch.setenv("DEVELOPMENT_MAX_USERS", "12")
    monkeypatch.setenv("DEVELOPMENT_MAX_UPLOAD_BYTES", "2048")
    monkeypatch.setenv("DEVELOPMENT_MAX_API_KEYS_PER_ENVIRONMENT", "4")
    own = await api.studio.get("/platform/v1/usage", params={"env": "development"})
    assert (own["users"]["limit"], own["uploads"]["limit"], own["api_keys"]["limit"]) == (
        12,
        2048,
        4,
    )
    await api.studio.post(f"{ENV}/keys", json={"name": "counted", "role": "secret"})
    counted = await api.studio.get("/platform/v1/usage", params={"env": "development"})
    assert counted["api_keys"]["used"] >= 1  # the count was always 0 before `env` was read properly
    overall = await api.studio.get("/platform/v1/usage")
    assert overall["users"]["limit"] == api.platform.settings.max_users
    assert overall["uploads"]["limit"] == api.platform.settings.max_upload_bytes


async def test_the_key_limit_applies_per_environment(api, monkeypatch):
    from pawabase_server.core.clients import ServiceError

    monkeypatch.setenv("DEVELOPMENT_MAX_API_KEYS_PER_ENVIRONMENT", "1")
    first = await api.studio.post(f"{ENV}/keys", json={"name": "one", "role": "secret"})
    assert first["key"]
    with pytest.raises(ServiceError) as caught:
        await api.studio.post(f"{ENV}/keys", json={"name": "two", "role": "secret"})
    assert caught.value.status in (403, 409, 422)


# ── moving old settings over ─────────────────────────────────────────────


def test_export_prints_what_an_old_install_stored_as_variables():
    from pawabase_server.environments.export_config import render

    lines = render(
        [
            (
                "production",
                {
                    "database_url": "postgres://u:p@db/prod",
                    "storage": {
                        "endpoint": "http://minio:9000",
                        "bucket": "acme prod",
                        "access_key": "AK",
                        "path_style": True,
                        "unknown_field": "skipped",
                    },
                    "mail": {
                        "host": "smtp.example.com",
                        "port": 465,
                        "password": "secret://MAIL_SMTP_PASSWORD",
                        "use_ssl": True,
                        "from": "Acme <hi@acme.test>",
                    },
                },
            ),
            ("staging", {}),
            ("my-env", {"database_url": "sqlite:///x.db"}),
        ]
    )
    assert lines == [
        "# environment: production",
        "PRODUCTION_DATA_URL=postgres://u:p@db/prod",
        "PRODUCTION_STORAGE_ENDPOINT=http://minio:9000",
        'PRODUCTION_STORAGE_BUCKET="acme prod"',
        "PRODUCTION_STORAGE_ACCESS_KEY=AK",
        "PRODUCTION_STORAGE_PATH_STYLE=true",
        "PRODUCTION_MAIL_HOST=smtp.example.com",
        "PRODUCTION_MAIL_PORT=465",
        "PRODUCTION_MAIL_PASSWORD=secret://MAIL_SMTP_PASSWORD",
        "PRODUCTION_MAIL_USE_SSL=true",
        'PRODUCTION_MAIL_FROM="Acme <hi@acme.test>"',
        "",
        "# environment: my-env",
        "MY_ENV_DATA_URL=sqlite:///x.db",
        "",
    ]


async def test_the_exported_variables_configure_the_environment_the_same_way(api, monkeypatch):
    """What `export_config` prints is exactly what the platform reads back."""
    from pawabase_server.environments.export_config import render

    old = {"mail": {"host": "smtp.old.example", "port": 465, "from": "old@example.com"}}
    for line in render([("development", old)]):
        if "=" in line and not line.startswith("#"):
            name, value = line.split("=", 1)
            monkeypatch.setenv(name, value.strip('"'))
    config = api.platform.mail._config(await state_of(api))
    assert (config.smtp_host, config.smtp_port, config.default_from) == (
        "smtp.old.example",
        465,
        "old@example.com",
    )


# ── what the API accepts ─────────────────────────────────────────────────


async def test_mail_can_be_stored_on_an_environment(api):
    answer = await api.studio.patch(ENV, json={"infra": {"mail": {"host": "smtp.example.com"}}})
    assert answer["infra"]["mail"]["host"] == "smtp.example.com"


async def test_database_and_storage_infra_are_still_accepted_and_flagged(api, tmp_path):
    saved = await api.studio.patch(
        ENV, json={"infra": {"database_url": f"sqlite://{tmp_path}/x.db"}}
    )
    assert saved["infra"]["database_url"].endswith("x.db")
    assert saved["deprecations"] == ["infra.database_url is deprecated: set DEVELOPMENT_DATA_URL"]


async def test_a_saved_provider_can_be_cleared(api):
    await api.studio.patch(ENV, json={"infra": {"mail": {"host": "smtp.example.com"}}})
    await api.studio.patch(ENV, json={"infra": {"mail": None}})
    assert (await api.studio.get(f"{ENV}/mail/config"))["configured"] is False


async def test_a_name_that_would_read_another_environments_variables_is_refused(api):
    from pawabase_server.core.clients import ServiceError

    await api.studio.post("/platform/v1/envs", json={"name": "my-env"})
    for name in ("my_env", "pawabase"):
        with pytest.raises(ServiceError) as caught:
            await api.studio.post("/platform/v1/envs", json={"name": name})
        assert caught.value.status == 422, name
    ok = await api.studio.post("/platform/v1/envs", json={"name": "staging"})
    assert ok["name"] == "staging"


async def test_startup_audit_reports_leftovers_and_typos(api, monkeypatch, caplog):
    from pawabase_server.db.models import Environment

    environment = await Environment.get(name="development")
    environment.infra = {"database_url": "sqlite:///x.db", "mail": {"host": "h"}}
    await environment.save()
    monkeypatch.setenv("DEVELOPMENT_STORAGE_BUKET", "typo")
    api.platform._deprecations.clear()
    with caplog.at_level(logging.WARNING, logger="pawabase.api"):
        await api.platform.audit_configuration()
    assert "infra.database_url is deprecated" in caplog.text
    assert "infra.mail is no longer read" in caplog.text
    assert "DEVELOPMENT_STORAGE_BUKET" in caplog.text


# ── what Studio is told ──────────────────────────────────────────────────


async def test_the_mail_setup_says_where_each_part_comes_from(api, monkeypatch):
    api.platform.settings.mail_host = "smtp.global.example"
    monkeypatch.setenv("DEVELOPMENT_MAIL_FROM", "dev@example.com")
    monkeypatch.setenv("DEVELOPMENT_MAIL_PASSWORD", "never-shown")
    described = await api.studio.get(f"{ENV}/mail/config")
    rows = {row["setting"]: row for row in described["settings"]}
    # Only the deployment's server is set: the environment sends through Pawabase mail, whose server and login it never sees.
    assert (
        described["configured"] is True
        and described["suppressed"] is False
        and described["provider"] == "pawabase"
    )
    assert (rows["host"]["value"], rows["host"]["source"]) == ("Pawabase mail", "pawabase")
    assert (rows["port"]["value"], rows["port"]["source"]) == (None, "pawabase")
    assert (rows["from"]["value"], rows["from"]["source"]) == ("dev@example.com", "environment")
    assert rows["from"]["variable"] == "DEVELOPMENT_MAIL_FROM"
    assert rows["from"]["global_variable"] == "PAWABASE_MAIL_FROM"
    assert "smtp.global.example" not in str(described) and "never-shown" not in str(described)

    # Its own server, from variables: each part says where it came from.
    monkeypatch.setenv("DEVELOPMENT_MAIL_HOST", "smtp.dev.example")
    described = await api.studio.get(f"{ENV}/mail/config")
    rows = {row["setting"]: row for row in described["settings"]}
    assert described["provider"] == "own"
    assert (rows["host"]["value"], rows["host"]["source"]) == ("smtp.dev.example", "environment")
    assert rows["port"]["source"] == "default" and rows["port"]["value"] == 587
    assert rows["password"]["value"] is True  # whether one is set, never what it is
    assert "never-shown" not in str(described)
    assert described["environment_prefix"] == "DEVELOPMENT_MAIL_"


async def test_with_no_host_the_mail_setup_is_unconfigured(api):
    described = await api.studio.get(f"{ENV}/mail/config")
    assert described["configured"] is False and described["suppressed"] is True
    assert described["source"] == "none"


async def test_the_overview_reflects_variables_not_only_stored_settings(api, monkeypatch, tmp_path):
    before = (await api.studio.get(f"{ENV}/overview"))["infrastructure"]
    assert before["database"] == "platform default" and before["mail"].startswith("suppressed")
    monkeypatch.setenv("DEVELOPMENT_DATA_URL", f"sqlite://{tmp_path}/own.db")
    monkeypatch.setenv("DEVELOPMENT_MAIL_HOST", "smtp.dev.example")
    monkeypatch.setenv("DEVELOPMENT_STORAGE_DRIVER", "memory")
    api.platform.envs.forget("development")
    after = (await api.studio.get(f"{ENV}/overview"))["infrastructure"]
    assert after["database"] == "configured"
    assert after["mail"] == "configured" and after["storage"] == "memory"
    database = await api.studio.get(f"{ENV}/database")
    assert database["configured"] is True


async def test_configuration_reports_each_value_with_its_source(api, monkeypatch, tmp_path):
    api.platform.settings.max_users = 100
    monkeypatch.setenv("DEVELOPMENT_MAX_UPLOAD_BYTES", "4096")
    monkeypatch.setenv("DEVELOPMENT_STORAGE_PREFIX", "acme")
    monkeypatch.setenv("DEVELOPMENT_DATA_URL", f"sqlite://{tmp_path}/own.db")
    api.platform.envs.forget("development")
    report = await api.studio.get(f"{ENV}/configuration")
    assert report["database"] == {"source": "environment", "variable": "DEVELOPMENT_DATA_URL"}
    assert report["storage"]["source"] == "environment" and report["storage"]["driver"] == "local"
    limits = {row["key"]: row for row in report["limits"]}
    assert (limits["MAX_UPLOAD_BYTES"]["value"], limits["MAX_UPLOAD_BYTES"]["source"]) == (
        "4096",
        "environment",
    )
    assert (limits["MAX_USERS"]["value"], limits["MAX_USERS"]["source"]) == (100, "deployment")
    assert "DAILY_REQUEST_LIMIT" not in limits  # gateway policies belong to projects
    assert "RATE_LIMIT" not in limits
    assert limits["MAX_USERS"]["variable"] == "DEVELOPMENT_MAX_USERS"
    assert report["variables"] == {
        "environment_prefix": "DEVELOPMENT_",
        "global_prefix": "PAWABASE_",
    }


async def test_configuration_flags_values_still_stored_on_the_environment(api, tmp_path):
    await api.studio.patch(ENV, json={"infra": {"database_url": f"sqlite://{tmp_path}/legacy.db"}})
    api.platform.envs.forget("development")
    report = await api.studio.get(f"{ENV}/configuration")
    assert report["database"]["source"] == "stored"
    assert report["storage"]["source"] == "default"
