"""A background task is handed no notes its brief's words found (`core.agent.context.context._digest_turn`)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from core.agent.context import context as context_mod
from core.agent.context import turnintent
from core.agent.subagents.spawn import BRIEF_FRAME
from core.agent.subagents.tasks import KIND
from tests.doubles import fresh_db

BRIEF = BRIEF_FRAME.format(title="Look up the latest Python release", task="Search the web for the latest stable Python release and its 3 headline features.")


def _turn(tmp_path, source: str):
    conn = fresh_db(tmp_path / "t.db")
    request = SimpleNamespace(memory=True, source=source, workdir_key=None)
    spec = SimpleNamespace(goal=BRIEF, raw=BRIEF)
    intent = turnintent.compile(BRIEF, date.today())
    return context_mod._digest_turn(conn, request, spec, intent, SimpleNamespace(trace_id="t-1"), None, None), intent


def test_a_tasks_brief_that_would_retrieve_searches_no_notes(tmp_path):
    turn, intent = _turn(tmp_path, KIND)
    assert intent.searches, "control: these words retrieve on an owner's turn"
    assert turn.words == "" and turn.memory, "the task keeps the head and its memory_search, and is handed no hits"


def test_the_owners_turn_with_the_same_words_still_retrieves(tmp_path):
    turn, _ = _turn(tmp_path, "chat")
    assert turn.words and turn.depth > 0
