"""Where each tool is written when the owner chose positions on the install card (`effects.chosen`)."""

from __future__ import annotations

import pytest

from core.plugins.domain.effects import Effect, chosen
from core.plugins.domain.settings import Posture
from core.plugins.domain.workload_spec import Direction

FOUND = (
    Effect("look", Direction.READ, Posture.ALLOW, "server: read-only"),
    Effect("listed_read", Direction.READ, Posture.ASK, "checked list: read"),
    Effect("change", Direction.WRITE, Posture.ASK, "server: unlabelled"),
    Effect("post", Direction.SEND, Posture.ASK, "checked list: send"),
)
PLAIN = [{"name": e.name} for e in FOUND]
#: The checked list calls `listed_read` a read; the server calls it destructive, and the stricter word of the two is the warning's.
LABELLED = [{"name": "listed_read", "annotations": {"destructiveHint": True}}] + [t for t in PLAIN if t["name"] != "listed_read"]


def at(asked, tools=PLAIN):
    written, held = chosen(FOUND, tools, asked)
    return dict(written), held


def test_nothing_chosen_is_each_tool_at_the_position_the_card_showed_in_tool_order():
    written, held = chosen(FOUND, PLAIN, {})
    assert [name for name, _ in written] == ["change", "listed_read", "look", "post"]
    assert dict(written) == {"look": Posture.ALLOW, "listed_read": Posture.ASK, "change": Posture.ASK, "post": Posture.ASK} and held == ()


def test_off_and_ask_are_taken_as_chosen_and_need_no_confirmation():
    written, held = at({"look": (Posture.OFF, False), "change": (Posture.OFF, False), "post": (Posture.ASK, False)})
    assert written["look"] is Posture.OFF and written["change"] is Posture.OFF and written["post"] is Posture.ASK and held == ()


def test_an_allow_on_a_plain_read_is_taken_even_where_the_card_started_it_at_ask():
    assert at({"listed_read": (Posture.ALLOW, False)}) == ({**at({})[0], "listed_read": Posture.ALLOW}, ())


@pytest.mark.parametrize("tool", ["change", "post"])
def test_an_allow_on_a_write_or_a_send_is_held_at_the_cards_position_until_its_warning_is_confirmed(tool):
    written, held = at({tool: (Posture.ALLOW, False)})
    assert written[tool] is Posture.ASK and held == (tool,)
    written, held = at({tool: (Posture.ALLOW, True)})
    assert written[tool] is Posture.ALLOW and held == ()


def test_a_read_the_server_labels_destructive_needs_its_confirmation_though_the_list_calls_it_a_read():
    written, held = at({"listed_read": (Posture.ALLOW, False)}, LABELLED)
    assert written["listed_read"] is Posture.ASK and held == ("listed_read",)
    assert at({"listed_read": (Posture.ALLOW, True)}, LABELLED)[0]["listed_read"] is Posture.ALLOW


def test_an_allow_where_the_card_already_started_it_at_allow_is_not_a_change_and_needs_nothing():
    assert at({"look": (Posture.ALLOW, False)}) == at({})


def test_a_tool_the_server_never_listed_is_refused_by_name():
    with pytest.raises(ValueError, match="no_such_tool"):
        chosen(FOUND, PLAIN, {"no_such_tool": (Posture.OFF, False)})


def test_a_tool_the_list_holds_at_ask_for_good_is_never_written_at_allow_confirmed_or_not():
    found = (*FOUND, Effect("run", Direction.WRITE, Posture.ASK, "checked list: write", ask_only=True))
    tools = [*PLAIN, {"name": "run"}]
    written, held = chosen(found, tools, {"run": (Posture.ALLOW, True), "change": (Posture.ALLOW, True)})
    assert dict(written)["run"] is Posture.ASK and held == ("run",) and dict(written)["change"] is Posture.ALLOW
