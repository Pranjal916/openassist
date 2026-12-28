"""hostd's own spend ledger: the number a metered call is actually checked against.

The room's own sum (`core/settings/budget.budget_remaining`) reads `events.cost` on the `state`
volume, which the untrusted room mounts read-write, so it can say anything. hostd holds the keys
and makes the call, so this ledger is the check; the room's `budget_remaining_usd` is a hint that
may only lower the limit, never raise it.

Reserve, then settle: `reserve()` writes a conservative estimate before the request is sent, under
a lock a concurrent reservation sees; `settle()` overwrites it with the usage; `discard()` removes a
reservation whose call never reached the wire. A sent call that failed or was abandoned keeps its
estimate. `hostd/routes/forward.py` is the only writer.

No clock releases a reservation: the room decides whether a call settles, and a reasoning stream
can run for tens of minutes. `hostd/restart.py` releases at start only reservations whose call never
reached a provider. `prune` keeps `RETENTION_DAYS`, at most once a day.

Lives at `vault_root().parent / "spend.db"`, beside the vault, so `OPENASSIST_VAULT_DIR` moves both;
in compose that is the `secrets` volume the room never mounts.
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import logging
import math
import os
import sqlite3
import time
from pathlib import Path

from core.cost.metering import estimate_cost
from core.security import vault as vault_mod
from core.settings.store import REGISTRY
from core.util import shape

__all__ = ["CeilingError", "NotOpen", "RunTerms", "RETENTION_DAYS", "ledger_path", "connect", "ceiling_usd", "jobs_share", "reserve",
          "settle", "discard", "prune", "prune_daily", "open_model", "spent_today_usd",
          "spent_by_run_usd", "start_of_today_ms"]

_log = logging.getLogger(__name__)

#: How long a row of the table is kept: 13 months, so this month can be set beside the same month a year ago.
RETENTION_DAYS = 396
#: `prune` runs from `reserve` at most this often.
PRUNE_EVERY_S = 86_400.0
_MS_PER_DAY = 86_400_000
_last_prune = 0.0

#: The operator's lever. Unset falls back to the setting's default, never unlimited. Never read from
#: the `settings` table, which lives on the room-writable volume.
_CEILING_ENV = "OPENASSIST_METERED_BUDGET_USD_PER_DAY"


#: The share of the day's ceiling all scheduled work (`job:` and `task:` principals) may spend, so a night of
#: tasks cannot empty the morning. Read from hostd's environment, never the room-writable settings table.
_JOBS_SHARE_ENV = "OPENASSIST_JOBS_SHARE_OF_DAY"
JOBS_SHARE_DEFAULT = 0.5
#: The principals that are scheduled work.
_SCHEDULED = ("job:", "task:")


@dataclasses.dataclass(frozen=True)
class RunTerms:
    """What the gateway said about the capability a call arrived under: who it was minted as, the original task it descends from, and, for a task, the
    most the run may spend (None for no per-run limit; 0 for a task that stays on this machine)."""

    principal: str = ""
    root: str = ""
    budget_usd: float | None = None


class CeilingError(RuntimeError):
    """`OPENASSIST_METERED_BUDGET_USD_PER_DAY` is set to something that is not a ceiling."""


class NotOpen(LookupError):
    """The reservation is gone, or another settle closed it first."""


def ledger_path() -> Path:
    """`<vault dir>/../spend.db`: a sibling of the vault (which an operator may tar), riding `vault_root()`'s resolution."""
    return vault_mod.vault_root().parent / "spend.db"


def ceiling_usd() -> tuple[float, str]:
    """The daily ceiling and where it came from, as `(value, source)`. Called at `create_app()` so a bad value fails startup."""
    raw = os.environ.get(_CEILING_ENV)
    if raw is None or not raw.strip():
        default = float(REGISTRY["caps.metered_budget_usd_per_day"].default)
        return default, f"the default; {_CEILING_ENV} is unset"
    try:
        value = float(raw)
    except ValueError:
        raise CeilingError(
            f"{_CEILING_ENV}={raw!r} is not a number. hostd will not start with a ceiling it "
            f"cannot parse — set it to a plain USD figure such as 5.0, or leave it unset for "
            f"the default.") from None
    if value < 0:
        raise CeilingError(
            f"{_CEILING_ENV}={raw!r} is negative. A daily ceiling cannot be less than "
            f"nothing — set 0 to refuse every metered call, or leave it unset for the "
            f"default.")
    return value, _CEILING_ENV


