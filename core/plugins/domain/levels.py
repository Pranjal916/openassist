"""How far the owner may choose to sign in before the provider's screen, cut to what a plugin's card shows.

The words and scopes of each level are the consent manifest's (`levels`, `core.plugins.connectors.manifest.consent_levels`): a vendor's words live with its manifest, not in core, and the caller hands them in, so this domain reads no manifest. A level never asks for
more than the card (the card is the ceiling, `core.plugins.connectors.consent.begin` holds the link to it) and is cut to what the card holds. A card that lacks a scope of the floor (the scopes the vendor's door
requires of any sign-in, `core.plugins.connectors.manifest.consent_floor`) offers no level: every cut of it would be refused. Levels that collapse onto one another once cut are
one, and a card with fewer than two distinct levels offers none: nothing to choose, so the page shows no picker and the sign-in asks for the card.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

__all__ = ["offered", "scopes_of"]


def offered(consent: Sequence[Mapping[str, Any]], card: Sequence[str], floor: Sequence[str] = ()) -> list[dict[str, Any]]:
    """`{id, name, means, scopes}` for each distinct level of `consent` (the manifest's `levels`, widest last) that `card` holds part of, narrowest first; none unless there are two or more,
    and none for a card that lacks a scope of `floor`."""
    held, cuts, out = set(card), [], []
    if not set(floor) <= held:
        return []
    for level in consent:
        cut = [scope for scope in level["scopes"] if scope in held]
        if cut and cut not in cuts:
            cuts.append(cut)
            out.append({"id": level["id"], "name": level["name"], "means": level["means"], "scopes": cut})
    return out if len(out) > 1 else []


def scopes_of(consent: Sequence[Mapping[str, Any]], card: Sequence[str], level: str, floor: Sequence[str] = ()) -> list[str] | None:
    """The scopes of the level `level` as `offered` says them, or None for one it does not offer."""
    return next((row["scopes"] for row in offered(consent, card, floor) if row["id"] == level), None)
