"""OpenAssist's own credential custody: the store, the seam, and what may be told about it.

The store is ours and the only one, so the product can say what it holds, when it was written,
and keep a trail of its own; one backend, because an OS keyring is not there in a container.

The shape is Vault KV-v2 (mounts, paths, `data` beside `metadata`, incrementing versions, delete
as a state); we do not ship Vault (BUSL), so an external OpenBao or Vault can become a drop-in
`SecretProvider` later with nothing above this file changing.

What the encryption buys: AES-256-GCM, a random nonce per write, the master key in a separate
0600 file outside the store, so a copied or synced `./data` carries nothing readable. It does not
protect against a process running as the owner; `OPENASSIST_VAULT_PASSPHRASE` is that trade, opt-in.

This file is the mechanism; `hostd/secrets.py` is the policy (which mount holds the connector
credential). Core reads its own bearer at start-up, so the mechanism cannot sit behind hostd; the
connector mount name appears only under `hostd/` (`tests/repo/test_connector_custody.py`).
"""

from __future__ import annotations

import base64
import json
import os
import secrets as _secrets
import time
from pathlib import Path
from typing import Protocol, runtime_checkable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from core import datadir, runtime
# The store's own ledger, re-exported so `vault.audit(...)`/`vault.caller`/`vault.VaultAuditUnavailable` callers are unchanged.
from core.security.vault_audit import (  # noqa: F401 - re-exported, see __all__
    CHAIN_GENESIS, UNNAMED, VaultAuditUnavailable, VaultError, actor, audit, audit_path, audit_trail,
    caller, grant, last_reads, named, trail_head)
from core.util import shape
from core.util.fingerprint import sha256_hex

__all__ = [
    "VaultError",
    "VaultAuditUnavailable",
    "SecretProvider",
    "LocalEncryptedStore",
    "audit",
    "audit_path",
    "audit_trail",
    "caller",
    "actor",
    "grant",
    "named",
    "last_reads",
    "trail_head",
    "UNNAMED",
    "CHAIN_GENESIS",
    "mounts",
    "is_plain",
    "vault_root",
    "key_path",
]

#: The envelope format in every entry's `data`. A reader that meets an unknown version refuses
#: rather than guessing: a guess is how a truncated secret gets stored and reported as fine.
ENVELOPE_VERSION = 1
ALGORITHM = "AES-256-GCM"

#: AES-GCM's 96-bit nonce, random per write and never derived: a repeated (key, nonce) pair
#: discloses the XOR of two plaintexts and forges the tag.
NONCE_BYTES = 12


@runtime_checkable
class SecretProvider(Protocol):
    """Where a secret lives, in Vault KV-v2's vocabulary.

    `mount` is the custody boundary (one process owns one mount); `path` is the item inside it.
    `status` returns metadata and never a value: a surface wants whether and since when, never what,
    and no code path here can produce part of a secret. `revision`/`revisions` answer "has this
    changed" for polling surfaces without reading a secret, and leave no audit row
    (see `LocalEncryptedStore.revision`).
    """

    name: str

    def get(self, mount: str, path: str) -> dict | None: ...

    def put(self, mount: str, path: str, data: dict, label: dict | None = None) -> dict: ...

    def delete(self, mount: str, path: str) -> bool: ...

    def list(self, mount: str) -> tuple[str, ...]: ...

    def status(self, mount: str, path: str) -> dict: ...

    def revision(self, mount: str, path: str) -> str | None: ...

    def revisions(self, mount: str) -> dict[str, str]: ...


# --------------------------------------------------------------------- where it lives


def mounted_here() -> bool:
    """Whether this process was pointed at a store of its own (`OPENASSIST_VAULT_DIR`).

    Elsewhere in a container the default resolves to an empty directory on the shared volume.
    """
    return not runtime.in_container() or bool(os.environ.get("OPENASSIST_VAULT_DIR"))


def vault_root() -> Path:
    """The store directory, resolved per call (data dirs vary per instance and per test).

    `OPENASSIST_VAULT_DIR` puts the store on its own volume, mounted only in the credentials
    container, so the room never has it in its namespace. Unset, this is `data_root()/vault`.
    """
    return datadir.derived("OPENASSIST_VAULT_DIR", "vault")


def key_path(data_root: Path | None = None) -> Path:
    """The master key path, a sibling of the store, so a `tar` of `vault/` never carries its key.

    `data_root` addresses another instance's vault (the release path reads production's bearer
    from dev). An explicit `data_root` ignores `OPENASSIST_VAULT_KEY_FILE`, which describes only
    this process's key; honouring it there would decrypt nothing or write this key beside that store.
    """
    if data_root is not None:
        return data_root / ".vault-key"
    named = os.environ.get("OPENASSIST_VAULT_KEY_FILE")
    if named:
        return Path(named)
    return datadir.data_root() / ".vault-key"