def jobs_share() -> float:
    """The share of the daily ceiling scheduled work may spend, `0..1`. Unset is half. A value that is not a share fails hostd's start, like the ceiling."""
    raw = os.environ.get(_JOBS_SHARE_ENV)
    if raw is None or not raw.strip():
        return JOBS_SHARE_DEFAULT
    try:
        value = float(raw)
    except ValueError:
        value = float("nan")
    if not 0.0 <= value <= 1.0:
        raise CeilingError(f"{_JOBS_SHARE_ENV}={raw!r} is not a share of the day between 0 and 1. Set it to a fraction such as 0.5, or leave it unset.")
    return value


def start_of_today_ms() -> int:
    """Local midnight, identical to `core.agent.loop.run._budget_remaining`'s `_start_of_today_ms` so both checks roll over together."""
    midnight = _dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return int(midnight.timestamp() * 1000)


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open the ledger, creating its one table on first use.

    WAL, so readers never block on a writer; `timeout=30.0` makes a second writer wait rather than
    raise `database is locked`, so `reserve()`'s lock is a wait for the loser, not a crash.
    """
    target = path or ledger_path()
    shape.ensure_folder(target.parent)
    conn = sqlite3.connect(target, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS spend ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " ts INTEGER NOT NULL,"
        " slug TEXT NOT NULL,"
        " model TEXT NOT NULL,"
        " tokens_in INTEGER NOT NULL,"
        " tokens_out INTEGER NOT NULL,"
        " cached_in INTEGER NOT NULL,"
        " cost_usd REAL NOT NULL,"
        # 1 while priced only from an estimate (a live reservation, or one settled without usage); 0 once the
        # wire's reported tokens are in. Filter on it for reconciled spend only.
        " estimated INTEGER NOT NULL DEFAULT 0,"
        # SHA-256 of the capability that reserved, never the capability. NULL on a row no capability
        # holds, which nothing can settle.
        " holder TEXT"
        ")")
    _add_holder(conn)
    _add_column(conn, "root")
    _add_column(conn, "principal")
    conn.execute("CREATE INDEX IF NOT EXISTS spend_ts ON spend(ts)")
    conn.execute("CREATE INDEX IF NOT EXISTS spend_root ON spend(root)")
    conn.commit()
    return conn


def _add_holder(conn: sqlite3.Connection) -> None:
    """Add `holder` to a ledger made before it existed, in place: the rows are money already claimed against the
    ceiling, so dropping the table is not a migration. A first connect that loses the race to another finds
    the column added, which is the outcome wanted."""
    def has_holder() -> bool:
        return any(row["name"] == "holder" for row in conn.execute("PRAGMA table_info(spend)"))

    if has_holder():
        return
    try:
        conn.execute("ALTER TABLE spend ADD COLUMN holder TEXT")
    except sqlite3.OperationalError:
        if not has_holder():
            raise


def _add_column(conn: sqlite3.Connection, name: str) -> None:
    """`_add_holder` for a text column added later: the original task a row was spent under, and who the capability was minted as."""
    def has() -> bool:
        return any(row["name"] == name for row in conn.execute("PRAGMA table_info(spend)"))

    if has():
        return
    try:
        conn.execute(f"ALTER TABLE spend ADD COLUMN {name} TEXT")
    except sqlite3.OperationalError:
        if not has():
            raise


def spent_by_run_usd(conn: sqlite3.Connection, root: str) -> float:
    """What a run and all its children have claimed against their budget: every row spent under the original task `root`, settled and reserved alike,
    clamped per row for `spent_today_usd`'s reason."""
    row = conn.execute("SELECT COALESCE(SUM(MAX(cost_usd, 0.0)), 0.0) FROM spend WHERE root = ?", (root,)).fetchone()
    return float(row[0] or 0.0)


def _spent_by_scheduled_today_usd(conn: sqlite3.Connection) -> float:
    row = conn.execute(
        "SELECT COALESCE(SUM(MAX(cost_usd, 0.0)), 0.0) FROM spend WHERE ts >= ? AND (principal LIKE 'job:%' OR principal LIKE 'task:%')",
        (start_of_today_ms(),)).fetchone()
    return float(row[0] or 0.0)


def spent_today_usd(conn: sqlite3.Connection, *, since_ms: int | None = None) -> float:
    """What the ledger shows for today, local midnight to now: settled rows and live reservations, which
    have already claimed against the ceiling.

    `MAX(cost_usd, 0.0)` per row: writers refuse negatives, but one bad row must not drag every other
    reservation's headroom negative.
    """
    since = since_ms if since_ms is not None else start_of_today_ms()
    row = conn.execute(
        "SELECT COALESCE(SUM(MAX(cost_usd, 0.0)), 0.0) FROM spend WHERE ts >= ?",
        (since,)).fetchone()
    return float(row[0] or 0.0)


