"""What became of a struck claim, read from the reason its strike gives: `- ~~<claim>~~ superseded <day> (<why>)`. No disk, database or network.

ONLY A REPLACEMENT IS HISTORY. A claim the owner forgot (`forgotten by the owner`, `the owner asked to forget it`, the copy struck with the day line it came from: `struck in <day note>`)
never comes back, through a search with `history` or any other; a claim moved elsewhere is live there; a pin unpinned copies a claim that still stands. A reason this module does not
know is not history either: the safe failure is a past fact not shown, never a forgotten one shown. Each reason here is written by one writer (`core.memory.app.curate`,
`core.memory.app.claim_actions`, `core.memory.adapters.looptools`); a new writer's reason is added here or it stays out of history.
"""

from __future__ import annotations

__all__ = ["SUPERSEDED", "GONE", "of"]

#: A strike that replaced the claim with another: what a `Before` question and `memory_search(history=true)` may show, with its successor.
SUPERSEDED = "superseded"
#: Any other strike: forgotten, moved, unpinned, or a reason not known.
GONE = "gone"

#: Read first, and it wins over any replacement word the rest of the reason holds: `forgotten with the claim it was built on (<that claim's text>)` quotes a claim, which may say anything.
_FORGOTTEN = ("forgot", "forget", "struck in ")
_REPLACED = ("superseded by", "replaced by", "merged by", "superseded during consolidation", "edited by the owner")


def of(why: str) -> str:
    """`SUPERSEDED` for a strike whose reason says the claim was replaced, else `GONE`."""
    said = " ".join((why or "").split()).casefold()
    if not said or any(word in said for word in _FORGOTTEN):
        return GONE
    return SUPERSEDED if said.startswith(_REPLACED) else GONE
