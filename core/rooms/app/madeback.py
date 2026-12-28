"""The one-time record of the images a broker made before it kept that record (`made`, journal version 10): without it an upgraded install could never remove them.

AN IMAGE IS RECORDED AS MADE HERE ONLY ON THREE PROOFS, each the product's own: the engine holds it under the broker's tag (`openassist-image:<key>`, the only images a list
sees); its key is the image of a plugin spec this install accepted and sealed (`accepted`, the store the broker mounts read-only, each spec held to its seal); and this
broker's own journal looked in it after a create of its own (`SqliteJournal.has_shell` is not None: `Images._look_in` writes that row after every pull or build this broker did).
An image the engine merely holds is none of these. One that misses a proof stays unrecorded, so it is never removed (`Images.remove` keeps it), and is named in one log line.

It removes nothing, writes no journal format (the `meta` table's key/value row marks it done), and is a no-op while the engine or the store cannot be read: it is tried
again at the next start until one pass completes. A second pass changes nothing.

The proofs cannot tell two installs apart that share one engine, both accepted the same plugin and both pulled its image before version 10: each then records it, and a
removal by either takes it from the other, which pulls it again at its next start (`Images.remove`, the same bound as a prune).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from collections.abc import Callable, Collection

from core.rooms.ports import EngineError, ImageEngine

if TYPE_CHECKING:
    from core.rooms.adapters.journal import SqliteJournal

__all__ = ["DONE", "backfill"]

#: The `meta` row that says a pass completed.
DONE = "made_backfill"


def backfill(engine: ImageEngine, journal: SqliteJournal, accepted: Callable[[], Collection[str]], say: Callable[[str], None]) -> int | None:
    """Record the proven images as made here; the number recorded, or None when nothing was decided (already done, or the engine or the store could not be read)."""
    if journal.noted(DONE):
        return None
    try:
        held = {built.key for built in engine.images() if built.key}
        keys = set(accepted())
    except (EngineError, OSError, RuntimeError, ValueError) as exc:
        say(f"the record of the images made before it was kept waits for the next start: {type(exc).__name__}")
        return None
    mine = journal.made_keys()
    proven = sorted(key for key in held - mine if key in keys and journal.has_shell(key) is not None)
    for key in proven:
        journal.made(key)
    unproven = sorted(held - mine - set(proven))
    if unproven:
        say(f"{len(unproven)} image(s) under the product's tag are not proven made here and are kept, never removed: "
            + ", ".join(key[:12] for key in unproven))
    journal.note(DONE)
    return len(proven)
