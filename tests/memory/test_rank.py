"""Hybrid ranking (`core.memory.app.rank`): reciprocal rank fusion with its arithmetic spelled out."""

from __future__ import annotations

import pytest

from core.memory.adapters.index import ClaimHit
from core.memory.app import rank


def hit(n: int, *, source: str = "[own] you, chat, 2026-02-01", area: str = "", fast: bool = False, as_of: str = "", stale: bool = False) -> ClaimHit:
    return ClaimHit(path=f"memory/2026-02-{n:02d}.md", line_no=n, day=None, text=f"claim {n}", source=source, score=0.0, title="", as_of=as_of, stale=stale, area=area, fast=fast)


def texts(found) -> list[str]:
    return [h.text for h in found]


def test_a_claim_both_arms_found_scores_the_sum_of_two_rank_steps_and_beats_one_that_only_one_found():
    both, kw_only, vec_only = hit(1), hit(2), hit(3)
    out = rank.fuse([kw_only, both], [(vec_only, 0.9), (both, 0.8)], limit=8)
    assert texts(out)[0] == "claim 1"
    by_text = {h.text: h.score for h in out}
    assert by_text["claim 1"] == pytest.approx(1 / (rank.RRF_K + 2) + 1 / (rank.RRF_K + 2))
    assert by_text["claim 2"] == pytest.approx(1 / (rank.RRF_K + 1))
    assert by_text["claim 3"] == pytest.approx(1 / (rank.RRF_K + 1))


def test_the_scores_are_narrow_and_a_rank_30_hit_is_worth_a_third_of_a_rank_1_hit_in_one_arm():
    assert 1 / (rank.RRF_K + 30) / (1 / (rank.RRF_K + 1)) == pytest.approx(61 / 90)
    assert 2 / (rank.RRF_K + 1) == pytest.approx(0.0328, abs=1e-4)


def test_the_lens_adds_a_bonus_and_never_multiplies_so_it_cannot_rescue_a_poor_match(monkeypatch):
    monkeypatch.setattr(rank, "SPACE_BONUS", 0.001)
    far = [hit(1)] + [hit(n) for n in range(3, 12)] + [hit(2, area="homelab")]            # the lens claim is at rank 11: 1/71 against 1/61 is 0.0023 behind
    out = rank.fuse(far, [], limit=8, area="homelab")
    assert texts(out)[0] == "claim 1" and "claim 2" not in texts(out)[:3]
    near = [hit(1), hit(2, area="homelab")]                                               # one rank apart: 1/61 - 1/62 is 0.00026, under the bonus
    assert texts(rank.fuse(near, [], limit=8, area="homelab"))[0] == "claim 2"
    assert texts(rank.fuse(near, [], limit=8, area=None))[0] == "claim 1", "no space, no lens"
    assert texts(rank.fuse(near, [], limit=8, area="work"))[0] == "claim 1", "another space's area gets nothing"
    monkeypatch.setattr(rank, "SPACE_BONUS", 0.0)
    assert texts(rank.fuse(near, [], limit=8, area="homelab"))[0] == "claim 1"


def test_recency_wears_only_a_fast_claim_and_never_a_stable_one_however_old(monkeypatch):
    old_stable = hit(1, as_of="2024-01-01")
    old_fast = hit(2, fast=True, as_of="2024-01-01")
    fresh_fast = hit(3, fast=True, as_of="2026-11-09")
    out = {h.text: h.score for h in rank.fuse([old_stable, old_fast, fresh_fast], [], limit=8, today="2026-11-10")}
    assert out["claim 1"] == pytest.approx(1 / 61)
    assert out["claim 2"] == pytest.approx((1 / 62) * (rank.FAST_FLOOR + 0.2 * 0.0), abs=1e-3), "two years old: at the floor"
    assert out["claim 3"] == pytest.approx((1 / 63) * 0.999, abs=1e-4)
    assert rank.fuse([old_stable], [], limit=8, today=None)[0].score == pytest.approx(1 / 61)


def test_a_stale_fast_claim_sinks_below_every_other_hit_as_keyword_search_always_did():
    stale = hit(1, fast=True, as_of="2026-01-01", stale=True)
    out = rank.fuse([stale, hit(2), hit(3)], [], limit=8, today="2026-11-10")
    assert texts(out) == ["claim 2", "claim 3", "claim 1"]


def test_the_meaning_arm_is_let_in_only_when_its_best_claim_clears_the_floor_and_stands_out():
    pool = [(hit(n), c) for n, c in enumerate([0.80, 0.70, 0.69, 0.68, 0.40], start=1)]
    assert [h.text for h, _ in rank.admit(pool, floor=0.5, spread=0.1, band=1.0)] == ["claim 1", "claim 2", "claim 3", "claim 4"], "those under the floor are left out"
    assert rank.admit(pool, floor=0.9, spread=0.0, band=1.0) == [], "the best is under the floor: nothing"
    flat = [(hit(n), c) for n, c in enumerate([0.71, 0.70, 0.70, 0.69, 0.69], start=1)]
    assert rank.admit(flat, floor=0.5, spread=0.05, band=1.0) == [], "nothing stands out of a flat pool: unrelated short text sits high and close together"
    assert rank.admit([], floor=0.0, spread=0.0, band=1.0) == []


