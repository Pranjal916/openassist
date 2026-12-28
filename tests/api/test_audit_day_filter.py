"""`GET /audit?day=…` answered every valid day with an empty log, as a 200."""

from __future__ import annotations

import json

import pytest

from core.api.v1.ledger import AUDIT_FILE_WINDOW, _audit_lines


def _write(directory, name, records):
    path = directory / name
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


@pytest.mark.parametrize("filename", ["gateway-20260819.jsonl", "gateway-2026-08-19.jsonl"])
def test_an_iso_day_finds_the_log_however_the_file_spells_it(tmp_path, filename):
    _write(tmp_path, filename, [{"trace_id": "t1", "decision": "allow"},
                                {"trace_id": "t2", "decision": "deny"}])
    _write(tmp_path, "gateway-20260818.jsonl", [{"trace_id": "t3", "decision": "allow"}])

    got = _audit_lines(tmp_path, day="2026-08-19", trace_id=None, limit=100)

    assert got["total"] == 2, f"asking for 2026-08-19 against {filename} returned {got['total']} lines"
    assert {r["trace_id"] for r in got["lines"]} == {"t1", "t2"}
    assert got["files"] == [filename]


def test_a_day_with_no_log_is_still_empty(tmp_path):
    """The filter must not have been widened into no filter at all."""
    _write(tmp_path, "gateway-20260818.jsonl", [{"trace_id": "t3"}])
    got = _audit_lines(tmp_path, day="2026-08-19", trace_id=None, limit=100)
    assert got["total"] == 0 and got["files"] == []


def test_the_file_list_names_the_files_that_were_actually_read(tmp_path):
    """`total` counts lines from the newest `AUDIT_FILE_WINDOW` files."""
    window = AUDIT_FILE_WINDOW
    for i in range(window + 5):
        _write(tmp_path, f"gateway-2026080{i:02d}.jsonl", [{"trace_id": f"t{i}"}])

    got = _audit_lines(tmp_path, day=None, trace_id=None, limit=100)

    assert len(got["files"]) == window, f"{len(got['files'])} files named beside a count taken from {window} of them"
    assert got["total"] == window
