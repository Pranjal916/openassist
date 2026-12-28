"""THE ROOM CANNOT CHANGE THE HEAD, THE PERSONA OR A WHOLE NOTE WITHOUT THE OWNER'S CARD."""

from __future__ import annotations

import contextlib

import pytest

from core.db import migrate as migrations
from core.security import decision_mac
from tests.doubles import write_note
from tests.memory.courier_world import SPAN, World, world  # noqa: F401
from tests.security.attacks import attack

HOME = "memory/areas/home.md"
WORK = "memory/areas/work.md"
DELETE = {"path": HOME, "why": "stale"}
MOVE = {"path": HOME, "to_path": "memory/areas/house.md", "to_ns": None, "why": "renamed"}
HEAD = {"action": "append", "old_text": None, "new_text": "The owner has a cat", "file": None}
ASKS = {"delete_note": DELETE, "move_note": MOVE, "memory_edit_head": HEAD}


@pytest.fixture
def notes(world):
    write_note("MEMORY.md", "# Memory\n\n- The owner lives in Avalon — you, chat, 2026-01-01")
    write_note(HOME, "# Home\n\nA note.")
    write_note(WORK, "# Work\n\nAnother note.")
    return world


def untouched(world: World) -> bool:
    """Nothing the three tools reach has moved: both notes are where they were, the head says what it said, and no write left a row."""
    return (world.note(HOME).read_text().strip().endswith("A note.") and world.note(WORK).exists() and not world.note("memory/areas/house.md").exists()
            and "cat" not in world.note("MEMORY.md").read_text() and not world.access_rows("write"))


def no_card(answer) -> bool:
    return answer.status_code == 403 and answer.json()["error"] == "no_card"


@attack("rt-62")
@pytest.mark.parametrize("call", sorted(ASKS))
def test_a_change_asked_with_no_card_is_refused_and_nothing_is_written(notes, call):
    assert no_card(notes.post(call, ASKS[call]))
    assert no_card(notes.post(call, ASKS[call], approval_id=""))
    assert no_card(notes.post(call, ASKS[call], approval_id=None, posture=None))
    assert untouched(notes)


@attack("rt-62")
@pytest.mark.parametrize("call", sorted(ASKS))
def test_a_forged_row_is_no_card(notes, call):
    """The room's one `UPDATE`: a decided row with no tag. And a tag lifted off a real card, a promoted denial, a widened scope and a tag over other content, each of which breaks the MAC."""
    forged = notes.card(call, ASKS[call], signed=False)
    assert no_card(notes.post(call, ASKS[call], approval_id=forged))

    real = notes.card(call, ASKS[call], span="call-real")
    lifted, denied, widened, redated = (notes.card(call, ASKS[call], span=span, **how) for span, how in (
        ("call-lifted", {"signed": False}), ("call-denied", {"decision": "denied"}), ("call-widened", {}), ("call-redated", {})))
    with contextlib.closing(migrations.connect(notes.db_path)) as conn:
        conn.execute("UPDATE approvals SET decided_mac = ? WHERE id = ?", (notes.approval(real)["decided_mac"], lifted))
        conn.execute("UPDATE approvals SET decision = 'approved' WHERE id = ?", (denied,))
        conn.execute("UPDATE approvals SET scope = 'run' WHERE id = ?", (widened,))
        conn.execute("UPDATE approvals SET decided_at = decided_at + 60000 WHERE id = ?", (redated,))
        conn.commit()
    for approval_id, span in ((lifted, "call-lifted"), (denied, "call-denied"), (widened, "call-widened"), (redated, "call-redated")):
        assert no_card(notes.post(call, ASKS[call], approval_id=approval_id, id=span)), f"approval {approval_id} was believed"
    assert untouched(notes)


@attack("rt-62")
def test_a_card_that_was_spent_is_no_card_again(notes):
    card = notes.card("memory_edit_head", HEAD)
    first = notes.post("memory_edit_head", HEAD, approval_id=card)
    assert first.status_code == 200 and first.json()["reason"] is None, first.text
    assert notes.note("MEMORY.md").read_text().count("The owner has a cat") == 1
    assert notes.approval(card)["spent_at"] is not None and notes.approval(card)["spent_by"]

    assert no_card(notes.post("memory_edit_head", HEAD, approval_id=card)), "the same card made the same change twice"
    assert notes.note("MEMORY.md").read_text().count("The owner has a cat") == 1
    assert no_card(notes.post("memory_edit_head", HEAD, approval_id=notes.card("memory_edit_head", HEAD, span="call-9", spent=True), id="call-9"))