def reserve(conn: sqlite3.Connection, *, slug: str, model: str, tokens_in: int,
           tokens_out: int, estimated_cost_usd: float, room_hint_usd: float | None = None,
           ts_ms: int | None = None, holder: str | None = None, terms: RunTerms | None = None) -> tuple[int | None, str]:
    """Atomically check headroom and insert a provisional row. Returns `(row_id, "")` when
    admitted, `(None, detail)` when refused; nothing is inserted in the refused case.

    `BEGIN IMMEDIATE` takes the write lock before the read, so two concurrent reservations cannot both
    see headroom only one fits. `room_hint_usd` is `min()`'d in: it may only lower. `estimated_cost_usd`
    must be finite and non-negative, refused before the lock: a negative reservation fits any ceiling
    and drags every other row's spend down (`forward.py` validates `max_tokens` first).

    `holder` is who may settle the row (`open_model`); a row with none stays at its estimate.
    `terms` carries the gateway's two limits, read from the ledger: a task's run may not spend past its
    budget, children included (all rows under the original task's `root`), and a zero budget stays on
    this machine; all scheduled work together may not pass its share of the day (`jobs_share`).
    """
    if not math.isfinite(estimated_cost_usd) or estimated_cost_usd < 0:
        return None, (
            f"{model!r}'s estimated cost for this call is not a real, non-negative amount "
            f"({estimated_cost_usd!r}), so {slug!r} is refused rather than reserved.")
    ceiling, source = ceiling_usd()
    prune_daily(conn)
    conn.commit()  # ensure no implicit transaction is already open, before taking the lock
    conn.execute("BEGIN IMMEDIATE")
    try:
        spent = spent_today_usd(conn)
        remaining = max(0.0, ceiling - spent)
        if room_hint_usd is not None:
            remaining = min(remaining, float(room_hint_usd))
        refusal = _run_limits(conn, terms, estimated_cost_usd, ceiling, slug)
        if refusal:
            conn.execute("ROLLBACK")
            return None, refusal
        if estimated_cost_usd > remaining:
            conn.execute("ROLLBACK")
            return None, (
                f"the daily ceiling is ${ceiling:.2f}/day ({source}) and today's ledger "
                f"already shows ${spent:.2f} spent; this call's own estimate of "
                f"${estimated_cost_usd:.4f} would push it past that, so {slug!r} will not "
                f"be called.")
        cur = conn.execute(
            "INSERT INTO spend (ts, slug, model, tokens_in, tokens_out, cached_in, "
            "cost_usd, estimated, holder, root, principal) VALUES (?, ?, ?, ?, ?, 0, ?, 1, ?, ?, ?)",
            (ts_ms if ts_ms is not None else int(time.time() * 1000), slug, model,
             max(0, int(tokens_in)), max(0, int(tokens_out)), float(estimated_cost_usd), holder,
             terms.root if terms else "", terms.principal if terms else ""))
        row_id = cur.lastrowid
        conn.execute("COMMIT")
        return row_id, ""
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def stays_on_this_machine(slug: str) -> str:
    """The refusal for a call to `slug` by a run whose budget is $0, which is a run that stays on this machine."""
    return (f"this task stays on this machine (its budget is $0), so {slug!r} will not be called. "
            f"Raise its budget on the task to let it use a model that is not on this machine.")


def keeps_local(terms: RunTerms | None) -> bool:
    """Whether the run these terms name may use nothing off this machine: its budget is $0 (negative is no budget either). No terms is the standing bearer, which belongs to no run."""
    return terms is not None and terms.budget_usd is not None and terms.budget_usd <= 0


def _run_limits(conn: sqlite3.Connection, terms: RunTerms | None, estimate: float, ceiling: float, slug: str) -> str:
    """The reason a call is refused by the limits of the run it belongs to, or "". Called inside the reserve's write lock."""
    if terms is None:
        return ""
    if terms.budget_usd is not None and terms.root:
        spent_by_run = spent_by_run_usd(conn, terms.root)
        if spent_by_run + estimate > terms.budget_usd:
            if terms.budget_usd <= 0:
                return stays_on_this_machine(slug)
            return (f"this run reached its ${terms.budget_usd:.2f} budget: it has used ${spent_by_run:.2f} with its helpers, and this call's own "
                    f"estimate of ${estimate:.4f} would pass it, so {slug!r} will not be called.")
    if terms.principal.startswith(_SCHEDULED):
        cap = ceiling * jobs_share()
        spent_by_jobs = _spent_by_scheduled_today_usd(conn)
        if spent_by_jobs + estimate > cap:
            return (f"scheduled work may use ${cap:.2f} of the day's ${ceiling:.2f} ({jobs_share():.0%}) and has used ${spent_by_jobs:.2f}; this "
                    f"call's own estimate of ${estimate:.4f} would pass it, so {slug!r} will not be called until tomorrow.")
    return ""


