"""Who asks the model for a job: the background role's models (`resolve("background")`), in this process.

The head of the role's chain is asked first, then its members in order, as the chat chain does
(`core.inference.chain`); never wider than the role's own members, so a job kept on this machine stays.

A job's ask is not streamed, so the chain's first-token deadline for the head (`attempt.deadline`, capped by
`chain_first_s`; `ask_secs` caps any one read) is the wait for the whole answer; a cold local head gets the
load deadline (`cold.first_token`). `tests/inference/test_background_role.py` pins both.

`model_health` is shared with the chat: a provider's 429, 5xx or unreachable cools the model there too. This
chain's own `slow` and `timed out` are not written (`marks_budget_failures=False`).
"""

from __future__ import annotations

import sqlite3
from typing import Any

from core.config.roles import LOCAL_PROVIDER_SLUG
from core.inference import chain as chain_mod
from core.inference import model as model_mod
from core.inference import resolve as resolve_mod
from core.inference import unanswered
from core.memory.ports import Asker
from core.memory.factory import service as memory_service
from core.security.metered import metered_chat
from core.settings.budget import budget_remaining
from core.util.jsonobject import ask_object

__all__ = ["client_for_run", "for_run"]


def _client_and_model(conn: sqlite3.Connection) -> tuple[Any, str]:
    """`(client, model)` for the background role: the head's own client when nothing is behind it, else a chain over every member of the role (`fallback`), named by the
    head's model. Raises what `client_for_role` raises: no model to ask, or the gate's refusal of the head."""
    budget = budget_remaining(conn)
    got = resolve_mod.resolve("background")
    client, model = model_mod.client_for_role("background", budget_remaining_usd=budget, resolved=got)
    behind = got.members[1:]
    if not behind:
        return client, model
    members = [(chain_mod.Member(*got.members[0]), client, None)]
    for slug, name in behind:
        member = chain_mod.Member(slug, name)
        try:
            # Built as `client_for_role` builds the head: a member on this machine is contained, because the text a job reads is text an attacker can influence.
            built = model_mod.client_for("background", provider=slug, model=name, contained=got.pinned_here or slug == LOCAL_PROVIDER_SLUG,
                                         budget_remaining_usd=budget)
        except Exception as exc:                                          # noqa: BLE001
            members.append((member, None, str(exc)))
        else:
            members.append((member, built, None))
    return chain_mod.ChainClient(members, conn=conn, fallback=True, marks_budget_failures=False), model


def client_for_run(conn: sqlite3.Connection) -> tuple[tuple[Any, str] | None, str]:
    """`((client, model), "")` for the background role, or `(None, why)` when it has no model to ask. For a job whose ask is
    not one of memory's closed plans (`for_run` is that), and which meters its call under a purpose of its own."""
    try:
        return _client_and_model(conn), ""
    except Exception as exc:                                              # noqa: BLE001
        return None, str(exc)


def for_run(conn: sqlite3.Connection, trace_id: str) -> tuple[Asker | None, str]:
    """`(asker, "")` for the run `trace_id`, or `(None, why)` when the background role has no model to ask: the run
    is blocked with `why`, which names the missing model or the refusal, never a silent `ok`."""
    try:
        client, model = _client_and_model(conn)
    except Exception as exc:                                              # noqa: BLE001
        return None, str(exc)
    return memory_service(conn).client_asker(client, model, trace_id=trace_id), ""


class JsonAsk:
    """One metered call whose answer is one JSON object, booked under `purpose`: the asker behind
    `core.jobs.goals.nightly.Asker` and `core.topics.ports.Grouper`.

    SECURITY: a failure is a sentence opening with `nothing` built from the exception's type, never its
    text, which can echo the owner's conversation titles. A model that did not answer is named by
    `inference.unanswered`, leaving its `model_skip` row. A non-object answer is asked once more
    (`jsonobject.ask_object`); `answered` says whether the last call reached the model."""

    def __init__(self, client: Any, model: str | None, *, conn: sqlite3.Connection, trace_id: str, purpose: str, nothing: str,
                 temperature: float, max_tokens: int, timeout_s: float) -> None:
        self.client, self.model, self.conn, self.trace_id = client, model, conn, trace_id
        self.purpose, self.nothing = purpose, nothing
        self.temperature, self.max_tokens, self.timeout_s = temperature, max_tokens, timeout_s
        self.answered = False

    def __call__(self, system: str, user: str) -> tuple[dict[str, Any] | None, str]:
        """`(the answer's object, "")`, or `(None, the sentence for why not)`."""
        self.answered = False

        def chat(messages: list[dict], max_tokens: int) -> Any:
            result = metered_chat(self.client, messages, purpose=self.purpose, conn=self.conn, trace_id=self.trace_id, model=self.model,
                                  temperature=self.temperature, max_tokens=max_tokens, timeout_s=self.timeout_s)
            self.answered = True
            return result
        try:
            parsed = ask_object(chat, [{"role": "system", "content": system}, {"role": "user", "content": user}], self.max_tokens)
        except model_mod.ModelUnavailable as exc:
            return None, f"{self.nothing}: " + unanswered.record(
                exc, client=self.client, model=self.model, purpose=self.purpose, conn=self.conn, trace_id=self.trace_id)
        except Exception as exc:                                            # noqa: BLE001
            return None, f"{self.nothing}: the model call did not complete ({type(exc).__name__})"
        if parsed is None:
            return None, f"{self.nothing}: the model's answer was not usable JSON"
        return parsed, ""
