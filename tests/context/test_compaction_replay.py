"""`sessions.history_without` replaying a compaction."""

from __future__ import annotations

from core.sessions import blocks as blocks_mod
from core.sessions import store as sessions_mod


def _ask(db, session_id: str, i: int, trace: str):
    asked = sessions_mod.append(db, session_id, "user", f"question CODEWORD-{i}")
    keeper = blocks_mod.Keeper(db, session_id, trace, asked.id)
    keeper.add({"role": "user", "content": f"question CODEWORD-{i}"})
    keeper.add({"role": "assistant", "content": f"answer CODEWORD-{i}"})
    sessions_mod.append(db, session_id, "assistant", f"answer CODEWORD-{i}", trace_id=trace, status="ok")
    return asked, keeper


def test_a_compaction_row_is_a_divider_and_is_not_replayed_as_context(db):
    session = sessions_mod.create(db, title="t")
    written = [sessions_mod.append(db, session.id, role, f"{role} CODEWORD-{i}") for i in range(4) for role in ("user", "assistant")]
    sessions_mod.append(db, session.id, "assistant", "the checkpoint text", kind="compaction", compaction_boundary_id=written[3].id)

    contents = [m["content"] for m in sessions_mod.history(db, session.id)]
    assert "the checkpoint text" not in " ".join(contents) and len(contents) == 8, "every row replays as it was: the pass wrote its own snapshot"


def test_a_replay_starts_from_the_newest_snapshot_and_follows_it_with_what_came_after(db):
    session = sessions_mod.create(db, title="t")
    for i in range(3):
        _ask(db, session.id, i, f"t-{i}")
    asked, keeper = _ask(db, session.id, 3, "t-3")
    keeper.snapshot([{"role": "system", "content": "s"}, {"role": "user", "content": "Checkpoint of earlier conversation. the recap", "origin": {"kind": "", "source": "summary", "receipt": ""}},
                     {"role": "user", "content": "question CODEWORD-3"}, {"role": "assistant", "content": "answer CODEWORD-3"}])
    _ask(db, session.id, 4, "t-4")

    contents = [m["content"] for m in sessions_mod.history_without(db, session.id, None)]
    assert contents == ["Checkpoint of earlier conversation. the recap", "question CODEWORD-3", "answer CODEWORD-3", "question CODEWORD-4", "answer CODEWORD-4"]


def test_a_fork_from_a_question_before_the_snapshot_has_no_snapshot_on_its_path_and_replays_plainly(db):
    session = sessions_mod.create(db, title="t")
    first, _ = _ask(db, session.id, 0, "t-0")
    second, _ = _ask(db, session.id, 1, "t-1")
    asked, keeper = _ask(db, session.id, 2, "t-2")
    keeper.snapshot([{"role": "system", "content": "s"}, {"role": "user", "content": "the recap"}, {"role": "user", "content": "question CODEWORD-2"}])

    forked = sessions_mod.append(db, session.id, "user", "edited question", parent_id=second.parent_id, replaces_id=second.id)
    sessions_mod.append(db, session.id, "assistant", "edited answer", parent_id=forked.id)

    contents = [m["content"] for m in sessions_mod.history_without(db, session.id, None)]
    assert "the recap" not in contents and contents[-2:] == ["edited question", "edited answer"]
