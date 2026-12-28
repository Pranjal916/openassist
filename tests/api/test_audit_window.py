"""`GET /audit?since=…&until=…` is the owner's day, not the gateway's."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from core.api.v1.ledger import _audit_lines


def _write(directory, name, records):
    (directory / name).write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def _ms(y, m, d, h, mi=0):
    return int(datetime(y, m, d, h, mi, tzinfo=timezone.utc).timestamp() * 1000)


def test_a_window_spans_the_two_utc_files_a_local_day_touches(tmp_path):
    # A day that starts at 07:00 UTC (midnight in UTC-7) ends at 07:00 UTC the next morning: two files.
    _write(tmp_path, "gateway-20261105.jsonl", [
        {"trace_id": "before", "decision": "allow", "ts_ms": _ms(2026, 11, 5, 6, 59)},
        {"trace_id": "a", "decision": "allow", "ts_ms": _ms(2026, 11, 5, 7, 0)},
        {"trace_id": "b", "decision": "allow", "ts_ms": _ms(2026, 11, 5, 23, 30)}])
    _write(tmp_path, "gateway-20261106.jsonl", [
        {"trace_id": "c", "decision": "allow", "ts_ms": _ms(2026, 11, 6, 6, 59)},
        {"trace_id": "after", "decision": "allow", "ts_ms": _ms(2026, 11, 6, 7, 0)}])

    got = _audit_lines(tmp_path, 100, since_ms=_ms(2026, 11, 5, 7), until_ms=_ms(2026, 11, 6, 7))

    assert got["total"] == 3 and {r["trace_id"] for r in got["lines"]} == {"a", "b", "c"}
    assert got["files"] == ["gateway-20261106.jsonl", "gateway-20261105.jsonl"]


def test_a_file_before_the_window_is_not_read_and_a_row_with_no_time_is_outside_it(tmp_path):
    _write(tmp_path, "gateway-20261104.jsonl", [{"trace_id": "old", "decision": "allow", "ts_ms": _ms(2026, 11, 4, 12)}])
    _write(tmp_path, "gateway-20261105.jsonl", [
        {"trace_id": "timeless", "decision": "allow"},
        {"trace_id": "in", "decision": "allow", "ts_ms": _ms(2026, 11, 5, 12)},
        {"trace_id": "odd", "decision": "allow", "ts_ms": "noon"},
        {"trace_id": "flag", "decision": "allow", "ts_ms": True}])

    got = _audit_lines(tmp_path, 100, since_ms=_ms(2026, 11, 5, 0))

    assert got["files"] == ["gateway-20261105.jsonl"]
    assert [r["trace_id"] for r in got["lines"]] == ["in"] and got["total"] == 1


def test_the_window_applies_before_the_total_is_counted_and_beside_the_other_filters(tmp_path):
    rows = [{"trace_id": f"t{i}", "decision": "allow" if i % 2 else "deny", "ts_ms": _ms(2026, 11, 5, 8 + i)} for i in range(8)]
    _write(tmp_path, "gateway-20261105.jsonl", rows)

    got = _audit_lines(tmp_path, 2, decision="allow", since_ms=_ms(2026, 11, 5, 10), until_ms=_ms(2026, 11, 5, 14))

    # hours 10..13 are t2..t5; the odd ones, t3 and t5, were allowed
    assert got["total"] == 2 and got["truncated"] is False
    assert {r["trace_id"] for r in got["lines"]} == {"t3", "t5"}


def test_no_window_is_no_cut(tmp_path):
    _write(tmp_path, "gateway-20261105.jsonl", [{"trace_id": "x", "decision": "allow"}])
    assert _audit_lines(tmp_path, 100)["total"] == 1
