"""What a model's window is, as a screen says it: the number its turns are held to, who said it, and what is assumed while nobody has.

Shared by the provider's model rows (`GET /providers/{slug}/models`) and the chat chain's members (`GET /models/chain`), so one model never reads two ways.
"""

from __future__ import annotations

from core.compaction.domain import numbers as compaction_numbers
from core.inference import modelcache
from core.inference import window as window_mod


def window_facts(slug: str, model: str) -> dict | None:
    """`{tokens, source, assumed, owner}` for `slug/model`, or None for a row on this machine, which is held to its daemon's number and the install's and has no window
    to write. `tokens` is what its turns are held to (None while nobody here knows), `source` is `owner`, `listed` or `assumed`, `assumed` is what compaction uses
    while nobody says, and `owner` is what the owner wrote."""
    if not slug or not model or window_mod.local_window(slug) is not None:
        return None
    return {"tokens": window_mod.window_for(model, provider=slug), "source": window_mod.source(model, provider=slug) or "assumed",
            "assumed": compaction_numbers.UNKNOWN_WINDOW, "owner": modelcache.owner_window_for(slug, model)}
