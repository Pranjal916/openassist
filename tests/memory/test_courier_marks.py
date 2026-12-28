"""A change the console makes for the room asks for the private marks to be rebuilt."""

from __future__ import annotations

from tests.doubles import write_note
from tests.memory.courier_world import World, world  # noqa: F401

HOME = "memory/areas/home.md"
DELETE = {"path": HOME, "why": "stale"}


def test_a_claim_the_console_writes_asks_for_the_marks_to_be_rebuilt(world):
    assert world.post("memory_write", {"text": "The ferry leaves at nine", "person": None}).status_code == 200
    assert world.rebuilds == 1


def test_a_change_that_was_refused_asks_for_nothing(world):
    refused = world.post("memory_write", {"text": "my password is hunter2hunter2", "person": None})
    assert refused.status_code == 200 and refused.json()["reason"], refused.text
    assert world.post("delete_note", DELETE).status_code == 403            # no card
    assert world.rebuilds == 0


def test_a_note_the_owners_card_deleted_asks_for_the_marks_to_be_rebuilt(world):
    write_note(HOME, "# Home\n\n- The lease renews in March — you, chat, 2026-02-01")
    assert world.post("delete_note", DELETE, approval_id=world.card("delete_note", DELETE)).status_code == 200
    assert world.rebuilds == 1
