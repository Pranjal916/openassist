"""`approval_card.visible_text`, the card's character rules for every untrusted text a person reads
(cards, the password sheet, a tool's Test), is linear in its input: the URL and address passes
(`_urls`, `_addresses`) find what the regular expressions they replace found, and a megabyte with
one non-ASCII character and no space, a run of combining marks, a run of one lookalike, or a host
label of many distinct characters is written out in seconds where the quadratic passes took
hours.
"""

from __future__ import annotations

import random
import re
import time

import pytest

from core.security import approvals  # noqa: F401  (approval_card is imported after it, as the package does)
from core.security import approval_card

OLD_URL = re.compile(r"([a-z][a-z0-9+.-]*://)([^ \t\n\f\r/?#]+)", re.IGNORECASE)
OLD_ADDRESS = re.compile(r"([^ \t\n\f\r@<>()\[\]\",;:]+)@([^ \t\n\f\r@<>()\[\]\",;:]+)")
ALPHABET = list("ab:/@.-+ 9Zé#?<>KKſа\n,")
MB = 1 << 20
BOUND_S = 60.0


def test_the_passes_find_what_the_regular_expressions_found():
    pick = random.Random(1)
    spell = lambda a, b: f"[{a}|{b}]"  # noqa: E731
    for _ in range(100_000):
        text = "".join(pick.choice(ALPHABET) for _ in range(pick.randint(0, 14)))
        assert approval_card._urls(text, spell) == OLD_URL.sub(lambda m: spell(m[1], m[2]), text), text
        assert approval_card._addresses(text, spell) == OLD_ADDRESS.sub(lambda m: spell(m[1], m[2]), text), text


@pytest.mark.parametrize("text", [
    pytest.param("é" + "a" * MB, id="one accented letter and a megabyte of letters"),
    pytest.param("a" * MB + "é://x", id="a run of letters before a scheme"),
    pytest.param("é" + "a" * MB + "@", id="a run of letters before an @"),
    pytest.param("a" + "́" * MB, id="many combining marks"),
    pytest.param("а" * MB, id="a run of one lookalike"),
    pytest.param("https://" + "".join(chr(0x4E00 + i % 20_000) for i in range(MB)), id="a host label of many distinct characters"),
])
def test_a_megabyte_is_written_out_in_bounded_time(text):
    began = time.thread_time()                                      # this thread's CPU time: a loaded machine slows the wall clock, not the work
    approval_card.visible_text(text)
    assert time.thread_time() - began < BOUND_S


def test_a_host_label_too_long_for_a_host_is_named_and_not_encoded():
    spelled, alike = approval_card.host_field("https://" + "é" * 64 + ".example")
    assert spelled.endswith(f"({approval_card.LABEL_TOO_LONG}.example)") and alike
    assert "xn--" in approval_card.host_field("https://" + "é" * 63 + ".example")[0]
