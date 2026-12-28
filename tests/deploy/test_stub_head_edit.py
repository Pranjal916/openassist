"""The stub's `head-edit:` ask is one held `memory_edit_head` replace with a long old and new line."""
from __future__ import annotations

import json

from core.memory.adapters import looptools as memtools
from tests.deploy.test_stub_cite import _asking, _stub


def test_head_edit_asks_for_one_long_replace_of_memory_md():
    (call,) = _stub()._tool_call(_asking("head-edit: the boat"))
    args = json.loads(call["function"]["arguments"])
    assert call["function"]["name"] == "memory_edit_head" in memtools.NAMES
    assert args["action"] == "replace" and args["file"] == "MEMORY.md"
    assert len(args["old_text"]) > 400 and len(args["new_text"]) > 400 and args["old_text"] != args["new_text"]


def test_head_edit_is_asked_once_and_the_result_is_answered_in_words():
    done = _asking("head-edit: the boat", {"role": "tool", "content": "denied"})
    assert _stub()._tool_call(done) is None


def test_a_question_without_the_phrase_asks_for_nothing():
    assert _stub()._tool_call(_asking("what is on my head")) is None
