"""Connectors: the sign-ins this system holds with an outside account, as consent manifests.

Consent side only: the manifest, the one flow door (`consent.py`), the OAuth client (`clients.py`) and the setup
card. Nothing here fetches or writes notes, and core never holds a credential: every call goes through hostd.
"""

from __future__ import annotations

from core.clients import hostd as hostd_client
from core.plugins.connectors.manifest import Manifest, ManifestError, load, load_all

__all__ = [
    "Manifest", "ManifestError", "load", "load_all", "connected_summary", "status_of",
    "clients", "consent", "manifest", "setup",
]


def status_of(slug: str) -> dict:
    """Whether one connector is connected, asked of hostd; never cached, so a revocation shows at once."""
    try:
        return hostd_client.connector_status().get(slug, {"connected": False})
    except Exception:
        # hostd down is not disconnected: `unknown` is a third state, rendered as such.
        return {"connected": False, "unknown": True}


def connected_summary() -> list[dict]:
    """What the assistant is told about the owner's outside accounts (for `persona.py`): only what is connected now."""
    out: list[dict] = []
    for manifest in load_all():
        state = status_of(manifest.slug)
        if not state.get("connected"):
            continue
        out.append({
            "name": manifest.name,
            "slug": manifest.slug,
        # What it may do, in the card's words.
            "can": manifest.raw.get("scope_means", ""),
        })
    return out
