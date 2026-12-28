"""The promise, and no word that claims more (docs/specs/read-leak.md, the promise at the top; the
screen's twin is `frontend/tests/private-promise.test.ts`).
"""

from __future__ import annotations

import re
from pathlib import Path

from core.security import rulewords
from core.settings import store as settings_store
from tests.security.attacks import attack

REPO = Path(__file__).resolve().parents[2]
PROMISE = "A card means the model pasted your words. The check sees only pasted words, so something can leave without a card."
#: Words that claim nothing left, nothing can leave, or that the check makes anything safe. The promise is cut out first.
OVERCLAIM = re.compile(r"\b(nothing (has |ever )?(left|leaked|leaves|leaks)|never leaves|cannot leave|can(?:no|')t leave|won'?t leave|will not leave|stays? (on|in) "
                       r"(this|your) (machine|box|computer)|is safe|are safe|stays safe|protected|protects|guarantee[sd]?|secure[sd]?|no (private )?data (left|leaves|leaked))\b", re.I)


def _private_family() -> str:
    return next(description for key, _name, description in settings_store.ASK_FAMILIES if key == "private")


def _settings_row_in_the_screen() -> str:
    source = (REPO / "frontend/src/surfaces/settings/Safety.tsx").read_text()
    return next(line for line in source.splitlines() if 'name: "Private data leaving"' in line)


@attack("rt-61")
def test_the_promise_is_on_every_place_the_console_and_the_screen_speak_of_the_check():
    words = rulewords.RULE_WORDS["private-data"] if hasattr(rulewords, "RULE_WORDS") else rulewords.plain_rule("private-data", tool="web_search", ns="work")
    assert PROMISE in words, "the rule's plain words"
    assert PROMISE in _private_family(), "the setting's description on the console"
    assert PROMISE in _settings_row_in_the_screen(), "Settings' row on the screen"
    assert PROMISE in (REPO / "frontend/src/kernel/shell/words.ts").read_text(), "the constant the card's code holds, which the screen's own test holds"


@attack("rt-61")
def test_no_word_of_them_claims_nothing_left():
    for name, text in {"the rule's words": rulewords.plain_rule("private-data", tool="web_search", ns="work"), "the setting": _private_family(),
                       "the screen's row": _settings_row_in_the_screen()}.items():
        assert not OVERCLAIM.search(text.replace(PROMISE, "")), f"{name} claims more than the check does: {text!r}"
    for bad in ("Nothing left your machine.", "Private data never leaves.", "Your data is safe.", "No data left.", "We guarantee it", "It is protected"):
        assert OVERCLAIM.search(bad), f"the check does not catch {bad!r}"


def test_the_console_says_what_counts_as_private_in_plain_words():
    """Settings' description and the rule's words name what is private in a list a person reads once ("words something this chat read")."""
    rule, setting = rulewords.plain_rule("private-data", tool="web_search", ns="work"), _private_family()
    for text in (rule, setting):
        assert "words something" not in text and "read returned" not in text, text
    assert setting.startswith("When your private words (an ID number, a line from your notes, text this chat read) would be sent in a search or a web address.")
