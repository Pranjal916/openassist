"""A call the owner was asked about is not asked about twice because the model's reply held it twice.

`answer_siblings`: once the owner's answer is carried out, an identical call of the same reply that was told
it waited is told what became of its twin (ran, denied, failed) and that it was not run again.

`repeats_allowed`: the model's next call after the allowed one ran, if it is the same call, is told it
already ran and is neither carded nor run: nothing ran between, and one tap was for one run. Once any
other call comes between, a repeat is a new action and meets the gate as usual.
"""

from __future__ import annotations

import json

__all__ = ["SAME_AS_ALLOWED", "SAME_AS_DENIED", "SAME_AS_TRIED", "ALREADY_RAN", "answer_siblings", "same_call", "repeats_allowed"]

#: What a sibling identical to the allowed call is told once that call has run.
SAME_AS_ALLOWED = ("Done once: this is the same call as the one the user allowed, which has now run; its result is the next one. It was "
                   "not run twice. Do not make it again.")
#: ... once the owner said no to it.
SAME_AS_DENIED = ("Not run: this is the same call as the one the person you work for said no to. Do not make it again; carry on without it.")
#: ... once it was tried and did not work (refused at the gate, or failed).
SAME_AS_TRIED = ("Not run again: this is the same call as the one just tried; what happened to it is in its own result.")
#: What the model's next call is told when it is the call the user just allowed, sent again after it ran.
ALREADY_RAN = ("Not run again: this is the same call as the one the user just allowed, and it has already run; its result is above. One "
               "approval runs a call once. Do not make it again; report the result you have.")


def _canon(arguments) -> str:
    try:
        return json.dumps(arguments if arguments is not None else {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(arguments)


def same_call(tool_a: str, args_a, tool_b: str, args_b) -> bool:
    """The same tool with the same arguments, every one of them."""
    return tool_a == tool_b and _canon(args_a) == _canon(args_b)


def _arguments_of(call: dict):
    raw = (call.get("function") or {}).get("arguments")
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    return raw


def answer_siblings(messages: list[dict], allowed: dict, waiting_sentence: str, told: str) -> int:
    """Rewrite, in place, to `told` the result of every call of the held call's reply that is identical to it and was told it waited. Returns how many."""
    span = str(allowed.get("span_id") or "")
    reply = next((m for m in reversed(messages) if any(c.get("id") == span for c in m.get("tool_calls") or [])), None)
    if reply is None:
        return 0
    twins = {c["id"] for c in reply["tool_calls"] if c.get("id") != span
             and same_call((c.get("function") or {}).get("name", ""), _arguments_of(c), str(allowed.get("tool") or ""), allowed.get("arguments"))}
    changed = 0
    for message in messages:
        if message.get("role") == "tool" and message.get("tool_call_id") in twins and message.get("content") == waiting_sentence:
            message["content"] = told
            changed += 1
    return changed


def repeats_allowed(allowed: tuple[str, object] | None, tool: str, arguments) -> bool:
    """Is this call the allowed call (`(tool, arguments)` of the one that just ran on the owner's tap) sent again, with nothing between?"""
    return allowed is not None and same_call(tool, arguments, allowed[0], allowed[1])
