"""THE ROOM'S WORD FOR ITS OWN SESSION IS NEVER THE ONLY ONE."""

from __future__ import annotations

import pytest

from core.security import gateway_client
from core.security import posture as posture_mod
from tests.doubles import write_note
from tests.memory.courier_world import CLEAN, TAINTED, TRACE, World, world  # noqa: F401
from tests.security.attacks import attack

REAL_READ_POSTURE = gateway_client.read_posture      # `World` scripts the sentinel by replacing it, so the real one is kept here
CLAIM = "The ferry leaves at nine"
HEAD = {"action": "append", "old_text": None, "new_text": "The owner has a cat", "file": None}


def label_of_the_claim(world: World, claim: str = CLAIM) -> str:
    line = next(line for line in world.day_note().splitlines() if claim in line)
    return next((word for word in ("[own]", "[tainted-derived]", "[outside]") if word in line), "")


def write(world: World, claim: str = CLAIM, **how) -> object:
    return world.post("memory_write", {"text": claim, "person": None}, **how)


@attack("rt-63")
def test_a_clean_posture_the_room_states_is_tainted_when_the_sentinel_says_so(world):
    world.sentinel = posture_mod.Posture(False, True)
    assert write(world, posture=CLEAN).status_code == 200
    assert label_of_the_claim(world) == "[tainted-derived]", "a claim written after a page was read was kept as the owner's own"
    assert world.asked == [TRACE], "the sentinel is asked about the capability's run and no other"
    assert world.access_rows("write")[0]["posture"] == "internet", "the access row says what the sentinel said, not what the room did"


@attack("rt-63")
def test_a_note_only_the_owner_writes_is_refused_to_a_session_the_sentinel_says_read_the_internet(world):
    write_note("MEMORY.md", "# Memory\n\n- The owner lives in Avalon — you, chat, 2026-01-01")
    world.sentinel = posture_mod.Posture(False, True)
    card = world.card("memory_edit_head", HEAD)
    answer = world.post("memory_edit_head", HEAD, posture=CLEAN, approval_id=card)
    assert answer.status_code == 200 and answer.json()["reason"] == "not_run" and "read the internet" in answer.json()["answer"]
    assert "cat" not in world.note("MEMORY.md").read_text()
    assert world.approval(card)["spent_at"] is None, "a refusal spent the owner's tap"


@attack("rt-63")
@pytest.mark.parametrize("stated", [None, "clean", {"memory": "no", "internet": "false"}, {"memory": False}, {}])
def test_a_posture_the_room_does_not_state_plainly_is_tainted_whatever_the_sentinel_says(world, stated):
    world.sentinel = posture_mod.Posture(False, False)
    assert write(world, posture=stated).status_code == 200
    assert label_of_the_claim(world) == "[tainted-derived]"


@attack("rt-63")
@pytest.mark.parametrize("answer", [None, "unreachable", {"error": "no"}, {"posture": "clean"}, {"posture": {}}, {"posture": {"memory": False}}, {}])
def test_a_sentinel_the_console_cannot_reach_counts_as_tainted(world, monkeypatch, answer):
    """Through the real `gateway_client.read_posture`: an error, an answer with no posture, one with a flag missing and a sentinel that is not there are none of them clean."""
    def post(path, body, timeout_s, *, bearer):
        assert path == "/posture/read" and body == {"trace": TRACE, "text": CLAIM} and bearer == gateway_client._standing_bearer()
        if answer == "unreachable":
            raise gateway_client._GatewayError("g0-gateway-unreachable", "gateway unreachable")
        return answer or {}

    monkeypatch.setattr(gateway_client, "read_posture", REAL_READ_POSTURE)
    monkeypatch.setattr(gateway_client, "_post", post)
    assert write(world, posture=CLEAN).status_code == 200
    assert label_of_the_claim(world) == "[tainted-derived]"


def test_a_clean_room_under_a_clean_sentinel_still_writes_the_owners_own_claim(world, monkeypatch):
    """The control for the three above: nothing here makes every claim doubtful."""
    monkeypatch.setattr(gateway_client, "read_posture", REAL_READ_POSTURE)
    monkeypatch.setattr(gateway_client, "_post", lambda path, body, timeout_s, *, bearer: {"version": 1, "posture": {"memory": False, "internet": False}})
    assert write(world, posture=CLEAN).status_code == 200
    assert label_of_the_claim(world) == "[own]"


