"""The owner's account (a username and a password), held where every other credential is.

The one home for the custody argument. A password verifier is a credential: whatever can rewrite it
can make any password match. The door's database is on the `state` volume, which the room mounts
read-write; the vault is mounted in one container (`docker-compose.yml`), this one. The door gets
back yes or no and, on yes, the session salt (`hostd/server.py`), never the verifier.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import secrets
import threading

from hostd import secrets as secrets_mod


__all__ = ["ACCOUNT_ENTRY", "MIN_PASSWORD", "SCRYPT_N", "SCRYPT_R", "SCRYPT_P",
           "SALT_BYTES", "AccountRefused", "status", "put", "verify"]

#: One account per instance, so the entry has a fixed name and the username is never a path segment
#: (`vault._safe_segment` would refuse a separator or leading dot).
ACCOUNT_ENTRY = "owner"

#: scrypt's cost: 128 * N * r bytes, 16 MiB, under OpenSSL's 32 MiB default, so `maxmem` stays put.
#: Lower than the vault's 2**15 on purpose: that runs once per process, this on every login, and 2**15
#: through the standard library exceeds its memory limit. The parameters are stored in the record, so
#: raising them later affects new passwords only.
SCRYPT_N = 2 ** 14
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16

#: The floor, and the only password rule: length does not push people to `Passw0rd!`; composition rules are theatre.
MIN_PASSWORD = 8


#: One writer at a time, here where the record is: `put(if_absent=True)` is read-then-write, and the
#: first account can be made from the browser with no credential, so two racing creates could both
#: read "no account". A lock in the door would not cover another client.
_WRITING = threading.Lock()


class AccountExists(Exception):
    """A create was asked for with `if_absent` and there is already an account: instance state, answered 409 (not
    `AccountRefused`'s 400)."""


class AccountRefused(ValueError):
    """The request was well-formed HTTP and not a usable account."""


def _store():
    """The vault, resolved per call — `hostd/secrets.provider` says why."""
    return secrets_mod.provider()


def _hash(password: str, salt: bytes, *, n: int, r: int, p: int) -> str:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt,
                          n=n, r=r, p=p, dklen=32).hex()


def _held() -> dict | None:
    """The record, or None when there is no account. A vault that cannot be OPENED raises:
    that is a different fact, and the door draws a different screen for it."""
    return _store().get(secrets_mod.ACCOUNT_MOUNT, ACCOUNT_ENTRY)


def status() -> dict:
    """Whether an account exists, its username, and the salt the cookie is keyed on."""
    record = _held() or {}
    return {"exists": bool(record.get("hash")),
            "username": str(record.get("username") or ""),
            "session_salt": str(record.get("session_salt") or ""),
            "updated": str(record.get("updated") or "")}


def put(username: str, password: str, *, if_absent: bool = False) -> dict:
    """Create the account or change it, and rotate the session salt either way.

    `if_absent` is the once-per-instance rule, enforced here where the record is: the door asks for it
    when the caller presented no credential; the recovery path (`openassist account password`, with the
    bearer) does not. Rotating on every write is the revocation: the door keys cookies on
    `bearer || session_salt`. Cost parameters are stored beside the hash.
    """
    username = (username or "").strip()
    password = password or ""
    if not username:
        raise AccountRefused("a username is required")
    if len(username) > 128:
        raise AccountRefused("a username is at most 128 characters")
    if len(password) < MIN_PASSWORD:
        raise AccountRefused(
            f"a password of at least {MIN_PASSWORD} characters is required; "
            f"that one is {len(password)}")

    # The cheap refusal first, for cost (the check inside the lock is authoritative): a create against an
    # existing account must not pay for a 16 MiB scrypt.
    if if_absent and (_held() or {}).get("hash"):
        raise AccountExists("an account already exists")

    # Hashed outside the lock, so concurrent creates do not wait out each other's key derivation.
    salt = secrets.token_bytes(SALT_BYTES)
    hashed = _hash(password, salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    with _WRITING:
        previous = _held() or {}
        # THE AUTHORITATIVE CHECK, and the reason it is repeated: the one above is a fast
        # path outside the lock, so two callers can both pass it. This one cannot.
        if if_absent and previous.get("hash"):
            raise AccountExists("an account already exists")
        record = {
            "username": username,
            "salt": salt.hex(),
            "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P,
            "hash": hashed,
            "session_salt": secrets.token_urlsafe(16),
            "updated": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        }
        _store().put(secrets_mod.ACCOUNT_MOUNT, ACCOUNT_ENTRY, record)
    return {"username": username,
            "created": not previous.get("hash"),
            "session_salt": record["session_salt"]}


def verify(username: str, password: str) -> dict:
    """Does this pair open the account? Answers, and on yes hands back the session salt.

    No fake hash for a missing account: `GET /api/v1/setup` says in words whether one exists. The
    username is compared plainly, the hash with `compare_digest`.
    """
    record = _held() or {}
    stored = str(record.get("hash") or "")
    if not stored:
        return {"ok": False, "session_salt": ""}
    if (username or "").strip() != str(record.get("username") or ""):
        return {"ok": False, "session_salt": ""}
    try:
        salt = bytes.fromhex(str(record.get("salt") or ""))
        offered = _hash(password or "", salt,
                        n=int(record.get("n") or SCRYPT_N),
                        r=int(record.get("r") or SCRYPT_R),
                        p=int(record.get("p") or SCRYPT_P))
    except (ValueError, TypeError):
        # An unreadable record is not a match: "no" is the only answer that cannot become a way in.
        return {"ok": False, "session_salt": ""}
    if not secrets.compare_digest(offered, stored):
        return {"ok": False, "session_salt": ""}
    return {"ok": True, "session_salt": str(record.get("session_salt") or "")}

