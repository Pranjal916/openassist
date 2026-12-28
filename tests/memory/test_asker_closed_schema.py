"""`ClientAsker` refuses an answer that names a key the kind's schema does not."""

from __future__ import annotations


from core.memory.adapters import asker as asker_mod
from tests.memory.test_curate import Scripted

PLAN = {"claims": [{"claim": "The NAS is called wrenlow.", "quote": "wrenlow", "message": "M1"}]}


def _client(plan: dict) -> asker_mod.ClientAsker:
    return asker_mod.ClientAsker(Scripted(plan), "m", conn=None, trace_id="t")


def test_a_key_the_schema_does_not_name_refuses_the_whole_plan():
    plan, why = _client({**PLAN, "run": "rm -rf /"}).ask("extract", "S", "U")
    assert plan is None
    assert why.startswith("nothing extracted: the plan was refused"), why


def test_the_same_answer_without_it_is_accepted_and_normalised():
    plan, why = _client(PLAN).ask("extract", "S", "U")
    assert why == "" and plan == PLAN


def test_an_item_naming_a_key_the_schema_does_not_is_voided_not_the_day():
    odd = {"claim": "x", "quote": "x", "message": "M1", "evil": 1}
    plan, why = _client({"claims": [odd, PLAN["claims"][0]]}).ask("extract", "S", "U")
    assert why == "" and plan["claims"] == [{"claim": "", "quote": "", "message": ""}, PLAN["claims"][0]]


class _BadThenGood:
    """A small local model's first answer is broken JSON (a trailing comma); asked again with its answer and why, it answers clean."""

    provider = "ollama-local"

    def __init__(self):
        self.asked: list = []

    def chat(self, messages, **kwargs):
        import json

        from core.inference.model import ChatResult

        self.asked.append(messages)
        text = '{"claims": [{"claim": "x", "quote": "x", "message": "M1"},]}' if len(self.asked) == 1 else json.dumps(PLAN)
        return ChatResult(text=text, model="scripted", provider=self.provider, tokens_in=10, tokens_out=10)


def test_an_answer_that_is_not_json_is_asked_again_once_with_what_was_wrong():
    client = _BadThenGood()
    plan, why = asker_mod.ClientAsker(client, "m", conn=None, trace_id="t").ask("extract", "S", "U")
    assert why == "" and plan == PLAN
    again = client.asked[1]
    assert again[:2] == client.asked[0] and again[2]["role"] == "assistant" and "JSON" in again[3]["content"]


def test_a_cut_off_answer_is_asked_again_with_twice_the_tokens_not_shown_its_own_text():
    import json

    from tests.doubles import ReplayClient

    client = ReplayClient([{"text": json.dumps(PLAN)[:15], "status": "truncated"}, {"text": json.dumps(PLAN)}])
    plan, why = asker_mod.ClientAsker(client, "m", conn=None, trace_id="t").ask("extract", "S", "U")
    assert why == "" and plan == PLAN
    first, again = client.calls
    assert again["max_tokens"] == 2 * first["max_tokens"] and again["messages"] == first["messages"]
