"""The pass after an answer, as the loop runs it: one thread per conversation, waited for by its next turn.

A message sent meanwhile is held for the rest of the pass and no longer, with a `compacting` frame: at
most `max_compaction_wait_seconds` while the conversation fits, else until the pass ends (never past the
first-word ceiling). A Stop ends the hold; the pass goes on. The registry is per process; after a restart
the turn's own pass covers it.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from core.agent import turn as agent_turn
from core.compaction.adapters import background as background_mod
from core.compaction.adapters import loop as compaction_loop
from core.compaction.domain import numbers as compaction_numbers
from core.config.wire import FIRST_WORD_WAIT_CEILING_S
from core.db import migrate as migrations
from core.agent.loop import threadorigin

__all__ = ["start", "hold", "running", "NONE", "ENDED", "LATE", "STOPPED"]

log = logging.getLogger(__name__)

#: What `hold` answers: no pass was running, it ended, the hold ran out first, the owner stopped the turn.
NONE, ENDED, LATE, STOPPED = "", "ended", "late", "stopped"
#: How often a hold looks at the owner's Stop.
_SLICE_S = 0.25


@dataclass
class _Pass:
    done: threading.Event = field(default_factory=threading.Event)
    #: The conversation fits under the trigger without the pass, until the pass knows otherwise: a message held for it goes on at the owner's cap.
    fits: bool = True


_PASSES: dict[str, _Pass] = {}
_GUARD = threading.Lock()


def running(session_id: str) -> bool:
    with _GUARD:
        return session_id in _PASSES


def start(db_path, session_id: str, trace_id: str, *, pinned: tuple[str, str] | None = None,
          ended: Callable[[str], None] | None = None) -> bool:
    """Start the pass after `trace_id`'s answer unless one is running for the conversation; True when started.

    Registered before the thread starts so the next turn is held. `pinned` is the turn's `(provider, model)`."""
    with _GUARD:
        if session_id in _PASSES:
            return False
        entry = _PASSES[session_id] = _Pass()

    def work() -> None:
        done = background_mod.Done("broke")
        try:
            with contextlib.closing(migrations.connect(db_path)) as conn:
                done = background_mod.run(conn, session_id, trace_id, pinned=pinned, reserve=agent_turn.answer_tokens(), vouch=threadorigin.vouch_folded_summary,
                                          fits=lambda fits: setattr(entry, "fits", fits))
        except Exception:                                                 # noqa: BLE001 -- housekeeping: the next turn's own pass covers it
            log.warning("the pass after run %s did not run", trace_id, exc_info=True)
        finally:
            with _GUARD:
                _PASSES.pop(session_id, None)
            entry.done.set()
            if done.trace_id and ended is not None:
                with contextlib.suppress(Exception):
                    ended(done.trace_id)

    threading.Thread(target=work, daemon=True, name=f"compact-{session_id[:8]}").start()
    return True


def hold(session_id: str | None, *, stopped: Callable[[], bool], say: Callable[[bool], None]) -> str:
    """Hold a turn of `session_id` while the post-answer pass runs; why it ended (`NONE` if none ran).

    `say(False)`/`say(True)` bracket the hold; an unaskable `stopped` reads as no."""
    if not session_id:
        return NONE
    with _GUARD:
        entry = _PASSES.get(session_id)
    if entry is None:
        return NONE
    began, cap = time.monotonic(), _cap()
    _say(say, False)
    try:
        while not entry.done.wait(_SLICE_S):
            if _asked(stopped):
                return STOPPED
            if time.monotonic() - began >= (cap if entry.fits else FIRST_WORD_WAIT_CEILING_S):
                log.info("a turn of %s went on without the summary still being written", session_id)
                return LATE
        return ENDED
    finally:
        _say(say, True)


def _cap() -> float:
    try:
        return compaction_loop.policy().wait_seconds
    except Exception:                                                     # noqa: BLE001 -- an unreadable policy holds a turn for the shipped number, never refuses it
        return float(compaction_numbers.WAIT_SECONDS)


def _asked(stopped: Callable[[], bool]) -> bool:
    try:
        return bool(stopped())
    except Exception:                                                     # noqa: BLE001
        return False


def _say(say: Callable[[bool], None], done: bool) -> None:
    with contextlib.suppress(Exception):
        say(done)
