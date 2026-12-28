"""The sealed file: `Salted__`, an 8-byte salt, then AES-256-CBC/PKCS7 with key and iv from PBKDF2-HMAC-SHA256
(10 000 rounds, 48 bytes), as `openssl enc -aes-256-cbc -pbkdf2 -salt` writes and `openssl enc -d` reads.
Both halves stream. The passphrase is written nowhere; a wrong one and a damaged file read the same sentence.
"""

from __future__ import annotations

import os

from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.ciphers import Cipher, CipherContext, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

__all__ = ["BadSeal", "Opener", "Sealer", "HEADER_BYTES", "MIN_PASSPHRASE"]

MAGIC = b"Salted__"
SALT_BYTES = 8
HEADER_BYTES = len(MAGIC) + SALT_BYTES
ROUNDS = 10_000
#: The shortest passphrase a backup is sealed with: it is the only thing between the file and whoever finds it.
MIN_PASSPHRASE = 8


class BadSeal(ValueError):
    """The file did not open: not a sealed file, or not that passphrase, or damaged. The three are one answer on purpose."""


def _keys(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    raw = PBKDF2HMAC(algorithm=hashes.SHA256(), length=48, salt=salt, iterations=ROUNDS).derive(passphrase.encode("utf-8"))
    return raw[:32], raw[32:]


class Sealer:
    """Encrypts a stream: `header()` first, then `update` for each chunk, then `finish()`."""

    def __init__(self, passphrase: str, salt: bytes | None = None) -> None:
        self._salt = os.urandom(SALT_BYTES) if salt is None else salt
        key, iv = _keys(passphrase, self._salt)
        self._cipher = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        self._pad = padding.PKCS7(128).padder()

    def header(self) -> bytes:
        return MAGIC + self._salt

    def update(self, data: bytes) -> bytes:
        return self._cipher.update(self._pad.update(data))

    def finish(self) -> bytes:
        return self._cipher.update(self._pad.finalize()) + self._cipher.finalize()


class Opener:
    """Decrypts a stream: `update` with the file's bytes as they come, then `finish()`. Raises `BadSeal` when the header is not a sealed file's or the padding does not
    come out, which is what a wrong passphrase mostly looks like."""

    def __init__(self, passphrase: str) -> None:
        self._passphrase = passphrase
        self._head = b""
        self._cipher: CipherContext | None = None
        self._pad = padding.PKCS7(128).unpadder()

    def update(self, data: bytes) -> bytes:
        if self._cipher is None:
            self._head += data
            if len(self._head) < HEADER_BYTES:
                return b""
            head, data, self._head = self._head[:HEADER_BYTES], self._head[HEADER_BYTES:], b""
            if head[: len(MAGIC)] != MAGIC:
                raise BadSeal("not a sealed file")
            key, iv = _keys(self._passphrase, head[len(MAGIC):])
            self._cipher = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        try:
            return self._pad.update(self._cipher.update(data))
        except ValueError:
            raise BadSeal("did not open") from None

    def finish(self) -> bytes:
        if self._cipher is None:
            raise BadSeal("not a sealed file")
        try:
            return self._pad.update(self._cipher.finalize()) + self._pad.finalize()
        except ValueError:
            raise BadSeal("did not open") from None
