"""The switch an upgrade owes a skill added before the grant store: run at every console start.

A pin from before the store has no accept record, so its skill could be switched off and never on. `grants.backfill`
gives each such pin its implied record; this supplies each pin's owner and flag from the registry.

A start-up reconcile, not a migration: the files are on the console-only `policy` volume, while a migration mark
would sit in the agent-writable database. It keeps no mark, writes atomically under the overlay lock, and is
idempotent. A pin is trusted (only the owner's accept wrote one); a registry row only narrows, never grants, and
the record says `backfilled`, so a plugin's Remove takes the pin but deletes no folder.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable

from core.skills import grants, registry

__all__ = ["owed_records", "run"]


def _owner(source: str) -> str | None:
    """The record owner for a row's source: `authored` or a plugin's; bundled and imported skills are policy-granted instead."""
    if source == grants.AUTHORED or (source.startswith("plugin:") and len(source) > len("plugin:")):
        return source
    return None


def owed_records(conn: sqlite3.Connection) -> dict[str, tuple[str, bool]]:
    """`pin -> (owner, flagged)` for registry rows a record could be owed for (authored or plugin, not a bundled name)."""
    owed: dict[str, tuple[str, bool]] = {}
    for skill in registry.all_skills(conn):
        owner = _owner(skill.source)
        if owner is None or registry.is_reserved(skill.name):
            continue
        flagged = registry.FLAGGED in registry.waiting(conn, skill.bundle_sha256)
        owed[grants.pin(skill.name, skill.bundle_sha256)] = (owner, flagged)
    return owed


def run(connect: Callable[[], sqlite3.Connection], say: Callable[[str], None] = print) -> tuple[str, ...]:
    """Backfill owed records, one line per skill; returns the pins given a record. Never raises; retried next start."""
    try:
        with contextlib.closing(connect()) as conn:
            owed = owed_records(conn)
        wrote = grants.backfill(owed)
    except Exception as exc:                                                    # noqa: BLE001 - a start-up pass never stops the console
        say(f"skills: giving skills added before the grant store their switch failed: {type(exc).__name__}: {exc}")
        return ()
    for pin in wrote:
        owner, flagged = owed[pin]
        say(f"skills: {pin.partition('@')[0]} ({owner}) was added before the grant store; its pin is now recorded as accepted"
            + (", and flagged by the daily check, so it stays off" if flagged else ", so its switch works"))
    return wrote