def settle(conn: sqlite3.Connection, row_id: int, *, model: str, tokens_in: int,
          tokens_out: int, cached_in: int = 0, cache_write: int = 0, estimated: bool) -> float:
    """Overwrite a reservation with its final numbers. Returns the cost it settled to, or raises `NotOpen`.

    Priced with `core.cost.metering.estimate_cost`, the same function the room's ledger uses. `tokens_in` is
    everything the model read, cached included; the cached portion is subtracted as `event_for` does.
    `estimated=False` is the wire's reported usage; `estimated=True` an estimate from what arrived. Clamped
    to `>= 0`; a non-finite result falls back to the reservation's own estimate.
    """
    cached = max(0, int(cached_in or 0))
    written = max(0, int(cache_write or 0))
    fresh_in = max(0, int(tokens_in) - cached - written)
    tokens_out = max(0, int(tokens_out))
    cost = estimate_cost(model, fresh_in, tokens_out, cached, cache_write_5m=written)
    if cost is None:
        # The pricebook changed under a call in flight: 0.0 is the honest figure, not a guess.
        cost = 0.0
    elif not math.isfinite(cost):
        row = conn.execute("SELECT cost_usd FROM spend WHERE id = ?", (row_id,)).fetchone()
        cost = float(row["cost_usd"]) if row is not None else 0.0
    cost = max(0.0, cost)
    # `estimated = 1` is the settle-once gate: `open_model` is only a pre-check, and two settles that both passed it
    # would otherwise each overwrite the other's figures.
    closed = conn.execute(
        "UPDATE spend SET tokens_in = ?, tokens_out = ?, cached_in = ?, cost_usd = ?, "
        "estimated = ? WHERE id = ? AND estimated = 1",
        (fresh_in, tokens_out, cached, cost, int(bool(estimated)), row_id)).rowcount
    conn.commit()
    if not closed:
        raise NotOpen(f"reservation {row_id} is not open")
    return cost


def open_model(conn: sqlite3.Connection, row_id: int, holder: str) -> str | None:
    """The model a reservation was made for, or None when the row is gone, already holds real usage, or belongs to
    another holder (answered as absent, so a probe learns nothing). A priced row is closed: re-asking would rewrite the ledger."""
    row = conn.execute("SELECT model FROM spend WHERE id = ? AND estimated = 1 AND holder = ?",
                       (row_id, holder)).fetchone()
    return None if row is None else str(row["model"])


def discard(conn: sqlite3.Connection, row_id: int) -> None:
    """Remove a reservation for a call that never reached the wire at all (`hostd/restart.py` does so at start for the ones a restart found with no forward
    to a provider, or one the provider or the proxy refused). Never used on a row `settle()` has already priced from a real attempt — nothing here can undo a call that was actually sent. `prune`
    deletes by age."""
    conn.execute("DELETE FROM spend WHERE id = ?", (row_id,))
    conn.commit()


def prune(conn: sqlite3.Connection, *, now_ms: int | None = None) -> int:
    """Delete the rows past `RETENTION_DAYS`, log how many and from when, and return the count."""
    cutoff = (now_ms if now_ms is not None else int(time.time() * 1000)) - RETENTION_DAYS * _MS_PER_DAY
    oldest = conn.execute("SELECT MIN(ts) FROM spend WHERE ts < ?", (cutoff,)).fetchone()[0]
    if oldest is None:
        return 0
    removed = conn.execute("DELETE FROM spend WHERE ts < ?", (cutoff,)).rowcount
    conn.commit()
    _log.info("spend: removed %d row(s) older than %d days, the oldest from %s", removed, RETENTION_DAYS,
              _dt.datetime.fromtimestamp(oldest / 1000, _dt.timezone.utc).date().isoformat())
    return removed


def prune_daily(conn: sqlite3.Connection) -> None:
    """`prune` at most once a day, never raising. The day is stamped BEFORE the delete: one that fails (a writer holds the lock) backs off for the day too,
    or each call would wait out the 30 s busy timeout before it was admitted."""
    global _last_prune
    now = time.monotonic()
    if _last_prune and now - _last_prune < PRUNE_EVERY_S:
        return
    _last_prune = now
    try:
        prune(conn)
    except sqlite3.Error as exc:
        _log.error("spend: pruning failed: %s", exc)
