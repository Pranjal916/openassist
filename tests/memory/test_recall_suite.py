"""The hermetic recall suite: p@1 and MRR of `core.memory.app.retrieval.search` against a fixed memory folder."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.doubles import fresh_db
from core.memory.adapters import index as index_mod
from core.memory.app import retrieval

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "recall"
PROBES = json.loads((REPO / "core" / "views" / "eval" / "recall_probes.json").read_text())["queries"]
BASELINE = json.loads((REPO / "core" / "views" / "eval" / "recall_baseline.json").read_text())

TOP_K = 3


@pytest.fixture
def recall_conn(tmp_path, monkeypatch):
    memory_dir = tmp_path / "memory"
    shutil.copytree(FIXTURE, memory_dir)
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(memory_dir))
    conn = fresh_db(tmp_path / "m.db")
    index_mod.reindex(conn)
    yield conn
    conn.close()


#: Large enough to return every claim the fixture's FTS match set can produce, so the distractor check sees
#: both the correct claim and its trap ranked against each other rather than truncated out of view.
ALL_CLAIMS = 1000


def _ranked(conn, query: str, *, limit: int = TOP_K) -> list[tuple[str, int]]:
    return [(h.path, h.line_no) for h in retrieval.search(conn, query, limit=limit)]


def test_the_fixture_and_probe_file_agree_on_every_gold_line(recall_conn):
    """A `gold`/`correct`/`trap` naming a line the fixture does not carry would make every other
    assertion meaningless."""
    from core.memory.adapters import folder

    by_path: dict[str, set[int]] = {}

    def check(probe_id: str, ref: dict) -> None:
        path = ref["path"]
        if path not in by_path:
            by_path[path] = {c.line_no for c in folder.claims(path)}
        assert ref["line_no"] in by_path[path], f"{probe_id}: no claim at {path}:{ref['line_no']}"

    for probe in PROBES:
        if probe["class"] == "distractor":
            check(probe["id"], probe["correct"])
            check(probe["id"], probe["trap"])
        else:
            check(probe["id"], probe["gold"])


def test_every_probe_class_is_handled():
    """A class no test below scores would pass silently; a new one must be handled here first."""
    handled = {"exact", "update", "negation", "distractor", "paraphrase"}
    assert {p["class"] for p in PROBES} <= handled


def test_exact_update_and_negation_meet_the_pre_registered_floor(recall_conn):
    scored = [p for p in PROBES if p["class"] in BASELINE["classes_scored"]]
    assert scored, "the baseline names classes this file no longer scores"
    hits_at_1 = 0
    reciprocal_ranks: list[float] = []
    for probe in scored:
        gold = (probe["gold"]["path"], probe["gold"]["line_no"])
        ranked = _ranked(recall_conn, probe["query"])
        hits_at_1 += int(bool(ranked) and ranked[0] == gold)
        rank = (ranked.index(gold) + 1) if gold in ranked else None
        reciprocal_ranks.append(1.0 / rank if rank else 0.0)

    p_at_1 = hits_at_1 / len(scored)
    mrr = sum(reciprocal_ranks) / len(reciprocal_ranks)
    print(f"\nrecall suite: p@1={p_at_1:.3f} (floor {BASELINE['p_at_1']:.3f}), "
         f"mrr={mrr:.3f} (floor {BASELINE['mrr']:.3f}), n={len(scored)}")
    assert p_at_1 >= BASELINE["p_at_1"], (
        f"p@1 {p_at_1:.3f} fell below the pre-registered floor {BASELINE['p_at_1']:.3f} — "
        f"fix the ranking, not this assertion")
    assert mrr >= BASELINE["mrr"], f"MRR {mrr:.3f} fell below the pre-registered floor {BASELINE['mrr']:.3f}"


def test_distractor_queries_rank_the_correct_claim_above_its_trap(recall_conn):
    for probe in [p for p in PROBES if p["class"] == "distractor"]:
        correct = (probe["correct"]["path"], probe["correct"]["line_no"])
        trap = (probe["trap"]["path"], probe["trap"]["line_no"])
        # The unfloored ranking: a trap sharing only a common word is a floor miss, not a rank.
        ranked = [(h.path, h.line_no) for h in
                  index_mod.search_claims(recall_conn, probe["query"], limit=ALL_CLAIMS)]
        assert correct in ranked, f"{probe['id']}: correct claim {correct} missing from {ranked}"
        assert trap in ranked, f"{probe['id']}"
        assert ranked.index(correct) < ranked.index(trap), f"{probe['id']}"


def test_paraphrase_is_reported_and_its_failures_match_the_honest_baseline(recall_conn):
    """Synonymy is outside what keyword FTS can do: the set of failing ids must match `recall_baseline.json`."""
    failing = []
    for probe in [p for p in PROBES if p["class"] == "paraphrase"]:
        gold = (probe["gold"]["path"], probe["gold"]["line_no"])
        ranked = _ranked(recall_conn, probe["query"])
        ok = bool(ranked) and ranked[0] == gold
        print(f"paraphrase {probe['id']}: {'OK' if ok else 'MISS'} — {probe['query']!r} "
             f"gold={gold} top={ranked[:1]}")
        if not ok:
            failing.append(probe["id"])
    assert sorted(failing) == sorted(BASELINE["paraphrase_failing"]), 'paraphrase failures changed'
