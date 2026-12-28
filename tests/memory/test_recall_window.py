"""`memory_search` with a window: "what did I do last week" carries none of a day note's words."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from core.memory.adapters import clock, folder
from core.memory.adapters import index as index_mod
from core.memory.adapters import looptools
from tests.doubles import fresh_db, write_note

#: 06:30 UTC on the 17th is 22:30 on the 16th in Los Angeles: the owner's today is the 16th.
NOW = datetime(2026, 11, 17, 6, 30, tzinfo=timezone.utc)
TODAY = "2026-11-16"
DAYS = {
    "2026-11-10": "Repotted the fern on the balcony",
    "2026-11-11": "Drafted the quarterly budget for Halden Co",
    "2026-11-12": "Called the plumber about the kitchen sink",
    "2026-11-13": "Booked the dentist for Tuesday",
    "2026-11-14": "Walked the Larkspur trail with Ines",
    "2026-11-15": "Baked rye bread for the neighbours",
    "2026-11-16": "Sorted the winter coats into the hall closet",
}
QUESTION = "what did I do last week"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setattr(clock, "owner_tz", lambda: ZoneInfo("America/Los_Angeles"))
    monkeypatch.setattr(folder, "today", lambda now=None: clock.memory_day(NOW, days_ago=0))
    conn = fresh_db(tmp_path / "m.db")
    for day, fact in DAYS.items():
        write_note(f"memory/{day}.md", f"# {day}\n\n- {fact} — [own] you, chat, {day}\n")
    index_mod.reindex(conn)
    yield conn
    conn.close()


def _shown(answer: str) -> set[str]:
    return {day for day, fact in DAYS.items() if fact in answer}


def test_the_owners_today_is_his_zones_not_utcs(mem):
    assert folder.today() == TODAY


@pytest.mark.parametrize(("since", "until", "days"), [
    ("2026-11-09", "2026-11-15", {"2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13", "2026-11-14", "2026-11-15"}),
    ("2026-11-09", None, set(DAYS)),
    ("2026-11-10", TODAY, set(DAYS)),
    ("2026-11-09T00:00:00-08:00", "2026-11-15T23:59:59-08:00", {"2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13", "2026-11-14", "2026-11-15"}),
    ("2026-11-10T08:00:00Z", "2026-11-17T06:30:00Z", set(DAYS)),
], ids=["iso-days", "since-only", "until-today", "local-offsets", "utc-moments"])
def test_a_last_week_question_lists_the_windows_day_notes(mem, since, until, days):
    args = {"query": QUESTION, "since": since}
    if until:
        args["until"] = until
    answer = looptools.handle("memory_search", args, conn=mem)
    assert _shown(answer) == days, answer
    assert answer.startswith("No claim dated from 2026-11-") and f"matches {QUESTION!r}" in answer


def test_words_that_match_inside_the_window_are_still_a_search(mem):
    answer = looptools.handle("memory_search", {"query": "plumber kitchen sink", "since": "2026-11-09", "until": "2026-11-15"}, conn=mem)
    assert _shown(answer) == {"2026-11-12"} and not answer.startswith("No claim dated")


def test_an_empty_window_names_the_window_and_never_reads_as_no_notes(mem):
    answer = looptools.handle("memory_search", {"query": QUESTION, "since": "2026-10-01", "until": "2026-10-07"}, conn=mem)
    assert answer == f"Searched from 2026-10-01 to 2026-10-07: no claim in the memory folder is dated in that window, and none matches {QUESTION!r}."
    assert "conversations from 2026-10-01 to 2026-10-07 matches" in looptools.handle(
        "memory_search", {"query": QUESTION, "scope": "conversations", "since": "2026-10-01", "until": "2026-10-07"}, conn=mem)


def test_a_day_that_is_not_one_is_still_refused(mem):
    for bad in ("last week", "2026-13-40", "2026-11-10Tnoon"):
        refused = looptools.handle("memory_search", {"query": QUESTION, "since": bad}, conn=mem)
        assert refused.startswith("memory_search: since is a day") and refused.reason == "malformed_call"
