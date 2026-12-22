"""New passwords cost what the settings say, and old ones keep working."""

from idhub.platform.crypto import passwords


async def test_new_passwords_use_the_configured_cost_and_old_hashes_still_verify():
    hasher = passwords.Hasher(size=1, wait=1.0, rounds=4)
    fresh = await hasher.make("Passw0rd!x")
    assert fresh.startswith("$2b$04$") and await hasher.check("Passw0rd!x", fresh)
    assert not await hasher.check("wrong", fresh)
    twelve = passwords._make("Passw0rd!x")  # what earlier versions stored
    assert twelve.startswith("$2b$12$") and await hasher.check("Passw0rd!x", twelve)
    hasher.close()


def test_hashing_threads_are_shared_between_server_processes(monkeypatch):
    monkeypatch.setattr(passwords, "cpus", lambda: 16)
    monkeypatch.setenv("WEB_CONCURRENCY", "3")
    assert passwords.Hasher().size == 2  # half the CPUs in all, split three ways
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    assert passwords.Hasher().size == 8