def _salt_path(data_root: Path | None = None) -> Path:
    """Where the passphrase salt lives, under the same explicit-root rule as `key_path`.

    Its own file: a passphrase instance keeps a salt and no key, a default instance a key and no salt.
    """
    if data_root is not None:
        return data_root / ".vault-salt"
    named = os.environ.get("OPENASSIST_VAULT_SALT_FILE")
    if named:
        return Path(named)
    return datadir.data_root() / ".vault-salt"


def mounts() -> tuple[str, ...]:
    """Every mount the local store currently holds a directory for.

    The one definition of the layout. Metadata only (a directory name); `openassist vault` builds
    its answer from this plus `status`, so it cannot leak a value.
    """
    root = vault_root()
    if not root.is_dir():
        return ()
    return tuple(sorted(p.name for p in root.iterdir() if p.is_dir()))


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _safe_segment(value: str, *, what: str) -> str:
    """A mount or path component that cannot climb out of the store.

    This string becomes a path inside a directory of credentials: `../../.ssh` would choose where a
    secret is written. An allowlist, not an escape. Surrounding whitespace is stripped rather than
    refused (`is_plain` says when a name would change), so a listed ` x.json` is looked up as `x`.
    """
    cleaned = (value or "").strip()
    if not cleaned or not all(c.isalnum() or c in "-_." for c in cleaned) or cleaned.startswith("."):
        raise VaultError(
            f"{what} {value!r} is not a plain name. Vault {what}s are letters, digits, dash, "
            f"underscore and dot — this string becomes a path inside the credential store, "
            f"so anything that could contain a separator is refused rather than sanitised."
        )
    return cleaned


def is_plain(value: str) -> bool:
    """True when `_safe_segment` would use `value` exactly as given: neither refused nor stripped.

    When a listed name is not plain, a `get`, `status` or `put` of it reaches another file than the one listed.
    """
    try:
        return _safe_segment(value, what="path") == value
    except VaultError:
        return False


def _sealed_digest(raw: bytes, key_stamp: str) -> str:
    """The revision of one entry file: its bytes and the stamp of the key that opens it, as an opaque digest."""
    return sha256_hex(raw + b"\0" + key_stamp.encode())


# ------------------------------------------------------------------------- the key


def _generate_key() -> bytes:
    return AESGCM.generate_key(bit_length=256)


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    """scrypt with its authors' recommended parameters (n=2**15, about 0.1 s): derived once per process, never per request."""
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(passphrase.encode())


def _master_key(data_root: Path | None = None) -> bytes:
    """The key that opens this store; the owner picks the custody by whether the variable is set.

    * `OPENASSIST_VAULT_PASSPHRASE` set: the key is derived and no key file is written, so a copy of
      the data directory opens nothing. Every process that reads a secret needs the variable, so an
      unattended job fails without it.
    * Unset (default): a 32-byte key in `data/.vault-key`, 0600, made on first use. Protects the
      store travelling without its key, not against a process running as the owner.

    No OS keyring custody: that would put the dependency this store removed back under the key.
    """
    passphrase = os.environ.get("OPENASSIST_VAULT_PASSPHRASE")
    if passphrase:
        # An explicit root is another instance's, so it ignores `OPENASSIST_VAULT_SALT_FILE`: the
        # wrong salt derives the wrong key and reads as a corrupt vault.
        salt_file = _salt_path(data_root)
        if salt_file.exists():
            salt = salt_file.read_bytes()
        else:
            salt = _secrets.token_bytes(16)
            shape.ensure_folder(salt_file.parent)
            salt_file.write_bytes(salt)
            salt_file.chmod(0o600)
        return _derive_key(passphrase, salt)

    path = key_path(data_root)
    if path.exists():
        raw = path.read_bytes()
        if len(raw) != 32:
            raise VaultError(
                f"{path} is {len(raw)} bytes; a master key is 32. Refusing to treat a "
                f"truncated key as a key — everything in the vault would decrypt to nothing "
                f"and read as 'no credentials stored'."
            )
        return raw

    key = _generate_key()
    shape.ensure_folder(path.parent)
    # Created 0600 before the bytes go in: chmod-ing after leaves a window.
    handle = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(handle, key)
    finally:
        os.close(handle)
    return key


# ----------------------------------------------------------------- the local store


