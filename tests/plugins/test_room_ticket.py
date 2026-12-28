"""The agent's side of a room start: the sentinel is asked, with the turn's own capability."""

from __future__ import annotations

import pytest

from core.security import capability as capability_mod
from core.security import gateway_client, roomticket
from tests.plugins.store_room import world  # noqa: F401  (the fixture)


class Sentinel:
    """A stand-in for the one HTTP call: remembers what was posted and answers what it is told to."""

    def __init__(self, monkeypatch, answer):
        self.posts, self.answer = [], answer
        monkeypatch.setattr(gateway_client, "_post", self)

    def __call__(self, path, body, timeout_s, *, bearer):
        self.posts.append((path, body, bearer))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


ALLOWED = {"version": 7, "decision": "allow", "rule": "allowed", "reason": "may start", "ticket": "tk-1"}


def ask_for_a_room(room):
    with capability_mod.use("the-turns-capability"):
        return roomticket.room_ticket(room, trace_id="turn-1", span_id="rs-1")


def test_the_sentinel_is_asked_about_the_derived_room_with_the_turns_capability(world, monkeypatch):  # noqa: F811
    sentinel = Sentinel(monkeypatch, ALLOWED)
    room = world.install()
    ticket, why = ask_for_a_room(room)
    assert why == "" and ticket == roomticket.RoomTicket("tk-1", room.spec, ("get_me", "create_issue"))
    ((path, body, bearer),) = sentinel.posts
    assert (path, bearer) == ("/authorize", "the-turns-capability")
    assert body["trace_id"] == "turn-1" and body["span_id"] == "rs-1" and body["tool"] == "room_start"
    # The same four facts, in the same words, as gateway/internal/server/roomstart_test.go's startCall.
    assert body["tool_input"] == {"plugin": "widgets", "spec_digest": room.spec.digest(), "secret_names": ["widgets-token"],
                                  "tools": ["create_issue", "get_me"]}


def test_the_ticket_is_on_the_rooms_digest_and_not_the_accepted_specs(world, monkeypatch):  # noqa: F811
    """The digest the broker recomputes for the start is the RoomSpec's."""
    sentinel = Sentinel(monkeypatch, ALLOWED)
    room = world.install()
    ticket, _ = ask_for_a_room(room)
    assert ticket.digest == ticket.spec.digest() == ticket.spec.spec_digest != ticket.spec.workload
    assert sentinel.posts[0][1]["tool_input"]["spec_digest"] == ticket.digest


@pytest.mark.parametrize("answer", [
    {"version": 7, "decision": "deny", "rule": "trace-needs-capability", "reason": "no capability"},
    {"version": 7, "decision": "allow", "rule": "allowed", "reason": "may start"},
    gateway_client._GatewayError(gateway_client.G0_GATEWAY_UNREACHABLE, "the sentinel is down"),
], ids=["a refusal", "an allow with no ticket", "an unreachable sentinel"])
def test_anything_but_a_ticket_starts_nothing(world, monkeypatch, answer):  # noqa: F811
    Sentinel(monkeypatch, answer)
    ticket, why = ask_for_a_room(world.install())
    assert ticket is None and why


def test_no_capability_and_no_standing_token_is_a_refusal_without_a_call(world, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "")
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN_FILE", str(tmp_path / "no-token"))
    sentinel = Sentinel(monkeypatch, ALLOWED)
    ticket, why = roomticket.room_ticket(world.install(), trace_id="turn-1", span_id="rs-1")
    assert ticket is None and why and sentinel.posts == []
