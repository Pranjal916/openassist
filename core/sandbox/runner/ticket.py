"""Verifying the sentinel's signed exec ticket: the only check between an allowed shell command and a
runner with no bearer, mount or network of its own.

Pure and bottom-layer (`[tool.importlinter]`): imports `cryptography` and `core.runtime`, never
`core.security`. Asymmetric (`docs/security.md`, rules 1 and 4): the sentinel signs with an Ed25519
private key this process never holds; the public half here is no credential.
`gateway/internal/exectoken` is the Go half.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from core.util.fingerprint import sha256_hex

__all__ = ["BOOT_ID", "PUBLIC_KEY_ENV", "Verified", "verify"]

#: The sentinel's public key, base64; the gateway's `/healthz` reports the same `exec_public_key`, so a
#: mismatch is diagnosable rather than every call refused `bad_signature`.
PUBLIC_KEY_ENV = "OPENASSIST_EXEC_PUBLIC_KEY"

#: How far `expires_ms` may lag this clock: containers' clocks differ. It covers only the gap between
#: `/authorize` and this call, never the command's run.
CLOCK_SKEW_MS = 60_000

#: Minted at import (process start). Public: a ticket binds TO it (`runner_boot`), never verifies WITH it.
BOOT_ID: str = secrets.token_urlsafe(16)

#: Spent nonces, pruned lazily. A restart forgets them; `BOOT_ID` covers that, since `runner_boot` is checked
#: before the nonce and a ticket for another boot is refused `wrong_boot`.
_seen_nonces: dict[str, float] = {}

#: Prune, check and insert are one transaction across server threads, or one ticket presented twice at once
#: could run twice.
_nonce_lock = threading.Lock()


@dataclass(frozen=True)
class Verified:
    """One ticket's claims, once verified, or the refusal code that says why not.

    Read `ok` first: on a refusal every field but `reason` is empty, and `reason` is one of `no_ticket`,
    `no_public_key`, `bad_signature`, `expired`, `wrong_kind`, `fingerprint_mismatch`, `trace_mismatch`,
    `wrong_boot` or `replayed`, the closed set the server answers.
    """

    ok: bool
    reason: str = ""
    trace_id: str = ""
    span_id: str = ""
    nonce: str = ""
    #: Signed that a human tapped this exact command (`exectoken.Claims.Approved`): `run_shell` then runs it
    #: unlocked. Read only from the signed body; false on every refusal.
    approved: bool = False
    #: Places the command must land inside the workspace (`exectoken.Claims.Contained`), resolved on this disk
    #: (`protocol.escaping`). From the signed body, so a carrier cannot drop one.
    contained: tuple[str, ...] = ()


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _public_key() -> Ed25519PublicKey | None:
    raw = os.environ.get(PUBLIC_KEY_ENV, "").strip()
    if not raw:
        return None
    try:
        return Ed25519PublicKey.from_public_bytes(base64.b64decode(raw))
    except (ValueError, TypeError):
        return None


def _prune(now_ms: float) -> None:
    for nonce, expires in list(_seen_nonces.items()):
        if expires <= now_ms:
            del _seen_nonces[nonce]


def verify(ticket: str, *, command: str, cwd: str, trace_id: str) -> Verified:
    """Check one ticket against the exact call it is presented for.

    The arguments are what `server.handle_request` is about to run, so the fingerprint is the one acted on,
    never one the caller asserts. Fails closed: an empty ticket, no public key, a bad signature, a clock past
    skew, a mismatched command, cwd or trace, another `runner_boot`, or a seen nonce is
    `Verified(False, reason=...)`, and nothing runs.
    """
    if not ticket:
        return Verified(False, "no_ticket")
    public_key = _public_key()
    if public_key is None:
        return Verified(False, "no_public_key")

    body_b64, _, sig_b64 = ticket.partition(".")
    if not sig_b64:
        return Verified(False, "bad_signature")
    try:
        body = _b64url_decode(body_b64)
        signature = _b64url_decode(sig_b64)
    except (ValueError, TypeError):
        return Verified(False, "bad_signature")
    try:
        public_key.verify(signature, body)
    except InvalidSignature:
        return Verified(False, "bad_signature")
    try:
        claims = json.loads(body)
    except ValueError:
        return Verified(False, "bad_signature")
    if not isinstance(claims, dict):
        return Verified(False, "bad_signature")
    # `exectoken.Version`: an unknown shape is refused, never guessed at; `bad_signature` is the nearest word.
    if claims.get("v") != 3:
        return Verified(False, "bad_signature")

    now_ms = time.time() * 1000
    expires_ms = claims.get("expires_ms")
    if not isinstance(expires_ms, (int, float)) or expires_ms <= now_ms - CLOCK_SKEW_MS:
        return Verified(False, "expired")

    # A shell ticket only (`exectoken.KindShell`): a plugin ticket's `command_sha256` could equal a command's,
    # so only the signed kind tells them apart. No kind is not a shell ticket.
    if claims.get("kind") != "shell":
        return Verified(False, "wrong_kind")

    # Trimmed, as `exectoken.CommandSHA256` hashes it and `core.agent.bash._bash` sends it.
    command_sha256 = sha256_hex(command.strip())
    if claims.get("command_sha256") != command_sha256:
        return Verified(False, "fingerprint_mismatch")
    if str(claims.get("cwd") or "") != cwd:
        return Verified(False, "fingerprint_mismatch")
    if str(claims.get("trace_id") or "") != trace_id:
        return Verified(False, "trace_mismatch")

    # A ticket names the runner it was minted for, checked before the nonce: missing or another boot both
    # refuse, since a restart forgets `_seen_nonces` and a replay would otherwise verify again.
    if str(claims.get("runner_boot") or "") != BOOT_ID:
        return Verified(False, "wrong_boot")

    nonce = str(claims.get("nonce") or "")
    if not nonce:
        return Verified(False, "bad_signature")
    # A `contained` this build cannot read is a ticket it cannot bind: refused, never run as though it named nothing.
    contained = claims.get("contained", [])
    if not isinstance(contained, list) or not all(isinstance(place, str) and place for place in contained):
        return Verified(False, "bad_signature")
    with _nonce_lock:
        _prune(now_ms)
        if nonce in _seen_nonces:
            return Verified(False, "replayed")
        # Kept exactly as long as the ticket is accepted (`expires_ms + CLOCK_SKEW_MS`), so no accepted ticket
        # can replay after its entry is pruned.
        _seen_nonces[nonce] = expires_ms + CLOCK_SKEW_MS

    return Verified(True, trace_id=trace_id, span_id=str(claims.get("span_id") or ""),
                    nonce=nonce, approved=claims.get("approved") is True, contained=tuple(contained))
