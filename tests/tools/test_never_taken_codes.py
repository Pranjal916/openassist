"""The codes `core.tools.mcp_session._NEVER_TAKEN` names are the broker's own."""

from __future__ import annotations

from pathlib import Path

from core.tools import mcp_session

ROOMS = Path(__file__).resolve().parents[2] / "core" / "rooms"
SOURCE = "\n".join(path.read_text(encoding="utf-8") for path in sorted(ROOMS.rglob("*.py")))


def test_every_code_that_proves_a_call_never_left_is_one_the_broker_still_raises():
    gone = sorted(code for code in mcp_session._NEVER_TAKEN if f'"{code}"' not in SOURCE)
    assert gone == []


def test_no_code_of_a_call_that_may_have_left_is_among_them():
    assert not {"deadline", "flood", "closed", "memory", "protocol", "server_error", "unavailable"} & mcp_session._NEVER_TAKEN