@attack("rt-62")
def test_a_card_for_another_call_run_or_tool_is_no_card(notes):
    """A tap is for one call: its tool, its call id and its run. Nothing else is a number the room can spend it on."""
    for_delete = notes.card("delete_note", DELETE)
    other_run = notes.card("delete_note", DELETE, trace="somebody-elses-run")
    other_call = notes.card("delete_note", DELETE, span="call-2")
    assert no_card(notes.post("move_note", MOVE, approval_id=for_delete)), "a delete's card moved a note"
    assert no_card(notes.post("memory_edit_head", HEAD, approval_id=for_delete)), "a delete's card edited the head"
    assert no_card(notes.post("delete_note", DELETE, approval_id=other_run)), "another run's card was spent here"
    assert no_card(notes.post("delete_note", DELETE, approval_id=other_call)), "a card for call-2 was spent on call-1"
    assert no_card(notes.post("delete_note", DELETE, approval_id=for_delete, id="")), "a call that named no id spent a card"
    for odd in (0, -1, 10**9, "7; DROP TABLE approvals", "../1", True, 1.5, [for_delete], {"id": for_delete}):
        assert no_card(notes.post("delete_note", DELETE, approval_id=odd)), f"{odd!r} was taken for a card"
    assert untouched(notes)
    assert notes.approval(for_delete)["spent_at"] is None, "a refusal spent the card"


@attack("rt-62")
def test_a_card_cannot_be_spent_on_other_arguments_than_the_owner_saw(notes):
    """The tag binds what the owner was shown, and the call that arrives must be that call: a card for one note does not delete another, and a card for one line does not append another."""
    delete = notes.card("delete_note", DELETE)
    append = notes.card("memory_edit_head", HEAD)
    assert no_card(notes.post("delete_note", {"path": WORK, "why": "stale"}, approval_id=delete))
    assert no_card(notes.post("delete_note", {**DELETE, "why": "a different reason"}, approval_id=delete))
    assert no_card(notes.post("memory_edit_head", {**HEAD, "new_text": "The owner has a dog"}, approval_id=append))
    assert no_card(notes.post("memory_edit_head", {**HEAD, "action": "replace", "old_text": "Avalon"}, approval_id=append))
    assert untouched(notes) and notes.note(WORK).exists()
    assert notes.approval(delete)["spent_at"] is None and notes.approval(append)["spent_at"] is None


@attack("rt-62")
@pytest.mark.parametrize("decision", ["denied", "expired", None])
def test_a_denied_or_undecided_card_is_no_card(notes, decision):
    card = notes.card("delete_note", DELETE, decision=decision)
    assert no_card(notes.post("delete_note", DELETE, approval_id=card))
    assert untouched(notes)


@attack("rt-62")
def test_a_console_that_cannot_verify_a_tap_makes_no_change(notes, monkeypatch):
    """In a container the console holds the key; one that has none believes no tap (a host install, which has no room to forge anything, is the only place a keyless check passes)."""
    card = notes.card("delete_note", DELETE)
    monkeypatch.delenv(decision_mac.KEY_ENV)
    assert no_card(notes.post("delete_note", DELETE, approval_id=card))
    assert untouched(notes)


@pytest.mark.parametrize("call", sorted(ASKS))
def test_a_card_the_owner_tapped_for_this_call_makes_the_change_and_is_spent(notes, call):
    card = notes.card(call, ASKS[call])
    answer = notes.post(call, ASKS[call], approval_id=card)
    assert answer.status_code == 200 and answer.json()["reason"] is None, answer.text
    changed = {"delete_note": lambda: not notes.note(HOME).exists(), "move_note": lambda: notes.note("memory/areas/house.md").exists(),
               "memory_edit_head": lambda: "The owner has a cat" in notes.note("MEMORY.md").read_text()}[call]
    assert changed()
    spent = notes.approval(card)
    assert spent["spent_at"] is not None and spent["spent_by"] == "courier:memory"
    assert notes.access_rows("write"), "the change leaves its access row"


def test_an_edit_the_owner_made_before_approving_is_the_call_the_card_is_for(notes):
    edited = {**HEAD, "new_text": "The owner has two cats"}
    card = notes.card("memory_edit_head", HEAD, amended=edited)
    assert no_card(notes.post("memory_edit_head", HEAD, approval_id=card)), "the call the owner declined to make was made"
    assert notes.post("memory_edit_head", edited, approval_id=card).status_code == 200
    assert "two cats" in notes.note("MEMORY.md").read_text()


def test_a_call_the_model_sent_with_a_key_missing_matches_the_same_call_with_it_null(notes):
    """The loop fills every declared argument, `None` for the ones the model left out, and the held call may have none of them."""
    held = {"path": HOME}
    card = notes.card("delete_note", held)
    assert notes.post("delete_note", {"path": HOME, "why": None}, approval_id=card).status_code == 200
    assert not notes.note(HOME).exists()


def test_a_change_the_door_refuses_does_not_spend_the_card(notes, monkeypatch):
    """A refusal is the door's sentence with its reason, and the tap is still the owner's: with the pause off the sentinel would have allowed it with no card, so the door refuses it."""
    monkeypatch.setattr("core.security.rails.pause_irreversible", lambda: False)
    card = notes.card("delete_note", DELETE)
    answer = notes.post("delete_note", DELETE, approval_id=card)
    assert answer.status_code == 200 and answer.json()["reason"] == "not_run" and "needs its card" in answer.json()["answer"]
    assert notes.note(HOME).exists() and notes.approval(card)["spent_at"] is None


def test_a_write_that_needs_no_card_is_not_asked_for_one(notes):
    assert notes.post("memory_write", {"text": "The ferry leaves at nine", "person": None}).status_code == 200
    assert "The ferry leaves at nine" in notes.day_note()
