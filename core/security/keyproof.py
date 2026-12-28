"""When a model call counts as "hostd put the key on exactly this call".

The rows are hostd's forward record (`hostd/forwards.py`, read through `core.clients.hostd.forwards`). A call is proven by one row that
names its `(trace, span)`, came from the provider the call's event names, is a generation route, and holds a 2xx status, and by nothing
else that could be a second answer to the same label:

* a row of another trace, span or provider proves nothing, and neither does one of a route that is not a generation (`GET v1/models`,
  `count_tokens`, an embedding, Ollama's `api/ps`): a 2xx there must not stand for a chat call that failed;
* two rows with a 2xx status under one span are "not proven": the label was reused, or the chain asked twice (a member that answered a head
  and then said nothing is passed over for the next, under the same span). Two members of one provider cannot be told apart, so neither
  is claimed; a fallback to another provider is told apart by its slug;
* a sibling row still `pending` is an outcome hostd did not record, which could be a second success, so the call is not claimed;
* a call sent with no span (`''`) is never proven, however many rows hostd holds;
* an answer cut at hostd's row ceiling (`truncated`) is never claimed from: a later row may be missing.

A failed sibling (a 429 the SDK waited out, then the 200) does not stop the claim: the span's one success is the call that answered.
The agent chooses the span label, so this is the whole defence against a label that names more than one call.
"""

from __future__ import annotations

__all__ = ["proof", "is_success", "GENERATION"]

#: `hostd.forwards.PENDING`, spelled here because core does not import hostd.
_PENDING = "pending"

#: The routes a model's answer comes from, as hostd records the path: the Messages and the chat-completions calls. Every other route
#: hostd forwards (`models`, `count_tokens`, `embeddings`, `api/ps`) is a read, never the call a span names.
GENERATION = frozenset({"v1/messages", "chat/completions"})


def is_success(row: dict) -> bool:
    status = str(row.get("status") or "")
    return len(status) == 3 and status.isdigit() and status[0] == "2"


def proof(answer: dict, *, trace: str, span: str, slug: str) -> dict | None:
    """The one row that proves the call named by `(trace, span)` and answered by provider `slug`, or None when it is not proven. `answer` is
    `core.clients.hostd.forwards`' whole answer; one that does not say it is complete is read as cut. The row's `gate` is smokescreen's
    answer to its CONNECT: 200 is a recorded crossing of hostd's own proxy."""
    if not span or not slug or answer.get("truncated", True):
        return None
    named = [row for row in answer.get("forwards") or [] if row.get("trace") == trace and row.get("span") == span
             and row.get("slug") == slug and row.get("path") in GENERATION]
    wins = [row for row in named if is_success(row)]
    if len(wins) != 1 or any(row.get("status") == _PENDING for row in named):
        return None
    return wins[0]
