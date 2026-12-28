"""A plugin call's ticket as the sentinel signs it (`gateway/internal/exectoken`): `SIGNER` is its key, `STRANGER` anybody else's."""

from __future__ import annotations

import base64
import itertools
import json
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from core.util.fingerprint import input_sha256

SIGNER = Ed25519PrivateKey.generate()
STRANGER = Ed25519PrivateKey.generate()
NS, CWD = "work", "/workspace"
_nonces = itertools.count(1)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def sign(claims: dict[str, Any], key: Ed25519PrivateKey = SIGNER) -> str:
    body = json.dumps(claims, separators=(",", ":")).encode()
    return f"{_b64(body)}.{_b64(key.sign(body))}"


def wire(plugin: str, tool: str) -> str:
    return f"mcp__{plugin}__{tool}"


def claims_for(plugin: str, tool: str, arguments: dict[str, Any], *, boot: str, now: float, trace: str, ns: str = NS,
               cwd: str = CWD) -> dict[str, Any]:
    """The claims of a ticket for exactly this call in exactly this room, good for a minute after `now` (seconds)."""
    name = wire(plugin, tool)
    return {"v": 3, "trace_id": trace, "span_id": "c-1", "cwd": cwd, "command_sha256": input_sha256(name, arguments, ns, cwd),
            "issued_ms": int(now * 1000), "expires_ms": int(now * 1000) + 60_000, "nonce": f"nonce-{next(_nonces)}",
            "runner_boot": boot, "kind": "plugin", "tool": name}
