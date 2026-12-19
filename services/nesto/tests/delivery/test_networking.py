"""Custom domains: management and verification."""

import pytest

from nesto.delivery.domains import service as networking

ENV = "/platform/v1/envs/development"


async def test_a_domain_is_verified_by_its_txt_record(api, monkeypatch):
    domain = await api.studio.post(f"{ENV}/domains", json={"hostname": "API.Acme.com."})
    assert domain["hostname"] == "api.acme.com" and domain["status"] == "pending"
    assert domain["record"]["name"] == "_pawabase.api.acme.com"
    assert await networking.verified_domains() == {}

    async def none(name):
        return ["v=spf1 -all"]

    monkeypatch.setattr(networking, "txt_records", none)
    failed = await api.studio.post(f"{ENV}/domains/{domain['id']}/verify")
    assert failed["status"] == "failed" and "found: v=spf1" in failed["last_error"]

    async def right(name):
        assert name == "_pawabase.api.acme.com"
        return [domain["record"]["value"]]

    monkeypatch.setattr(networking, "txt_records", right)
    ok = await api.studio.post(f"{ENV}/domains/{domain['id']}/verify")
    assert ok["status"] == "verified" and ok["verified_at"]
    assert await networking.verified_domains() == {"api.acme.com": "development"}

    async def broken(name):
        raise OSError("no route")

    monkeypatch.setattr(networking, "txt_records", broken)
    again = await api.studio.post(f"{ENV}/domains/{domain['id']}/verify")
    assert again["status"] == "verified" and "lookup failed" in again["last_error"]


async def test_hostnames_are_checked_and_unique(api):
    for bad in ("localhost", "10.0.0.1", "-bad.example.com", "has space.com"):
        with pytest.raises(Exception) as refused:
            await api.studio.post(f"{ENV}/domains", json={"hostname": bad})
        assert "422" in str(refused.value)
    await api.studio.post(f"{ENV}/domains", json={"hostname": "a.example.com"})
    with pytest.raises(Exception) as dup:
        await api.studio.post(f"{ENV}/domains", json={"hostname": "a.example.com"})
    assert "409" in str(dup.value)
