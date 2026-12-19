"""Secrets are sealed for their environment, and everything that copies one re-seals it.

Re-sealing webhook and inbound-hook secrets on a promotion or a copy is nesto control's, with hustl's hooks, and is tested there.
"""

import pytest
from cryptography.fernet import InvalidToken

from nesto.delivery.secrets.models import Secret
from nesto.delivery.secrets.reseal import reseal
from nesto.delivery.state import box_of

ENV = "/platform/v1/envs/development"


async def test_a_stored_secret_is_sealed_for_its_environment(api):
    await api.studio.put(f"{ENV}/secrets/API_TOKEN", json={"value": "tok_123"})
    row = await Secret.get(name="API_TOKEN")
    box = box_of(api.nesto)
    assert box.is_bound(row.ciphertext)
    with pytest.raises(InvalidToken):
        box.open(row.ciphertext, "staging")
    assert (await api.state("development")).secret_values["API_TOKEN"] == "tok_123"


async def test_a_secret_sealed_before_environments_had_keys_still_loads(api):
    await Secret.create(env="development", name="OLD_STYLE", ciphertext=box_of(api.nesto).seal("from-before"))
    assert (await api.state("development")).secret_values["OLD_STYLE"] == "from-before"


async def test_a_ciphertext_copied_into_another_environment_is_not_read(api):
    """Moving a row between environments, the mistake being guarded against."""
    await api.studio.put(f"{ENV}/secrets/API_TOKEN", json={"value": "tok_123"})
    row = await Secret.get(name="API_TOKEN")
    await Secret.create(env="production", name="API_TOKEN", ciphertext=row.ciphertext)
    assert "API_TOKEN" not in (await api.state("production")).secret_values  # refused, not decrypted with the wrong key


async def test_reseal_binds_legacy_values_and_is_safe_to_repeat(api):
    box = box_of(api.nesto)
    legacy = box.seal("from-before")
    await Secret.create(env="development", name="OLD", ciphertext=legacy)
    await Secret.create(env="development", name="UNREADABLE", ciphertext="not-a-ciphertext")

    preview = await reseal(box, dry_run=True)
    assert preview["Secret"]["sealed"] == 1 and preview["Secret"]["unreadable"] == 1
    assert (await Secret.get(name="OLD")).ciphertext == legacy  # a dry run changes nothing

    done = await reseal(box)
    assert done["Secret"]["sealed"] == 1
    assert box.open((await Secret.get(name="OLD")).ciphertext, "development") == "from-before"
    again = await reseal(box)
    assert again["Secret"]["sealed"] == 0 and again["Secret"]["already_bound"] >= 1
    assert (await Secret.get(name="UNREADABLE")).ciphertext == "not-a-ciphertext"


# ── reading one, as the instance's services do ───────────────────────────


async def test_a_service_reads_a_value_with_the_secret_key_only(api):
    await api.studio.put(f"{ENV}/secrets/API_TOKEN", json={"value": "tok_123"})
    assert await api.studio.get("/env/v1/secrets/API_TOKEN/value") == {"value": "tok_123"}
    elsewhere = await api.http.get("/env/v1/secrets/API_TOKEN/value", headers=api.kessi.headers(secret=True, env="production"))
    assert elsewhere.status_code == 404
    assert (await api.http.get("/env/v1/secrets/API_TOKEN/value", headers=api.user_headers())).status_code in (401, 403)
    listed = (await api.studio.get(f"{ENV}/secrets"))["data"]
    assert "tok_123" not in str(listed)
