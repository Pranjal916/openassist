"""`audit_read` serves the count a flooded caller lost: the sentinel's `audit-dropped` row carries
its own sentence (a number of rows and two times, from fixed words), so the analyst can see how
many rows a day is missing. Every other tool's reason stays out of what is served, because it can
hold text a caller chose.
"""

from __future__ import annotations

import json
import types

import pytest

from core.security import audit_read as audit_read_mod

DROPPED_REASON = ("3 row(s) from this caller were not written between ts_ms 1700000000000 and "
                  "1700000000005: its audit queue stayed full past the record deadline, and each was a "
                  "record of something already decided or done")
ROWS = [
    {"ts_ms": 1, "trace_id": "t1", "span_id": "s1", "ns": "memory", "tool": "bash", "decision": "deny",
     "rule": "irreversible", "reason": "rm -rf /home/owner/secret-plans"},
    {"ts_ms": 2, "ns": "audit", "tool": "audit-dropped", "decision": "allow", "rule": "allowed",
     "reason": DROPPED_REASON, "caller": "cap:d935abe9c2a6355f", "prev": "genesis"},
]


@pytest.fixture
def audit_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path))
    (tmp_path / "gateway-20261014.jsonl").write_text("\n".join(json.dumps(r) for r in ROWS) + "\n")
    return tmp_path


def _read():
    allow = types.SimpleNamespace(allowed=True, rule="allowed", reason="")
    return audit_read_mod.audit_read("decisions", "2026-10-14", trace_id="tr", authorize=lambda **_: allow)


def test_a_served_audit_dropped_row_carries_its_reason(audit_dir):
    """Measured: the reason on the `audit-dropped` row. Control: the `bash` row beside it serves none."""
    rows = {r["tool"]: r for r in _read()["rows"]}
    assert rows["audit-dropped"]["reason"] == DROPPED_REASON
    assert "reason" not in rows["bash"], "a reason a caller could have chosen is never served"
    assert "secret-plans" not in json.dumps(_read())
