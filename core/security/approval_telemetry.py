"""The fatigue telemetry: per-class approve rate, tap latency, streak and trend.

A statistical read over decided `approvals` rows, computed fresh on each call. Re-exported by
`core/security/approvals.py` (`telemetry_classes`). There is no "trending toward auto-approve"
trigger: a nudge toward approving faster contradicts what a card is for.

Rows nobody decided (`decision = 'expired'`, `decided_via` 'expired'/'withdrawn'/'stopped'/'revoked')
must not count: see `telemetry_classes`.
"""

from __future__ import annotations

import sqlite3

from core.security.rulewords import rule_name

__all__ = ["telemetry_classes"]

#: How many taps are compared, first N against last N; also the floor below which `trend` stays None.
_TREND_WINDOW = 5


def _class_key(row: sqlite3.Row) -> tuple[str, str, str]:
    """The telemetry class a decided (or pending) row belongs to: `(rule name, tool, ns)`.

    Through `rule_name()`, so old and new rule id spellings join one class. `MODEL:delete` is matched
    raw, as `_risk_for` does: `rule_name()` would collapse it to "delete".
    """
    raw = row["rule"] or ""
    key = raw if raw == "MODEL:delete" else rule_name(raw)
    return (key, row["tool"] or "", row["ns"] or "")


def _median(values: list[int]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _approved_streak(members: list[sqlite3.Row]) -> int:
    """How many decisions in a row, counting back from the newest, were approvals.
    `members` is chronological ascending; a single non-approval anywhere before the tail
    ends the count — this is "approved N straight", not "approved N of the last M"."""
    streak = 0
    for member in reversed(members):
        if member["decision"] != "approved":
            break
        streak += 1
    return streak


def _trend(taps: list[int]) -> str | None:
    """Whether the median tap of the last `_TREND_WINDOW` taps is falling, flat or rising against the first `_TREND_WINDOW`, or None when there are fewer than
    `2 * _TREND_WINDOW` taps. `taps` is the tap-eligible (non-bulk) subset: a bulk decide's rows are approvals, not taps.
    """
    if len(taps) < 2 * _TREND_WINDOW:
        return None
    median_first, median_last = _median(taps[:_TREND_WINDOW]), _median(taps[-_TREND_WINDOW:])
    if median_first <= 0:
        return None
    if median_last < median_first * 0.8:
        return "falling"
    if median_last > median_first * 1.2:
        return "rising"
    return "flat"


def telemetry_classes(conn: sqlite3.Connection) -> list[dict]:
    """Per-class approve rate, tap latency, streak and trend: the fatigue telemetry.

    Class key is `(rule, tool, ns)`. Bulk-decided rows count in the approve rate but not the tap
    median (one tick for ten rows is not ten fast taps). `decided_via IS NULL` (rows older than the
    column) counts as a tap. Tap eligibility is an allowlist (`decided_via in (None, 'single')`),
    so a future value never leaks in by default.

    Excluded entirely, in SQL: `decision = 'expired'` (`expire_stale`; nobody decided), and
    `decided_via` 'stopped'/'revoked' (a verdict on the run, not on the card's class).
    """
    rows = conn.execute(
        "SELECT rule, tool, ns, decision, decided_at, requested_at, decided_via "
        "FROM approvals WHERE decided_at IS NOT NULL AND decision IS NOT NULL "
        "AND decision != 'expired' AND COALESCE(decided_via, '') NOT IN ('stopped', 'revoked') "
        "ORDER BY decided_at ASC, id ASC"
    ).fetchall()

    by_class: dict[tuple[str, str, str], list[sqlite3.Row]] = {}
    for row in rows:
        by_class.setdefault(_class_key(row), []).append(row)

    out = []
    for (rule, tool, ns), members in by_class.items():
        n = len(members)
        approved = sum(1 for m in members if m["decision"] == "approved")
        # The tap-eligible subset, read once for the median, streak and trend; only `approve_rate` uses all `members`.
        tap_eligible = [m for m in members if m["decided_via"] in (None, "single")]
        taps = [
            m["decided_at"] - m["requested_at"] for m in tap_eligible
            if m["decided_at"] is not None and m["requested_at"] is not None
        ]
        trend = _trend(taps)
        out.append({
            "class": {"rule": rule, "tool": tool, "ns": ns},
            "n": n,
            "approve_rate": approved / n if n else 0.0,
            "median_tap_ms": _median(taps) if taps else None,
            "streak": _approved_streak(tap_eligible),
            "trend": trend,
        })
    out.sort(key=lambda c: -c["streak"])
    return out
