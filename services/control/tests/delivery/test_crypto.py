import pytest
from cryptography.fernet import InvalidToken

from control.delivery.secrets.sealing import SecretBox

MASTER = "a-master-key-of-reasonable-length-0123456789"


def test_a_sealed_value_opens_again():
    box = SecretBox(MASTER)
    sealed = box.seal("hunter2")
    assert sealed != "hunter2"
    assert box.open(sealed) == "hunter2"


def test_a_different_master_key_opens_nothing():
    sealed = SecretBox(MASTER).seal("hunter2")
    with pytest.raises(InvalidToken):
        SecretBox("another-master-key-of-reasonable-length").open(sealed)
