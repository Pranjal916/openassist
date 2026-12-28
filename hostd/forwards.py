"""hostd's record of each forward: which call, which span, what the proxy and the provider answered, how long.

The custody trail has one `get` row per forward but cannot say whether the key reached a provider; this table lets the
console say "hostd put the key on exactly this model call". A row is written before the call is sent and filled as it settles.

A row holds no secret: `(fwd_id, ts_ms, trace, span, slug, path, reservation, gate, status, head_ms, end_ms)`; no header
value, body or key (`tests/hostd/test_forward_record.py` reads every column). The agent controls only the span label,
inside its own attested trace; a reused label shows as a duplicate and is not claimed (`core/security/keyproof.py`).

Lives in `spend.db` on the `secrets` volume; the console reads it through `GET /v1/forwards`. Its own table: free and
on-machine calls have no reservation. Fails closed: `begin` raises `ForwardRecordUnavailable` (503, nothing sent); the
settling writes never raise, and a row left `pending` reads as "outcome unrecorded".
"""

from __future__ import annotations

import dataclasses
import logging
import re
import sqlite3
import time
import uuid

from hostd import spend as spend_mod

__all__ = ["SPAN_HEADER", "RETENTION_DAYS", "ROWS_CEILING", "PENDING", "UNREACHABLE", "Open",
           "ForwardRecordUnavailable", "valid_span", "connect", "begin", "answered", "unreached", "ended", "read", "read_since"]

_log = logging.getLogger(__name__)

#: The header the agent names a model call with. It goes to hostd and no further: `forward.PASSED` and
#: `OPENAI_PASSED` are allowlists, and `tests/hostd/test_forward_record.py` holds it out of the upstream request.
SPAN_HEADER = "X-OA-Span"
_SPAN = re.compile(r"[0-9a-f]{32}")

RETENTION_DAYS = 90
#: Pruned on insert, at most this often.
PRUNE_EVERY_S = 3600.0
#: The most rows one read answers.
ROWS_CEILING = 500

#: `status` before the call has settled, and for a call that got no HTTP answer at all.
PENDING = "pending"
UNREACHABLE = "unreachable"

_COLUMNS = ("fwd_id", "ts_ms", "trace", "span", "slug", "path", "reservation", "gate", "status", "head_ms", "end_ms")

_last_prune = 0.0


class ForwardRecordUnavailable(RuntimeError):
    """The ledger would not take the row, so the call is not sent."""


@dataclasses.dataclass(frozen=True)
class Open:
    """A row begun and not yet settled; `began` times `head_ms` and `end_ms`."""

    fwd_id: str
    began: float

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self.began) * 1000)


def valid_span(text: object) -> bool:
    return isinstance(text, str) and _SPAN.fullmatch(text) is not None


def connect() -> sqlite3.Connection:
    conn = spend_mod.connect()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS forwards ("
        " fwd_id TEXT PRIMARY KEY,"
        " ts_ms INTEGER NOT NULL,"
        " trace TEXT NOT NULL,"
        " span TEXT NOT NULL,"
        " slug TEXT NOT NULL,"
        " path TEXT NOT NULL,"
        " reservation INTEGER,"
        # What the proxy answered to this call's CONNECT; NULL when no CONNECT was made (a host NO_PROXY names, no
        # proxy declared) or the proxy said nothing.
        " gate INTEGER,"
        " status TEXT NOT NULL DEFAULT 'pending',"
        " head_ms INTEGER,"
        " end_ms INTEGER)")
    conn.execute("CREATE INDEX IF NOT EXISTS forwards_trace ON forwards(trace, ts_ms)")
    conn.execute("CREATE INDEX IF NOT EXISTS forwards_ts ON forwards(ts_ms)")
    conn.commit()
    return conn


def _prune(conn: sqlite3.Connection) -> None:
    """Delete the rows past retention, at most once an hour. The hour is stamped BEFORE the delete: one that fails (a writer holds the lock) backs off for the
    hour too, or each call would wait out the 30 s busy timeout before it went out."""
    global _last_prune
    now = time.monotonic()
    if _last_prune and now - _last_prune < PRUNE_EVERY_S:
        return
    _last_prune = now
    conn.execute("DELETE FROM forwards WHERE ts_ms < ?", (int(time.time() * 1000) - RETENTION_DAYS * 86_400_000,))
    conn.commit()


