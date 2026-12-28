"""Builders for the compaction tests: a conversation of known size, a summariser that records what it was asked, and the request the loop would make."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from core.compaction.app import engine
from core.compaction.domain import units
from core.compaction.ports import Reply

SYSTEM = {"role": "system", "content": "You are the assistant."}
OWNER = {"kind": "owner", "source": "chat", "receipt": "ab" * 32, "trace": "t-1"}


def owner(text: str, seq: int = 1, *, receipt: bool = True) -> dict[str, Any]:
    """A user row of the owner's, with the origin the console stored for it (or none: a row nothing vouches for)."""
    origin = {**OWNER, "seq": seq, "role": "user"} if receipt else {"kind": "", "source": "", "receipt": "", "role": "user"}
    return {"role": "user", "content": text, "origin": origin}


def call(call_id: str, name: str = "bash", **arguments: Any) -> dict[str, Any]:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def round_(n: int, chars: int = 4_000, *, tool: str = "bash", parallel: int = 1) -> list[dict[str, Any]]:
    """One assistant message asking for `parallel` calls and their results, each result `chars` long."""
    ids = [f"call_{n}_{k}" for k in range(parallel)]
    out: list[dict[str, Any]] = [{"role": "assistant", "content": "", "tool_calls": [call(i, tool, command=f"step {n} {i}") for i in ids]}]
    out += [{"role": "tool", "tool_call_id": i, "name": tool, "content": f"result {n} {i} " + "x" * chars} for i in ids]
    return out


def conversation(rounds: int, chars: int = 4_000, *, plain: bool = False, parallel: int = 1) -> list[dict[str, Any]]:
    """A system message, the owner's question, then `rounds` tool rounds, each result `chars` long. `plain` leaves off the origins (no sentinel)."""
    first = {"role": "user", "content": "please look into the invoices"} if plain else owner("please look into the invoices")
    out = [dict(SYSTEM), first]
    for n in range(rounds):
        out += round_(n, chars, parallel=parallel)
    return out


def talk(turns: int, chars: int = 3_000, *, plain: bool = False) -> list[dict[str, Any]]:
    """`turns` question and answer pairs of the owner's and the assistant's, `chars` long each, numbered, after the system message: a conversation rung 1 cannot shrink."""
    out = [dict(SYSTEM)]
    for n in range(turns):
        question = f"question {n} " + "q" * chars
        out += [{"role": "user", "content": question} if plain else owner(question, n + 1), {"role": "assistant", "content": f"answer {n} " + "a" * chars}]
    return out


def with_tools(before: int = 10, rounds: int = 8, after: int = 14, chars: int = 3_000) -> list[dict[str, Any]]:
    """Talk, then tool rounds with small results (so rung 1 cannot pay), then more talk: rung 2 folds the rounds and the checkpoint request has tool calls in it."""
    out = talk(before, chars)
    for n in range(rounds):
        out += round_(n, 300)
    return [*out, *talk(after, chars)[1:]]


def tokens(messages: Sequence[dict[str, Any]]) -> int:
    return units.estimate_tokens(messages)


class Stub:
    """A `Summariser` that records the requests it was sent and answers `text` (or whatever `replies` holds, oldest first)."""

    def __init__(self, text: str = "## Objective\nthe invoices\n## Done\n1. read the invoices [tool: bash]", *replies: Reply | Exception, window: int | None = None,
                 thinking: int = 0) -> None:
        self.text, self.replies, self.requests, self._window, self._thinking = text, list(replies), [], window, thinking
        self.targets: list[int] = []
        self.caps: list[int] = []

    @property
    def window(self) -> int | None:
        return self._window

    @property
    def thinking(self) -> int:
        return self._thinking

    def summarise(self, messages: Sequence[dict[str, Any]], *, target: int, cap: int) -> Reply:
        self.requests.append(list(messages))
        self.targets.append(target)
        self.caps.append(cap)
        if self.replies:
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        return Reply(text=self.text, model="m", tokens_in=1_000, tokens_out=200, cached_in=900, units=300)


def ask(messages: Sequence[dict[str, Any]], *, window: int | None = 32_768, summariser: Stub | None = None, prefix: Any = None, **kwargs: Any) -> tuple[engine.Result, Stub]:
    """Run the engine the way the loop does, with a stub summariser; `reserve` is the shipped 2,048."""
    stub = summariser or Stub()
    request = engine.Request(messages=messages, window=window, reserve=kwargs.pop("reserve", 2_048), **kwargs)
    return engine.run(request, stub, prefix), stub
