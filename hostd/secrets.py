"""Whose secrets hostd holds, and which store holds them.

`core/security/vault.py` is the mechanism; this is the policy: the mount names and the store.
Custody rule (ADR-010 §1): connector tokens live with hostd and core never sees them; the mount
names appear in `hostd/` and nowhere under `core/` or `gateway/` (`tests/repo/test_connector_custody.py`),
since a module that can name the item is one line from reading it. One store: the vault.
"""

from __future__ import annotations

import logging

from core.security.vault import LocalEncryptedStore, SecretProvider

__all__ = ["ACCOUNT_MOUNT", "BOX_SECRET_MOUNT", "CHANNEL_MOUNT", "CONNECTOR_MOUNT", "ROOM_SECRET_MOUNT", "VaultUnavailable",
           "failed", "provider"]

_log = logging.getLogger(__name__)


class VaultUnavailable(RuntimeError):
    """The vault FAILED to answer, which is not the vault answering "nothing is stored". The
    server turns it into a 503 `vault-unavailable`; no caller may read it as absent."""


def failed(action: str, what: str, exc: Exception) -> VaultUnavailable:
    """Log the vault failure with its exception and return the refusal to raise."""
    _log.error("the vault failed to %s %s", action, what, exc_info=exc)
    return VaultUnavailable(f"the vault failed to {action} {what}")

#: The connector credential mount. Appears here and nowhere under `core/` or `gateway/` (`tests/repo/test_connector_custody.py`).
CONNECTOR_MOUNT = "openassist.connector"

#: The owner's account: username, password verifier and the session salt. In the vault because the door's
#: database is on a volume the room mounts read-write. Named here only, like the connector mount.
#: Not `core` (`core/security/api_token.CORE_MOUNT`, the door's own bearer): the door and this process
#: resolve different vault directories, so one name would be two files.
ACCOUNT_MOUNT = "openassist.account"

#: The credentials an earlier box lane held, one item per name, `{"value": ...}`. No route reads it; the Vault page lists what is
#: still held as a box credential. Under the custody rule like the two above: named here and nowhere under `core/` or `gateway/`.
BOX_SECRET_MOUNT = "openassist.boxsecret"

#: The secrets a plugin's room may be lent that are neither a connector's token nor an OAuth client, one item per
#: name, `{"value": ...}`. Read by `hostd/routes/roomsecrets.py` alone, after the room-start ticket is spent. Not the
#: box mount: a box credential is written into a request by the edge, a room secret is held by the room.
ROOM_SECRET_MOUNT = "openassist.roomsecret"


#: A chat channel's enrolment, one item per platform (`core/channels/registry.CHANNELS`): the bot's token and the owner
#: binding. Read by `hostd/routes/channels.py` alone at a connect: the token stays in this process; the binding goes to
#: the console as ids.
CHANNEL_MOUNT = "openassist.channel"


def provider() -> SecretProvider:
    """The store this instance uses: the vault, resolved per call (the suite moves the data directory per test)."""
    return LocalEncryptedStore()