def begin(*, trace: str, span: str, slug: str, path: str, reservation: int | None) -> Open:
    """Write the row for a call about to be sent, or raise `ForwardRecordUnavailable`. Only the insert closes the gate: a prune that
    fails (a busy lock) is logged and the call goes on."""
    fwd_id = uuid.uuid4().hex
    try:
        conn = connect()
        try:
            conn.execute("INSERT INTO forwards (fwd_id, ts_ms, trace, span, slug, path, reservation) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (fwd_id, int(time.time() * 1000), trace, span, slug, path, reservation))
            conn.commit()
            try:
                _prune(conn)
            except (sqlite3.Error, OSError) as exc:
                _log.error("forward record: pruning failed: %s", exc)
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        raise ForwardRecordUnavailable(f"the forward record cannot take a row: {type(exc).__name__}: {exc}") from exc
    return Open(fwd_id, time.monotonic())


def _settle(row: Open, assignments: str, values: tuple) -> None:
    """Never raises: a row left `pending` is the honest answer to an update that did not land."""
    try:
        conn = connect()
        try:
            conn.execute(f"UPDATE forwards SET {assignments} WHERE fwd_id = ?", (*values, row.fwd_id))
            conn.commit()
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        _log.error("forward record %s: settling failed: %s", row.fwd_id, exc)


def answered(row: Open, *, gate: int | None, status: int) -> None:
    """The provider's head arrived: the proxy's CONNECT answer, the HTTP status and the time it took."""
    _settle(row, "gate = ?, status = ?, head_ms = ?", (gate, str(status), row.elapsed_ms()))


def unreached(row: Open, *, gate: int | None) -> None:
    """No HTTP answer came: the proxy refused or the provider could not be reached."""
    _settle(row, "gate = ?, status = ?, end_ms = ?", (gate, UNREACHABLE, row.elapsed_ms()))


def ended(row: Open) -> None:
    """The body has been relayed to its end, or the caller left."""
    _settle(row, "end_ms = ?", (row.elapsed_ms(),))


def _row(row: sqlite3.Row) -> dict:
    return {"fwd": row["fwd_id"], "ts_ms": row["ts_ms"], "trace": row["trace"], "span": row["span"], "slug": row["slug"],
            "path": row["path"], "reservation": row["reservation"], "gate": row["gate"], "status": row["status"],
            "head_ms": row["head_ms"], "end_ms": row["end_ms"]}


def read(trace: str, limit: int = ROWS_CEILING, span: str = "") -> tuple[list[dict], bool]:
    """`(rows, truncated)`: the rows of one trace (of one span when `span` is given), oldest first, each picked field by field.
    `truncated` is true when more rows matched than `limit`, so the reader knows a later row may be missing."""
    limit = min(max(int(limit), 1), ROWS_CEILING)
    conn = connect()
    try:
        found = conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM forwards WHERE trace = ?{' AND span = ?' if span else ''} "
                             "ORDER BY ts_ms, rowid LIMIT ?", (trace, *((span,) if span else ()), limit + 1)).fetchall()
    finally:
        conn.close()
    return [_row(row) for row in found[:limit]], len(found) > limit


def read_since(since_ms: int, limit: int = ROWS_CEILING) -> tuple[list[dict], bool]:
    """`(rows, truncated)`: the rows of every trace stamped at or after `since_ms`, oldest first. A window longer than `limit` keeps its NEWEST rows (a page draws what
    is happening now), and `truncated` says the older ones are not here, so a reader must not claim a call proven from it."""
    limit = min(max(int(limit), 1), ROWS_CEILING)
    conn = connect()
    try:
        found = conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM forwards WHERE ts_ms >= ? ORDER BY ts_ms DESC, rowid DESC LIMIT ?", (int(since_ms), limit + 1)).fetchall()
    finally:
        conn.close()
    return [_row(row) for row in reversed(found[:limit])], len(found) > limit
