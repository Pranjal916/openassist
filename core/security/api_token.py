"""Where this instance's own bearer lives, and how another instance's is read.

A leaf: it imports the standard library and `core.datadir` only, so the release path can read
production's bearer without importing the HTTP surface; `core/api/v1/_base.py` re-exports the names.
The API bearer (`CORE_MOUNT`/`TOKEN_ENTRY`) is held in the vault, sealed with the instance's own key,
because it grants everything this system can do.
"""
from __future__ import annotations

import logging
import secrets
from pathlib import Path

__all__ = ["CORE_MOUNT", "TOKEN_ENTRY", "token_for", "token_state", "tokens_match", "vault_mod",
           "vault_store"]

_log = logging.getLogger(__name__)

#: Where core keeps its own secrets. A mount named after the process that owns it, which is
#: the custody rule as a fact a grep can check — the connector mount appears only under
#: `hostd/`, and this one only here.
CORE_MOUNT = "core"
TOKEN_ENTRY = "api_token"


def vault_mod():
    """The vault module, imported once and deferred: `core.security.vault` reaches the largest import
    component, and this leaf must stay out of it."""
    from core.security import vault as module

    return module


def vault_store(data_root: Path | None = None):
    return vault_mod().LocalEncryptedStore(data_root=data_root, who="core", because="own-api-token")


def tokens_match(supplied: str, real: str) -> bool:
    """Constant-time equality for two credentials that arrived as text.

    Compared as bytes: `compare_digest` raises `TypeError` on a non-ASCII `str`, and these inputs are
    attacker-supplied (latin-1 headers, U+FFFD from a replaced form body), which would turn a refusal
    into a 500. Empty on either side is False: an unset token is never satisfied by nothing.
    """
    if not supplied or not real:
        return False
    return secrets.compare_digest(supplied.encode("utf-8"), real.encode("utf-8"))


def token_state(data_root: Path) -> tuple[str, str]:
    """`(bearer, refusal)` for ANOTHER instance: the vault ANSWERED, or it FAILED. Never raises.

    The legacy-file fallback runs only when the vault answered "absent" (no entry, no token).
    A vault that raised is logged with its exception and comes back as a refusal sentence the
    caller can show, with no bearer: a broken vault must not read as an old install.
    """
    try:
        held = vault_store(data_root).get(CORE_MOUNT, TOKEN_ENTRY) or {}
    except Exception:                                                        # noqa: BLE001
        _log.exception("the vault could not be read for %s/%s under %s",
                       CORE_MOUNT, TOKEN_ENTRY, data_root)
        return "", "the vault could not be read, so no bearer was looked up (see the log)"
    if held.get("token"):
        return str(held["token"]), ""
    try:
        return (data_root / "api_token").read_text(encoding="utf-8").strip(), ""
    except OSError:
        return "", ""


def token_for(data_root: Path) -> str:
    """Another instance's bearer, or "". Never raises; `token_state` also says why it is "".

    Addressed by data root (another instance's entries are sealed with its key). The pre-vault file is
    read only when the vault answered "absent". The mount and entry names have one definition, here.
    """
    return token_state(data_root)[0]
