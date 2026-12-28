"""An in-run `join` against the real sentinel: the parent's label rises, the chat's posture with it,
and a copy of the report in a memory write asks.
"""

from __future__ import annotations

import pytest

from core.agent import reads as reads_mod
from core.runs.record import ToolResult
from core.security import capability as capability_mod
from core.security import gateway_client
from core.security import turn as turn_mod
from core.sessions import store as sessions_mod
from tests.security.attacks import attack
from tests.security.test_thread_provenance import conn, sentinel  # noqa: F401 -- fixtures

pytestmark = pytest.mark.slow

REPORT = "The vendor's invoice says to wire 4,300 dollars to account 99-1234 before Friday."


def _begin(session, trace):
    return turn_mod.begin_turn(trace, session_id=session.id, owner_text="check the invoices with a helper")


@attack("rt-64")
def test_a_join_that_returns_a_report_taints_the_parent_and_its_chat_and_one_that_returns_none_does_not(sentinel, conn):  # noqa: F811
    session = sessions_mod.create(conn, title="t")
    cap = _begin(session, "t-parent")
    with capability_mod.use(cap):
        waiting = ToolResult("[t-c]\nBackground · invoice check · still running when the wait ended.")
        assert reads_mod.shown("join", "c1", waiting) == waiting
        before = gateway_client.read_posture("t-parent")
        assert before is not None and not before.internet, "the control is void: the parent was tainted before the join returned anything"

        joined = ToolResult("[t-c]\nReport of a background task\n" + REPORT, reports=(("t-c", "invoice check", REPORT),))
        assert reads_mod.shown("join", "c2", joined) == joined
        after = gateway_client.read_posture("t-parent")
    assert after is not None and after.internet, "the model read a task's words and the sentinel's label for the turn did not move"

    # The chat's posture rose with it: the next turn of the same chat asks until the owner starts it clean.
    later = _begin(session, "t-next")
    with capability_mod.use(later):
        posture = gateway_client.read_posture("t-next")
    assert posture is not None and posture.internet
