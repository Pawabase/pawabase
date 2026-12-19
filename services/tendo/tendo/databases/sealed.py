"""Sealing a backup file so the storage that holds it can't read it.

Every project has its own key, derived from the installation's master key (HKDF), and every file gets a fresh key derived from that
with a random salt, so no two files share a key and a leaked file key opens one file. The file is cut into chunks of ``CHUNK``
bytes, each sealed with AES-256-GCM. A chunk's nonce is its number, and its authenticated data holds the header, the number and
whether it is the last: chunks can't be reordered, dropped, repeated or cut off at the end without the open failing.

Layout: ``b"PBKS"``, one version byte, the chunk size (4 bytes), the file's salt (16 bytes), then the sealed chunks, each
``len(chunk) + 16`` bytes (the last one may be shorter).

Losing the master key loses every backup sealed with it: it needs a safe copy of its own (the same as for stored secrets).
"""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"PBKS"
VERSION = 1
CHUNK = 1024 * 1024
TAG = 16
SALT = 16
HEADER = len(MAGIC) + 1 + 4 + SALT


class SealedError(Exception):
    """A file that is damaged, was cut short, was changed, or is not opened with the right key."""


def project_key(master_key: str, project_id: str) -> bytes:
    """The key every backup of one project is sealed with."""
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"pawabase-backup-v1",
        info=f"project:{project_id}".encode(),
    ).derive(master_key.encode())


def _file_key(key: bytes, salt: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=b"file").derive(key)


def _nonce(number: int) -> bytes:
    return b"\x00\x00\x00\x00" + struct.pack(">Q", number)


def _aad(header: bytes, number: int, last: bool) -> bytes:
    return header + struct.pack(">Q", number) + (b"\x01" if last else b"\x00")


def seal_file(source: Path, target: Path, key: bytes) -> tuple[str, int]:
    """Seal *source* into *target*. Answers the SHA-256 and size of what was written."""
    salt = os.urandom(SALT)
    header = MAGIC + bytes([VERSION]) + struct.pack(">I", CHUNK) + salt
    cipher = AESGCM(_file_key(key, salt))
    digest = hashlib.sha256(header)
    size = len(header)
    with source.open("rb") as reader, target.open("wb") as writer:
        writer.write(header)
        number = 0
        block = reader.read(CHUNK)
        while True:
            following = reader.read(CHUNK)
            last = not following
            sealed = cipher.encrypt(_nonce(number), block, _aad(header, number, last))
            writer.write(sealed)
            digest.update(sealed)
            size += len(sealed)
            if last:
                break
            block, number = following, number + 1
    return digest.hexdigest(), size


def open_file(source: Path, target: Path, key: bytes) -> int:
    """Open a sealed *source* into *target*. Answers the size written; raises :class:`SealedError` when anything is wrong."""
    with source.open("rb") as reader:
        header = reader.read(HEADER)
        if len(header) < HEADER or header[: len(MAGIC)] != MAGIC:
            raise SealedError("this is not a sealed backup")
        if header[len(MAGIC)] != VERSION:
            raise SealedError(f"unknown backup format version {header[len(MAGIC)]}")
        (chunk,) = struct.unpack(">I", header[len(MAGIC) + 1 : len(MAGIC) + 5])
        cipher = AESGCM(_file_key(key, header[-SALT:]))
        written = 0
        number = 0
        block = reader.read(chunk + TAG)
        with target.open("wb") as writer:
            while True:
                following = reader.read(chunk + TAG)
                last = not following
                try:
                    plain = cipher.decrypt(_nonce(number), block, _aad(header, number, last))
                except InvalidTag as error:
                    raise SealedError(
                        "the backup is damaged, was cut short, or the key is wrong"
                    ) from error
                writer.write(plain)
                written += len(plain)
                if last:
                    return written
                block, number = following, number + 1
