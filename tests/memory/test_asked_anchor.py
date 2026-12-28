"""The imperatives anchor at the start of the MESSAGE, not of any line in it."""

from __future__ import annotations

from core.memory.app.asked import fact_in, forget_in


def test_asked_anchor_is_message_start():
    assert fact_in("some other text\nremember to buy milk") is None
    assert fact_in("remember to buy milk today") == "To buy milk today."
    assert forget_in("some other text\nforget the milk order") is None
    assert forget_in("forget the milk order") == "the milk order"
