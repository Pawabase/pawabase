import pytest
from sillo.exceptions import HTTPException

from control.control.environments.env_settings import validate


def test_normalises_platform_keys():
    out = validate(
        {
            "cors_origins": ["https://b.example/", "https://a.example", "https://a.example"],
            "ip_allowlist": ["10.0.0.5", "10.0.0.0/8"],
            "currency": "ngn",
            "timezone": "Africa/Lagos",
            "locale": "en-NG",
            "maintenance": {"enabled": True, "message": " Back soon "},
            "tax_rate": 7.5,
            "old_key": None,
        }
    )
    assert out["cors_origins"] == ["https://a.example", "https://b.example"]
    assert out["ip_allowlist"] == ["10.0.0.0/8", "10.0.0.5/32"]
    assert out["currency"] == "NGN"
    assert out["maintenance"] == {
        "enabled": True,
        "message": "Back soon",
        "retry_after": 300,
        "allow_secret_keys": True,
    }
    assert out["tax_rate"] == 7.5 and out["old_key"] is None


@pytest.mark.parametrize(
    "patch",
    [
        {"cors_origins": ["https://a.example/path"]},
        {"cors_origins": ["*"]},
        {"ip_allowlist": ["not-an-ip"]},
        {"timezone": "Mars/Base"},
        {"currency": "naira"},
        {"locale": "english"},
        {"maintenance": {"retry_after": 0}},
        {"deletion_pending": True},
        {"bad key": 1},
    ],
)
def test_rejects_invalid(patch):
    with pytest.raises(HTTPException) as caught:
        validate(patch)
    assert caught.value.status_code == 422


def test_patch_validates_and_saves():
    saved = validate({"currency": "ghs", "maintenance": {"enabled": True}})
    assert saved["currency"] == "GHS"
    assert saved["maintenance"]["retry_after"] == 300
    with pytest.raises(HTTPException) as err:
        validate({"ip_allowlist": ["nope"]})
    assert err.value.status_code == 422 and "ip_allowlist" in str(err.value.detail)
    cleared = validate({"currency": None})
    assert cleared["currency"] is None
