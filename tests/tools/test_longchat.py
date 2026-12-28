"""`tools/longchat/run.py` (smoke): a good cloud run meets every target. The bench itself needs a running dev stack."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "longchat" / "run.py"


@pytest.fixture
def bench():
    spec = importlib.util.spec_from_file_location("longchat_run", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["longchat_run"] = module
    spec.loader.exec_module(module)
    return module


def _call(read, cached, ts=1_000_000, **extra):
    return {"kind": "model_call", "tokens_in": read - cached, "cache_read": cached, "ts": ts, "latency_ms": 1_000, **extra}


def _run(lane="cloud", **kw):
    summary = {"rung": "summary", "outcome": "summarised", "caller": "auto", "trigger": 148_000, "before": 150_000, "after": 38_000,
               "summariser": {"tokens_in": 100_000, "cached_in": 99_000}}
    turns = [{"kind": "work", "ttft_ms": 3_000, "calls": [_call(50_000, 45_000)], "passes": [], "summary_passes": 0},
             {"kind": "work", "ttft_ms": 20_000, "calls": [_call(150_000, 140_000, ts=1_010_000)], "passes": [summary], "summary_passes": 1},
             {"kind": "work", "ttft_ms": 3_500, "calls": [_call(40_000, 36_000, ts=1_020_000)], "passes": [], "summary_passes": 0},
             {"kind": "work", "ttft_ms": 24_000, "calls": [_call(150_000, 140_000, ts=1_030_000)], "passes": [{**summary, "before": 149_000, "after": 39_000}], "summary_passes": 1}]
    return {"lane": lane, "model": "m", "turns": turns, "quiz": {"right": 9, "wrong": ["inv2"]}, "recalled": 5, "compact_kept": True, "rule_broken": [], "rejections": 0, "eighty": "answered", **kw}


def test_a_good_cloud_run_meets_every_target(bench):
    rows = bench.measures(_run())
    assert [r["measure"] for r in rows if r["met"] is False] == [], rows
    by = {r["measure"]: r for r in rows}
    assert by["Summary passes"]["got"] == "2 (2 good)" and by["Quiz after the second pass"]["got"] == "9 of 10"
    assert by["Cache read on the summary call (worst)"]["got"] == "99%"