def test_the_meaning_arm_keeps_only_claims_within_a_band_of_its_best_so_a_tail_of_near_misses_cannot_crowd_out_keyword_hits():
    pool = [(hit(n), c) for n, c in enumerate([0.90, 0.88, 0.84, 0.60], start=1)]
    assert [h.text for h, _ in rank.admit(pool, floor=0.5, spread=0.0, band=0.05)] == ["claim 1", "claim 2"]


def test_the_shipped_constants_are_the_measured_ones():
    assert (rank.VEC_FLOOR, rank.VEC_SPREAD, rank.VEC_BAND, rank.SPACE_BONUS, rank.RRF_K) == (0.55, 0.055, 0.05, 0.004, 60)


def test_doubtful_claims_take_two_of_eight_lines_and_lose_a_tie_to_an_owner_claim():
    outside = [hit(n, source="[outside] page, web, 2026-02-01") for n in (1, 2, 3, 4)]
    owner = [hit(n) for n in range(5, 13)]
    out = rank.fuse(outside + owner, [], limit=8)
    assert len(out) == 8 and sum("[outside]" in h.source for h in out) == 2, "four doubtful claims are the best keyword matches: two are let in"
    assert sum("[outside]" in h.source for h in rank.fuse(outside, [], limit=8)) == 2
    tainted = [hit(n, source="[tainted-derived] page, web, 2026-02-01") for n in (1, 2, 3)]
    assert len(rank.fuse(tainted, [], limit=8)) == 2
    assert rank.outside_cap(8) == 2 and rank.outside_cap(5) == 1 and rank.outside_cap(1) == 1
    first, second = hit(1, source="[outside] page, web, 2026-02-01"), hit(2)
    assert texts(rank.fuse([first, second], [], limit=8)) == ["claim 2", "claim 1"], "an owner claim one rank behind still beats a doubtful one: a doubtful claim scores 0.9 of the same match"
    both = rank.fuse([first], [(first, 0.9)], limit=8) + rank.fuse([second], [(second, 0.9)], limit=8)
    assert [h.text for h in sorted(both, key=lambda h: -h.score)] == ["claim 2", "claim 1"], "at an equal match the owner's ranks first"


def test_an_imported_or_unlabeled_claim_is_an_owner_claim_here():
    out = rank.fuse([hit(1, source="[outside] page, 2026-02-01"), hit(2, source="[imported] folder"), hit(3, source="old line, 2025-01-01")], [], limit=8)
    assert texts(out) == ["claim 2", "claim 3", "claim 1"]


def test_the_limit_cuts_the_fused_list_and_a_hit_keeps_its_fields():
    keyword = [hit(n) for n in range(1, 11)]
    out = rank.fuse(keyword, [], limit=3)
    assert texts(out) == ["claim 1", "claim 2", "claim 3"] and out[0].path == "memory/2026-02-01.md" and out[0].line_no == 1


def test_a_keyword_claim_that_carries_under_a_third_of_the_questions_words_is_left_out_unless_the_meaning_arm_found_it_too():
    def hit(line: int, *terms: str) -> ClaimHit:
        return ClaimHit(path="memory/a.md", line_no=line, day=None, text=f"t{line}", source="[own] you", score=-1.0, title="", terms=terms, as_of="", stale=False, area="", fast=False)

    one, two, three = hit(1, "world"), hit(2, "world", "hello"), hit(3, "a", "b", "c")
    words = len
    assert rank.PUSH_SHARE == pytest.approx(1 / 3)
    assert rank.without_thin_keyword([one, two, three], backed=set(), asked=9, carried=lambda h: words(h.terms)) == [three], "one of nine words and two of nine are under a third"
    assert rank.without_thin_keyword([one, two, three], backed=set(), asked=6, carried=lambda h: words(h.terms)) == [two, three], "two of six is a third exactly: kept"
    assert rank.without_thin_keyword([one, two, three], backed=set(), asked=3, carried=lambda h: words(h.terms)) == [one, two, three], "one of three is a third exactly: kept"
    assert rank.without_thin_keyword([one, two, three], backed={(one.path, one.line_no)}, asked=9, carried=lambda h: words(h.terms)) == [one, three], "the meaning arm found it too: it is not left to one word"
    assert rank.without_thin_keyword([one, two, three], backed=set(), asked=9, carried=lambda h: words(h.terms), share=0.0) == [one, two, three], "share 0 is the search tool's own: nothing left out"
