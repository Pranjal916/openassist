"""What hostd does at its start: be the only hostd, then release the reservations the last process left for calls that never went out.

The lock: `spend.lock` takes an exclusive `flock` before any row is touched, for the life of the process (the kernel drops
it on exit). uvicorn runs startup before it binds, so without it a second hostd could release the first one's live
reservations before dying on "address in use".

What a restart releases: every open row was left by an earlier process. Only a reservation whose call never reached a
provider is released: no `forwards` row, one the provider refused (status >= 400), or one whose CONNECT the proxy refused.
Past `forwards.RETENTION_DAYS` a missing row proves nothing, so such reservations, and ones with an unreadable `ts`, keep
their estimate (a clock jumped back by d opens a d-wide window). Every other row was or may have been sent and keeps its
estimate until the room's settle: the room must not drop a billed call by not settling, and the reserved output cap is
the one bound hostd can prove.
"""

from __future__ import annotations

import fcntl
import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from core.util import shape
from hostd import forwards
from hostd import spend as spend_mod

__all__ = ["AlreadyRunning", "lock_path", "take_lock", "settle_leftovers"]

_log = logging.getLogger(__name__)


class AlreadyRunning(RuntimeError):
    """Another hostd holds the ledger's lock."""


def lock_path() -> Path:
    return spend_mod.ledger_path().with_name("spend.lock")


def take_lock() -> int:
    """The descriptor holding the lock, to be closed when hostd stops, or `AlreadyRunning`. Anything else that goes wrong (a folder that cannot be made) is the
    caller's `OSError`: a hostd that cannot take the lock does not start."""
    path = lock_path()
    shape.ensure_folder(path.parent)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise AlreadyRunning(f"another hostd holds {path}. Two would release each other's live reservations, so this one will not start; stop the "
                             f"other first.") from None
    except BaseException:
        os.close(fd)
        raise
    return fd


def _never_reached_a_provider(status: str | None, gate: int | None, *, kept: bool) -> bool:
    """No forward was recorded and the record still reaches back to the reservation (`kept`: the forward record's retention is shorter than the ledger's, so past
    it a missing row is no evidence), the provider refused the call (`forward._send` discards those too; this finishes one whose discard failed), or the proxy refused
    the CONNECT."""
    if status is None:
        return kept
    if status.isdigit():
        return int(status) >= 400
    return status == forwards.UNREACHABLE and gate is not None and gate >= 400


def _dollars(value: Any) -> float:
    """What a row held, for the log only: a cost the ledger cannot read counts as nothing and stops nothing."""
    try:
        return max(float(value), 0.0)
    except (TypeError, ValueError):
        return 0.0


def _recorded(ts: Any, since: int) -> bool:
    """Whether the forward record still reaches back to a reservation made at `ts`. A `ts` the ledger cannot read says no, so the row keeps its estimate."""
    try:
        return bool(ts >= since)
    except TypeError:
        return False


def settle_leftovers() -> None:
    """Release the open reservations whose call never reached a provider, and prune the ledger. Called with the lock held and before anything is served. Never raises:
    a ledger that cannot be reached here leaves its rows at their estimates, the side a ceiling errs on, and `reserve` fails closed on the same ledger."""
    try:
        forwards.connect().close()                      # the table the join reads
        conn = spend_mod.connect()
        try:
            recorded_since = int(time.time() * 1000) - forwards.RETENTION_DAYS * 86_400_000
            rows = conn.execute("SELECT s.id, s.ts, s.cost_usd, f.status, f.gate FROM spend s LEFT JOIN forwards f ON f.reservation = s.id WHERE s.estimated = 1").fetchall()
            released, dollars = 0, 0.0
            for row in rows:
                if _never_reached_a_provider(row["status"], row["gate"], kept=_recorded(row["ts"], recorded_since)):
                    spend_mod.discard(conn, row["id"])
                    released, dollars = released + 1, dollars + _dollars(row["cost_usd"])
            if released:
                _log.warning("spend: a start released %d reservation(s) whose call never reached a provider, $%.2f no longer held against the ceiling", released, dollars)
            spend_mod.prune_daily(conn)
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        _log.error("spend: could not release the reservations a restart left: %s", exc)
