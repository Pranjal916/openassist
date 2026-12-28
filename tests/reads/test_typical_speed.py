"""How long a model usually takes to say its first word, read off the usage ledger."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.inference import modelcache
from core.views.reads import usage
from core.types import now_ms
from tests.doubles import fresh_db

DAY = 86_400_000


def _call(db, provider, model, timings, *, ts=None):
    db.execute("INSERT INTO events (trace_id, ts, kind, provider, model, tokens_in, tokens_out, timings) VALUES ('t', ?, 'model_call', ?, ?, 10, 5, ?)",
               (ts or now_ms(), provider, model, timings if isinstance(timings, str) or timings is None else json.dumps(timings)))


def test_the_typical_first_word_is_the_median_of_the_calls_that_recorded_one(db):
    for ms in (900, 1100, 40_000):                                   # one cold start among warm answers
        _call(db, "ollama-local", "qwen3.8", {"ttft_ms": ms})
    _call(db, "anthropic", "claude-haiku-5", {"ttft_ms": 600})
    _call(db, "anthropic", "claude-haiku-5", {"ttft_ms": 800})
    assert usage.typical_first_word_ms(db) == {"ollama-local/qwen3.8": 1100, "anthropic/claude-haiku-5": 700}


def test_only_the_latest_calls_inside_the_window_are_read(db):
    _call(db, "p", "old", {"ttft_ms": 9_000}, ts=now_ms() - (usage.SPEED_DAYS + 1) * DAY)
    for n in range(usage.SPEED_CALLS):
        _call(db, "p", "many", {"ttft_ms": 5_000}, ts=now_ms() - (n + 100) * 1000 - 3_000_000)     # the older fifty are slow...
    for n in range(usage.SPEED_CALLS):
        _call(db, "p", "many", {"ttft_ms": 100}, ts=now_ms() - n * 1000)                          # ...the latest fifty are fast
    got = usage.typical_first_word_ms(db)
    assert "p/old" not in got and got["p/many"] == 100


def test_a_call_that_recorded_no_first_word_counts_for_nothing(db):
    _call(db, "p", "m", None)                                        # nobody watched it stream
    _call(db, "p", "m", {"attempts": []})                            # timings without a first word
    _call(db, "p", "m", {"ttft_ms": 0})
    _call(db, "p", "m", {"ttft_ms": "fast"})
    _call(db, "p", "m", "not json at all {")                         # the untrusted room wrote this
    assert usage.typical_first_word_ms(db) == {}
    _call(db, "p", "m", {"ttft_ms": 2_000})
    assert usage.typical_first_word_ms(db) == {"p/m": 2_000}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    modelcache.remember("ollama-local", ["qwen3.8", "qwen2.5:7b-instruct"])
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    for ms in (1000, 3000, 2000):
        _call(conn, "ollama-local", "qwen3.8", {"ttft_ms": ms})
    conn.commit()
    conn.close()
    return TestClient(create_app(db_path))


def test_the_models_read_carries_typical_ms_and_null_where_nothing_was_watched(api):
    rows = {r["id"]: r for r in api.get("/api/v1/models").json()["data"]}
    assert rows["ollama-local/qwen3.8"]["typical_ms"] == 2000
    assert rows["ollama-local/qwen2.5:7b-instruct"]["typical_ms"] is None
    assert rows["openassist-auto"]["typical_ms"] is None


def test_the_chain_read_carries_each_members_typical_ms_too(api, monkeypatch):
    """The Models page warns on a chain member that is slow to start from this number, so it rides the member's own row."""
    from core.inference import resolve as resolve_mod

    monkeypatch.setattr(resolve_mod, "resolve", lambda role, **kw: resolve_mod.Resolved(
        (("ollama-local", "qwen3.8"), ("ollama-local", "qwen2.5:7b-instruct")), role, "", resolve_mod.RULE_ROLE_CHAIN))
    members = {m["model"]: m for m in api.get("/api/v1/models/chain").json()["chain"]}
    assert members["ollama-local/qwen3.8"]["typical_ms"] == 2000
    assert members["ollama-local/qwen2.5:7b-instruct"]["typical_ms"] is None