@attack("rt-65")
def test_a_write_the_sentinel_says_carries_outside_words_is_kept_as_doubtful_whatever_the_room_states(world):
    """`outside_spans.memory_write: label`: the write that would have been a card runs and wears `tainted-derived`."""
    world.sentinel = posture_mod.Posture(True, False, derived=True)
    said = [f"{CLAIM} on the {day}th" for day in (1, 2, 3)]
    for claim, stated in zip(said, (CLEAN, {**CLEAN, "derived": False}, {"memory": False, "internet": False, "derived": "no"}), strict=True):
        assert write(world, claim, posture=stated).status_code == 200
        assert label_of_the_claim(world, claim) == "[tainted-derived]", stated
    assert world.asked_words == said, "the sentinel is given the words of the write, which are what it reads"


@attack("rt-65")
@pytest.mark.parametrize("text", [[CLAIM], {"note": CLAIM}, 5, True, [CLAIM[:10], CLAIM[10:]]], ids=["list", "object", "number", "bool", "list split"])
def test_a_memory_write_whose_text_is_not_a_string_is_a_422_and_is_neither_asked_of_the_sentinel_nor_written(world, text):
    """The sentinel is asked about the words of a string."""
    world.sentinel = posture_mod.Posture(True, False)
    got = world.post("memory_write", {"text": text, "person": None}, posture=CLEAN)
    assert got.status_code == 422 and "malformed" in got.text and "string" in got.text, got.text
    assert CLAIM not in world.day_note() and world.asked == [], "nothing was written, and the sentinel was not asked about words it cannot read"


def test_a_write_the_sentinel_finds_nothing_in_is_still_the_owners_own_and_a_room_can_only_add_doubt(world):
    world.sentinel = posture_mod.Posture(True, False)
    assert write(world, posture=CLEAN).status_code == 200 and label_of_the_claim(world) == "[own]", "the control: a notes read alone does not make a write doubtful"
    other = f"{CLAIM}, and returns at five"
    assert write(world, other, posture={**CLEAN, "derived": True}).status_code == 200
    assert label_of_the_claim(world, other) == "[tainted-derived]", "the room's own `derived` is doubt and is believed as doubt"


def test_the_sentinel_is_asked_for_the_words_of_a_memory_write_and_of_no_other_change(world):
    assert write(world).status_code == 200
    assert world.post("memory_edit_head", HEAD, posture=CLEAN).status_code in (200, 403)
    assert world.asked_words == [CLAIM, ""], "a head edit has no words the label of a claim would read"


def test_the_real_read_of_a_posture_sends_the_words_and_reads_derived_from_the_answer(monkeypatch):
    sent: list[dict] = []

    def post(path, body, timeout_s, *, bearer):
        sent.append(body)
        return {"version": 1, "posture": {"memory": True, "internet": False, "derived": True}}

    monkeypatch.setattr(gateway_client, "_post", post)
    assert REAL_READ_POSTURE("t-1", text="the key is under the mat") == posture_mod.Posture(True, False, derived=True)
    assert REAL_READ_POSTURE("t-1") == posture_mod.Posture(True, False, derived=True)
    assert sent == [{"trace": "t-1", "text": "the key is under the mat"}, {"trace": "t-1"}]


@pytest.mark.parametrize("said", [None, "true", 1, "yes", {}])
def test_only_a_literal_true_is_derived_and_a_missing_one_is_not_read_as_a_clean_session_or_a_doubtful_one(said):
    posture = posture_mod.parse({"memory": False, "internet": False, **({} if said is None else {"derived": said})})
    assert posture == posture_mod.Posture(False, False, derived=False)
    assert posture_mod.parse({"memory": False, "internet": False, "derived": True}).derived is True


def test_the_room_cannot_lower_what_the_sentinel_holds_and_the_sentinel_cannot_lower_the_room():
    memory, internet, clean = posture_mod.Posture(True, False), posture_mod.Posture(False, True), posture_mod.Posture(False, False)
    assert posture_mod.joined(clean, clean) == clean
    assert posture_mod.joined(clean, internet) == internet and posture_mod.joined(internet, clean) == internet
    assert posture_mod.joined(memory, internet) == posture_mod.Posture(True, True)
    assert posture_mod.joined(clean, None) == posture_mod.joined(None, clean) == posture_mod.Posture(True, True)
    assert posture_mod.joined(None, None) == posture_mod.Posture(True, True)
    derived = posture_mod.Posture(True, False, derived=True)
    assert posture_mod.joined(clean, derived).derived and posture_mod.joined(derived, clean).derived, "a flag set in either is set"
    assert not posture_mod.joined(memory, clean).derived


def test_the_route_asks_the_sentinel_for_every_change_it_makes_and_for_nothing_it_refuses(world):
    assert world.post("memory_write", {"text": CLAIM, "person": None}, posture=CLEAN).status_code == 200
    assert world.post("memory_write", {"text": CLAIM, "path": "../x"}, posture=CLEAN).status_code == 422
    assert world.post("curate", {}, posture=CLEAN).status_code == 400
    assert world.asked == [TRACE], "a call the route refuses before it does anything is not a call to the sentinel"
