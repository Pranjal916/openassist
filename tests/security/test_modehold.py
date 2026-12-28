"""`core.security.modehold.file_mode_hold`: idempotent on (trace_id, span_id), so a resumed loop re-
arriving at the same span cannot stack a second card for one decision.
"""

from __future__ import annotations

from core.security.modehold import file_mode_hold


def _file(db, **over):
    kw = dict(rule="MODE:ask", reason="ask mode holds this call", trace_id="t1",
              span_id="toolu_1", ns="owner", tool="Bash", input_digest="ls",
              input_sha256="a" * 64)
    kw.update(over)
    return file_mode_hold(db, **kw)


def _rows(db) -> int:
    return db.execute("SELECT COUNT(*) FROM approvals").fetchone()[0]


def test_filing_the_same_span_twice_returns_one_id_and_writes_one_row(db):
    first = _file(db)
    second = _file(db, reason="re-arrived after a resume")
    assert first and second == first
    assert _rows(db) == 1


def test_a_passing_twin_proves_a_different_span_files_its_own_row(db):
    first = _file(db)
    second = _file(db, span_id="toolu_2")
    assert second != first
    assert _rows(db) == 2