class LocalEncryptedStore:
    """The default: OpenAssist's own encrypted files, in Vault KV-v2's shape.

    One JSON file per secret at `data/vault/<mount>/<path>.json`: an encrypted `data` envelope
    beside plaintext `metadata` (`created_time`, `version`, deleted), so status questions never
    need the key. Delete is a state, not an erasure: revoked and never configured are different facts.
    """

    name = "local-encrypted"

    def __init__(self, root: Path | None = None, *, data_root: Path | None = None,
                 who: str = "", because: str = "") -> None:
        # Who this store's own process is and what lets it, written on a row when no request
        # named the access (`vault_audit.named`); a request's name wins over this default.
        self._who, self._because = who, because
        self._root = root
        # Another instance's vault, key included: `root` alone would open its files with this
        # process's key, and prod's entries are sealed with prod's.
        self._data_root = data_root

    def _audit(self, action: str, mount: str, path: str, outcome: str = "ok") -> None:
        audit(action, mount, path, outcome=outcome, who=self._who, because=self._because)

    def _commit(self, entry: Path, record: dict, action: str, mount: str, path: str,
                outcome: str) -> None:
        """Write the record beside the entry, log it, and only then swap it in.

        Fail closed: a refused audit row removes the temp file and leaves the old entry whole.
        A row for a rename that then failed is the safe direction: a line with no effect.
        """
        temp = entry.with_suffix(".json.tmp")
        handle = os.open(str(temp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(handle, json.dumps(record, indent=2).encode())
        finally:
            os.close(handle)
        try:
            self._audit(action, mount, path, outcome)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        os.replace(temp, entry)

    def _base(self) -> Path:
        return (self._root if self._root is not None
                else (self._data_root / "vault") if self._data_root is not None
                else vault_root())

    def _entry(self, mount: str, path: str) -> Path:
        return (self._base() / _safe_segment(mount, what="mount")
                / f"{_safe_segment(path, what='path')}.json")

    def _read(self, mount: str, path: str) -> dict | None:
        entry = self._entry(mount, path)
        if not entry.exists():
            return None
        try:
            return json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise VaultError(f"the vault entry {mount}/{path} will not parse: {exc}") from None

    def get(self, mount: str, path: str) -> dict | None:
        """The decrypted value, audited before it is handed back, every time.

        The one call that hands a credential over, so the row must land (`audit` fails closed)
        before this returns or raises.
        """
        try:
            record = self._read(mount, path)
        except VaultError:
            self._audit("get", mount, path, outcome="refused")
            raise
        if record is None or record.get("metadata", {}).get("deleted"):
            self._audit("get", mount, path, outcome="missing")
            return None
        envelope = record.get("data") or {}
        if envelope.get("v") != ENVELOPE_VERSION:
            self._audit("get", mount, path, outcome="refused")
            raise VaultError(
                f"the vault entry {mount}/{path} is envelope version {envelope.get('v')!r} and "
                f"this build reads version {ENVELOPE_VERSION}. Refusing to guess at a "
                f"credential's format."
            )
        try:
            plain = AESGCM(_master_key(self._data_root)).decrypt(
                base64.b64decode(envelope["nonce"]),
                base64.b64decode(envelope["ct"]),
                # The path is authenticated: an entry moved to another mount fails to open rather
                # than becoming that mount's secret.
                f"{mount}/{path}".encode(),
            )
        except InvalidTag:
            self._audit("get", mount, path, outcome="refused")
            raise VaultError(
                f"the vault entry {mount}/{path} did not authenticate. Either the master key "
                f"is not the one it was written with, or the file was edited. Nothing is "
                f"returned; a credential that fails its own integrity check is not a "
                f"credential."
            ) from None
        except (KeyError, ValueError) as exc:
            self._audit("get", mount, path, outcome="refused")
            raise VaultError(f"the vault entry {mount}/{path} is malformed: {exc}") from None
        self._audit("get", mount, path, outcome="ok")
        return json.loads(plain.decode())

    def put(self, mount: str, path: str, data: dict, label: dict | None = None) -> dict:
        """Seal `data` under `path`. `label` is plaintext beside it, for what a surface lists without the key (`hostd/routes/vaultmeta.py` lists which
        plugin a room secret is for): never a value, and never what an access decision reads, which is sealed in `data`."""
        entry = self._entry(mount, path)
        shape.ensure_folder(entry.parent)
        entry.parent.chmod(0o700)
        previous = self._read(mount, path) or {}
        nonce = _secrets.token_bytes(NONCE_BYTES)
        ct = AESGCM(_master_key(self._data_root)).encrypt(
            nonce, json.dumps(data).encode(), f"{mount}/{path}".encode())
        meta = {
            **(label or {}),                      # first, so a label can never stand in for a field below
            "created_time": previous.get("metadata", {}).get("created_time") or _now_iso(),
            "updated_time": _now_iso(),
            "version": int(previous.get("metadata", {}).get("version") or 0) + 1,
            "deleted": False,
            "custodian": self.name,
        }
        record = {
            "data": {"v": ENVELOPE_VERSION, "alg": ALGORITHM,
                     "nonce": base64.b64encode(nonce).decode(),
                     "ct": base64.b64encode(ct).decode()},
            "metadata": meta,
        }
        # Temp file and rename, created 0600: a sleeping laptop interrupts writes, and a half-written
        # credential reads as a broken connector.
        self._commit(entry, record, "put", mount, path, f"version {meta['version']}")
        return dict(meta)

    def delete(self, mount: str, path: str) -> bool:
        record = self._read(mount, path)
        if record is None or record.get("metadata", {}).get("deleted"):
            return False
        # The ciphertext goes; the metadata stays. "Revoked on the 14th" and "never
        # configured" are different answers, and only one of them explains why a job stopped.
        record["data"] = {}
        record["metadata"]["deleted"] = True
        record["metadata"]["deleted_time"] = _now_iso()
        self._commit(self._entry(mount, path), record, "delete", mount, path, "ok")
        return True

    def list(self, mount: str) -> tuple[str, ...]:
        """Every name held under `mount`: a read like `get`'s, so it leaves the same row, with `path` empty."""
        folder = self._base() / _safe_segment(mount, what="mount")
        if not folder.is_dir():
            self._audit("list", mount, "", outcome="missing")
            return ()
        names = tuple(sorted(p.stem for p in folder.glob("*.json")))
        self._audit("list", mount, "", outcome="ok")
        return names

    def status(self, mount: str, path: str) -> dict:
        """Metadata only. There is no branch here that can reach a value — and, like `get`,
        no branch that returns without a row behind it."""
        try:
            record = self._read(mount, path)
        except VaultError:
            self._audit("status", mount, path, outcome="refused")
            raise
        if record is None:
            self._audit("status", mount, path, outcome="missing")
            return {"present": False, "custodian": self.name}
        meta = dict(record.get("metadata") or {})
        self._audit("status", mount, path, outcome="ok")
        return {"present": not meta.get("deleted", False), "custodian": self.name, **meta}

    def revision(self, mount: str, path: str) -> str | None:
        """A token that changes whenever the entry, or the key file that opens it, changes; None
        when the store holds nothing there (never written, or revoked).

        It leaves no row: it answers "is it the one I already opened" for polling screens, reads
        the entry file and never the key, and digests bytes already readable on disk, so it carries
        nothing of the value (`mounts()` is the precedent). `get` still writes its row. The key
        file's stat is in the digest so a replaced key stops vouching for the entry (`_key_stamp`).
        """
        entry = self._entry(mount, path)
        try:
            raw = entry.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise VaultError(f"the vault entry {mount}/{path} will not read: {exc}") from None
        try:
            if (json.loads(raw).get("metadata") or {}).get("deleted"):
                return None
        except (ValueError, AttributeError):
            pass     # held but damaged: `get` is what refuses it, and it writes the row that says so
        return _sealed_digest(raw, self._key_stamp())

    def revisions(self, mount: str) -> dict[str, str]:
        """`{name: revision}` for every entry file under `mount`, sorted by name; `{}` for a mount that holds none.

        No row, for `revision`'s reason; it lets a listing surface write `list`/`status` rows only when
        the answer would differ. Counts revoked and damaged entries, which `status` still describes.
        A held entry's digest equals `revision`'s.
        """
        folder = self._base() / _safe_segment(mount, what="mount")
        if not folder.is_dir():
            return {}
        stamp = self._key_stamp()
        found: dict[str, str] = {}
        for entry in sorted(folder.glob("*.json")):
            try:
                raw = entry.read_bytes()
            except FileNotFoundError:
                continue                                   # removed since the listing
            except OSError as exc:
                raw = f"unreadable:{exc.errno}".encode()   # `status` refuses it and says so, once
            found[entry.stem] = _sealed_digest(raw, stamp)
        return found

    def _key_stamp(self) -> str:
        """What identifies the file that opens this store's entries (the key, or the passphrase salt), without reading it.

        Size and mtime are not enough (a key is always 32 bytes; a copy keeps mtime), so inode and
        ctime go in too: a replacement is a new inode, an overwrite moves the ctime.
        """
        passphrase = bool(os.environ.get("OPENASSIST_VAULT_PASSPHRASE"))
        what, opener = ("salt", _salt_path(self._data_root)) if passphrase else ("key", key_path(self._data_root))
        try:
            seen = opener.stat()
        except OSError:
            return f"{what}:none"        # nothing has been sealed yet, or the file is gone
        return f"{what}:{seen.st_ino}:{seen.st_size}:{seen.st_mtime_ns}:{seen.st_ctime_ns}"
