"""Password hashes from other platforms, kept so people sign in with the password they already have.

bcrypt (Supabase; Appwrite's ``bcrypt``) and argon2 (Appwrite's default) are stored as they are: Pawabase checks those
already. The rest of Appwrite's algorithms are stored as ``pbimport$<base64 JSON>`` — the algorithm, its options and the
hash — and checked here. A successful sign-in replaces any of these with Pawabase's own hash (see :func:`needs_upgrade`),
so they fade out as people come back.

The Appwrite formats follow Appwrite's documented ``users.create*`` options (``passwordSalt``, ``passwordCpu``, …). They
have been checked against hashes made the same way here, not against an export from a real Appwrite server.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PREFIX = "pbimport$"

_NATIVE = ("$2a$", "$2b$", "$2x$", "$2y$", "$argon2i$", "$argon2d$", "$argon2id$")


def is_native(stored: str) -> bool:
    """Whether Pawabase checks *stored* without help."""
    return stored.startswith(_NATIVE)


def needs_upgrade(stored: str) -> bool:
    """Whether a successful sign-in should replace *stored* with Pawabase's own hash."""
    return stored.startswith(PREFIX)


def encode(algorithm: str, hash_value: str, options: dict[str, Any] | None = None) -> str:
    body = json.dumps({"a": algorithm, "h": hash_value, "o": options or {}}, separators=(",", ":"))
    return PREFIX + base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")


def decode(stored: str) -> dict[str, Any] | None:
    if not stored.startswith(PREFIX):
        return None
    body = stored[len(PREFIX) :]
    try:
        return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, binascii.Error):
        return None


def _b64(value: Any) -> bytes:
    text = str(value or "")
    return base64.b64decode(text + "=" * (-len(text) % 4))


def _same(a: bytes | str, b: bytes | str) -> bool:
    if isinstance(a, str):
        a = a.encode()
    if isinstance(b, str):
        b = b.encode()
    return hmac.compare_digest(a, b)


_SHA = {
    "sha1": "sha1",
    "sha224": "sha224",
    "sha256": "sha256",
    "sha384": "sha384",
    "sha512": "sha512",
    "sha512/224": "sha512_224",
    "sha512/256": "sha512_256",
    "sha3-224": "sha3_224",
    "sha3-256": "sha3_256",
    "sha3-384": "sha3_384",
    "sha3-512": "sha3_512",
}


def _firebase_scrypt(password: str, options: dict[str, Any], expected: str) -> bool:
    """Firebase's modified scrypt (Appwrite's ``scryptMod``): scrypt the password with salt+separator, then AES-256-CTR
    encrypt the signer key with the result; the hash is that ciphertext in base64."""
    salt = _b64(options.get("salt")) + _b64(options.get("saltSeparator"))
    signer = _b64(options.get("signerKey"))
    rounds = int(options.get("rounds") or options.get("r") or 8)
    mem_cost = int(options.get("memoryCost") or options.get("memCost") or 14)
    key = hashlib.scrypt(
        password.encode(), salt=salt, n=1 << mem_cost, r=rounds, p=1, dklen=32, maxmem=1 << 30
    )
    encryptor = Cipher(algorithms.AES(key), modes.CTR(b"\x00" * 16)).encryptor()
    made = encryptor.update(signer) + encryptor.finalize()
    return _same(base64.b64encode(made), str(expected).encode())


_ITOA64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _phpass_encode(data: bytes, count: int) -> str:
    out, i = [], 0
    while i < count:
        value = data[i]
        i += 1
        out.append(_ITOA64[value & 0x3F])
        if i < count:
            value |= data[i] << 8
        out.append(_ITOA64[(value >> 6) & 0x3F])
        if i >= count:
            break
        i += 1
        if i < count:
            value |= data[i] << 16
        out.append(_ITOA64[(value >> 12) & 0x3F])
        if i >= count:
            break
        i += 1
        out.append(_ITOA64[(value >> 18) & 0x3F])
    return "".join(out)


def _phpass(password: str, setting: str) -> str:
    """The portable phpass hash (``$P$`` / ``$H$``, WordPress and phpBB) of *password* with *setting*'s cost and salt."""
    if len(setting) < 12 or setting[:3] not in ("$P$", "$H$"):
        return "*"
    count_log2 = _ITOA64.find(setting[3])
    if not 7 <= count_log2 <= 30:
        return "*"
    salt = setting[4:12].encode()
    digest = hashlib.md5(salt + password.encode()).digest()  # noqa: S324 - the format is MD5
    for _ in range(1 << count_log2):
        digest = hashlib.md5(digest + password.encode()).digest()  # noqa: S324
    return setting[:12] + _phpass_encode(digest, 16)


def verify(password: str, stored: str) -> bool:
    """Check *password* against an imported hash. False for a malformed one or an algorithm not known here."""
    data = decode(stored)
    if not data or not password:
        return False
    algorithm = str(data.get("a") or "").lower()
    expected = str(data.get("h") or "")
    options = dict(data.get("o") or {})
    try:
        if algorithm == "md5":
            return _same(hashlib.md5(password.encode()).hexdigest(), expected.lower())  # noqa: S324 - verifying old hashes
        if algorithm == "sha":
            name = _SHA.get(str(options.get("version") or "sha256").lower())
            if name is None:
                return False
            return _same(hashlib.new(name, password.encode()).hexdigest(), expected.lower())
        if algorithm == "phpass":
            return _same(_phpass(password, expected), expected)
        if algorithm == "scrypt":
            made = hashlib.scrypt(
                password.encode(),
                salt=str(options.get("salt") or "").encode(),
                n=int(options.get("costCpu") or 16384),
                r=int(options.get("costMemory") or 8),
                p=int(options.get("costParallel") or 1),
                dklen=int(options.get("length") or 64),
                maxmem=1 << 30,
            )
            return _same(made.hex(), expected.lower())
        if algorithm == "scryptmod":
            return _firebase_scrypt(password, options, expected)
    except (ValueError, TypeError, binascii.Error):
        return False
    return False


def from_appwrite(user: dict[str, Any]) -> tuple[str, str]:
    """An Appwrite user's stored password as Pawabase keeps it, and a note when it can't be kept ("" otherwise).

    Appwrite lists ``password`` (the hash), ``hash`` (the algorithm) and ``hashOptions``.
    """
    value = user.get("password")
    if not value:
        return "", ""
    value = str(value)
    algorithm = str(user.get("hash") or "").lower()
    options = user.get("hashOptions") or {}
    if not isinstance(options, dict):
        options = {}
    if algorithm in ("argon2", "bcrypt") or is_native(value):
        return value, ""
    if algorithm in ("md5", "sha", "phpass", "scrypt", "scryptmod"):
        return encode(algorithm, value, options), ""
    return (
        "",
        f"password hash type {algorithm or 'unknown'} can't be checked: they will reset their password",
    )
