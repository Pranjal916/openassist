"""The browser sessions signed out on purpose, so a copy of a signed-out cookie stops counting at once.

The session cookie is stateless, `<sid>.<expiry>.<sig>` (`core/views/surfaces/ui.mint_session`): rotating the bearer, changing the password
and the signed expiry revoke it, and nothing else could. `POST /logout` now adds the presented cookie's sid here (`revoke`), and
`core/api/v1/_base.proved_session` refuses a verified cookie whose sid is listed (`is_revoked`). Only that one session ends: another
browser's cookie has another sid and stays valid (a password change is still the way to end them all).

A row lives until the session would have expired anyway, then is pruned on the next sign-out: a sid past its expiry is refused by the
signature check already. THE CHECK FAILS CLOSED: a table that cannot be read refuses the cookie, so a sign-out is never undone by an
unreadable database (the bearer still works, and a fresh sign-in is one form away).
"""

from __future__ import annotations

import sqlite3

__all__ = ["revoke", "is_revoked", "parts"]


def parts(value: str | None) -> tuple[str, int] | None:
    """`(sid, expiry in epoch seconds)` of a cookie value shaped like a session, or None. Says nothing about whether it verifies."""
    pieces = (value or "").split(".")
    if len(pieces) != 3 or not pieces[0]:
        return None
    try:
        return pieces[0], int(pieces[1])
    except ValueError:
        return None


def revoke(conn: sqlite3.Connection, sid: str, expires_s: int, *, now_ms: int) -> None:
    """Sign this session out until it would have expired, and forget every one already past its expiry."""
    with conn:
        conn.execute("INSERT OR IGNORE INTO revoked_sessions (sid, expires_ms, revoked_ms) VALUES (?, ?, ?)",
                     (sid, int(expires_s) * 1000, now_ms))
        conn.execute("DELETE FROM revoked_sessions WHERE expires_ms < ?", (now_ms,))


def is_revoked(conn: sqlite3.Connection, sid: str) -> bool:
    """Was this session signed out? True when the table cannot be read (fail closed)."""
    try:
        return conn.execute("SELECT 1 FROM revoked_sessions WHERE sid = ?", (sid,)).fetchone() is not None
    except sqlite3.Error:
        return True
