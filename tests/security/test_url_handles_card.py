"""The card for a fetch of an address nobody issued (rule `fetch-url-not-issued`, rt-06) reads as
what it is: the model chose the address, so it can carry something out in its path. Its chip says
it leaves the box, never `contained`, and the sentence under it is the rule's own.
"""

from __future__ import annotations

from core.security.approvals import _risk_for
from core.security.rulewords import plain_rule


def test_a_fetch_of_an_address_nobody_issued_is_a_card_that_leaves_the_box():
    assert _risk_for("fetch-url-not-issued") == "leaves-box"


def test_the_card_says_why_it_asks():
    said = plain_rule("fetch-url-not-issued", tool="web_fetch", ns="work")
    assert "address" in said and "waits for you" in said
