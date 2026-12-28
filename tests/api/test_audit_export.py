"""`GET /audit/export.csv`: the gateway's record as a file the owner can open anywhere."""

from __future__ import annotations

import csv
import io
import json

import pytest

from core.api.v1.ledger import CSV_COLUMNS, _csv_cell

CSV = "/api/v1/audit/export.csv"


def _client(tmp_path, monkeypatch, rows):
    from fastapi.testclient import TestClient

    from core.api import create_app
    from tests.doubles import fresh_db

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    logs = tmp_path / "audit"
    logs.mkdir()
    monkeypatch.setattr("core.security.audit.audit_dir", lambda: logs)
    (logs / "gateway-20261106.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    return client


#: In the order the gateway writes them: the older row first, so the read gives the newest first.
ROWS = [
    {"ts_ms": 1_793_972_000_000, "trace_id": "t2", "tool": "=HYPERLINK(\"http://evil\")", "ns": "@work", "decision": "allow",
     "rule": "allowed", "host": "-2+3"},
    {"ts_ms": 1_793_973_000_000, "trace_id": "t1", "tool": "mcp__github__create_issue", "ns": "work", "decision": "need_approval",
     "rule": "plugin-ask", "host": "api.github.com", "input_digest": "SECRET BODY", "path": "/home/me/secret.txt"},
]


def test_the_file_has_the_named_columns_and_none_of_a_calls_arguments(tmp_path, monkeypatch):
    got = _client(tmp_path, monkeypatch, ROWS).get(CSV)
    assert got.status_code == 200
    assert got.headers["content-type"].startswith("text/csv")
    assert got.headers["content-disposition"].startswith('attachment; filename="audit-')
    assert "SECRET BODY" not in got.text and "secret.txt" not in got.text
    table = list(csv.reader(io.StringIO(got.text)))
    assert tuple(table[0]) == CSV_COLUMNS
    first = dict(zip(CSV_COLUMNS, table[1], strict=True))
    assert first["tool"] == "mcp__github__create_issue" and first["plugin"] == "github" and first["time"].endswith("Z")
    assert first["decision"] == "need_approval" and first["host"] == "api.github.com"


def test_a_cell_a_stranger_chose_cannot_be_a_formula(tmp_path, monkeypatch):
    table = list(csv.reader(io.StringIO(_client(tmp_path, monkeypatch, ROWS).get(CSV).text)))
    second = dict(zip(CSV_COLUMNS, table[2], strict=True))
    assert second["tool"].startswith("'=") and second["ns"].startswith("'@") and second["host"].startswith("'-")


@pytest.mark.parametrize("cell, safe", [("=1+1", "'=1+1"), ("+1", "'+1"), ("-1", "'-1"), ("@x", "'@x"), ("\tx", "'\tx"),
                                        ("\rx", "'\rx"), ("plain", "plain"), ("", ""), (None, ""), (7, "7")])
def test_every_formula_lead_is_quoted_and_nothing_else_is_touched(cell, safe):
    assert _csv_cell(cell) == safe


def test_the_export_takes_the_logs_filters_and_refuses_the_same_bad_ones(tmp_path, monkeypatch):
    api = _client(tmp_path, monkeypatch, ROWS)
    only = list(csv.reader(io.StringIO(api.get(CSV, params={"decision": "allow"}).text)))
    assert len(only) == 2 and only[1][CSV_COLUMNS.index("trace_id")] == "t2"
    newer = list(csv.reader(io.StringIO(api.get(CSV, params={"since": 1_793_972_500_000}).text)))
    assert len(newer) == 2 and newer[1][CSV_COLUMNS.index("trace_id")] == "t1"
    assert api.get(CSV, params={"day": "yesterday"}).status_code == 400
    assert api.get(CSV, params={"plugin": "Bad Name!"}).status_code == 400


def test_no_log_is_a_file_with_only_its_header(tmp_path, monkeypatch):
    api = _client(tmp_path, monkeypatch, [])
    assert list(csv.reader(io.StringIO(api.get(CSV).text))) == [list(CSV_COLUMNS)]
