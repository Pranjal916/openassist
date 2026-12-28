"""Demote, don't forget (gh-1122): a note due for review asks once to be re-confirmed."""

from __future__ import annotations

import pytest

from tests.doubles import fresh_db
from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.app import retrieval
from core.memory.app import review as review_mod
from tests.doubles import write_note

TODAY = "2026-10-14"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setattr(folder, "today", lambda now=None: TODAY)
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def _area(slug: str, *, as_of: str, volatility: str = "slow", review: str = "", claim: str = "x"):
    extra = f"review: {review}\n" if review else ""
    write_note(f"memory/areas/{slug}.md",
               f"---\ntitle: {slug.title()}\nas_of: {as_of}\nvolatility: {volatility}\n{extra}---\n"
               f"## Claims\n- {claim} — curation, from memory/{as_of}.md, {as_of}\n")


def test_a_note_past_its_review_date_and_a_stale_fast_note_each_ask_once(mem):
    _area("money", as_of="2026-09-01", review="2026-10-01")
    _area("work", as_of="2026-07-01", volatility="fast")
    _area("home", as_of="2026-09-20", review="2026-12-01")        # not due
    _area("health", as_of="2026-10-10", volatility="fast")        # fast, but fresh
    got = review_mod.propose(mem, trace_id="t", day="2026-10-13")
    assert sorted(d["decision"] for d in got) == ["review-due", "review-due"]
    held = folder.read(folder.PENDING_FILE)
    assert "Is Money still true?" in held and "Is Work still true?" in held
    assert "Home" not in held and "Health" not in held
    assert review_mod.propose(mem, trace_id="t2", day="2026-10-14") == [], "asked twice"


def test_a_review_proposal_deletes_and_hides_nothing(mem):
    _area("work", as_of="2026-01-01", volatility="fast", claim="Dana works on Atlas")
    review_mod.propose(mem, trace_id="t", day=TODAY)
    index_mod.reindex(mem)
    assert [c.text for c in folder.claims("memory/areas/work.md")] == ["Dana works on Atlas"]
    assert [h.text for h in retrieval.search(mem, "Atlas")] == ["Dana works on Atlas"]


def test_a_stale_fast_claim_sinks_below_a_fresh_one_and_says_when_it_was_confirmed(mem):
    _area("work", as_of="2026-01-10", volatility="fast",
          claim="Dana's current project: Atlas")
    write_note("memory/2026-09-30.md",
               "# 2026-09-30\n- Dana moved to the Helios rollout as her project right now — "
               "you, chat, 2026-09-30\n")
    index_mod.reindex(mem)
    hits = retrieval.search(mem, "what is Dana's current project", limit=5)
    assert "Helios" in hits[0].text and "Atlas" in hits[-1].text
    assert hits[0].stale is False and hits[-1].stale is True
    block, _used = retrieval.memory_block(mem, "what is Dana's current project", head=False)
    assert "(last confirmed 2026-01-10) Dana's current project: Atlas" in block
    assert "last confirmed" not in block.split("Helios")[1].split("\n")[0]


def test_the_stale_sink_needs_the_fast_window_not_just_age(mem):
    _area("work", as_of="2026-01-10", volatility="slow", claim="Dana's current project: Atlas")
    index_mod.reindex(mem)
    assert retrieval.search(mem, "Dana current project")[0].stale is False


def test_equal_scores_go_newest_as_of_first(mem):
    for slug, as_of in (("aaa", "2026-03-01"), ("bbb", "2026-05-01")):
        write_note(f"memory/areas/{slug}.md",
                   f"---\nas_of: {as_of}\n---\n- The gate code is 4821 — curation, from here\n")
    index_mod.reindex(mem)
    assert [h.path for h in retrieval.search(mem, "gate code", limit=5)][0] == "memory/areas/bbb.md"


def test_review_proposal_surfaces_in_the_nightly_decisions(mem):
    from core.jobs import builtin
    _area("work", as_of="2026-01-01", volatility="fast")
    builtin._extract_then_curate(mem, "tr", day="2026-10-13", attended=False)
    rows = mem.execute("SELECT decision FROM memory_decisions WHERE trace_id = 'tr'").fetchall()
    assert "review-due" in [r[0] for r in rows]


def test_a_held_question_does_not_use_up_the_nights_quota(mem):
    cap = review_mod.caps_mod.caps()["facts_per_day"]
    for i in range(cap + 3):
        _area(f"n{i:02d}", as_of=f"2026-01-{i + 1:02d}", volatility="fast")
    assert len(review_mod.propose(mem, trace_id="t1", day=TODAY)) == cap
    assert len(review_mod.propose(mem, trace_id="t2", day=TODAY)) == 3, "note past the cap never asked"


def test_a_failed_review_pass_is_said_in_the_run_summary(mem, monkeypatch):
    from core.jobs import builtin
    from core.memory.adapters.inprocess import InProcessMemoryService
    def boom(self, **kw):
        raise RuntimeError("index gone\nsecond line")
    monkeypatch.setattr(InProcessMemoryService, "review_due", boom)
    out = builtin._extract_then_curate(mem, "tr", day="2026-10-13", attended=False)
    assert "review failed: RuntimeError: index gone" in out


def test_a_struck_review_question_is_asked_again_while_the_note_stays_due(mem):
    from core.memory.app import pending as pending_mod
    _area("money", as_of="2026-09-01", review="2026-10-01")
    first = review_mod.propose(mem, trace_id="t", day="2026-10-13")
    assert len(first) == 1
    assert review_mod.propose(mem, trace_id="t", day="2026-10-13") == [], "asked while pending"
    assert pending_mod.strike_one(mem, review_mod.REVIEW_DUE, first[0]["claim"],
                                  "2026-10-13", "t") == 1
    assert len(review_mod.propose(mem, trace_id="t", day="2026-10-14")) == 1
