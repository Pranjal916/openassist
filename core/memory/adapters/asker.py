"""Who asks the model: the one seam between curation's loops and a model's answer.

`curate`, `extract` and the consolidation pass build a prompt and look every id in the answer up
in their own listing. What sits between the two is an `Asker` (`core.memory.ports`):
`ask(kind, system, user)` returns `(plan, "")` or `(None, why)`. A plan is a dict the loops read
with `.get`; a reason is a sentence that ends up as the run's `why` or `failed`.

`ClientAsker` is the asker: a `metered_chat` call on a client, the answer parsed by
`proposal.parse_json_object` (asked once more when it is not one, `jsonobject.ask_object`) and checked against the closed schema (`proposal.check`).
"""

from __future__ import annotations

import sqlite3

from core.memory.domain import caps as caps_mod
from core.memory.app import proposal
from core.security.metered import metered_chat
from core.util.jsonobject import ask_object

__all__ = ["ClientAsker", "bounds"]

#: Which meter row an ask books. Consolidation IS the curation job, so it books `curate`.
#: The preference pass reads the same transcript extraction does, so it books `extract`; the keys pass
#: rides the curation job, so it books `curate`.
_PURPOSE = {"extract": "extract", "curate": "curate", "consolidate": "curate", "analyst": "analyst",
            "prefs": "extract", "keys": "curate"}


def bounds() -> proposal.Bounds:
    """The decoder's text bounds, from the memory caps."""
    held = caps_mod.caps()
    return proposal.Bounds(claim_chars=held["claim_chars"], quote_chars=held["quote_chars"],
                           id_chars=held["id_chars"])


class ClientAsker:
    """The model asked in this process: a `ModelClient`, metered, its text read as one JSON object and
    checked against the closed schema: a key the schema does not name refuses the whole plan, one bad
    item is voided (`proposal.check`)."""

    def __init__(self, client, model: str | None, *, conn: sqlite3.Connection | None,
                 trace_id: str):
        self.client, self.model, self.conn, self.trace_id = client, model, conn, trace_id

    @property
    def provider(self) -> str | None:
        """The client's provider slug: `analyst_b` sizes its ask against that provider's window."""
        return getattr(self.client, "provider", None)

    def ask(self, kind: str, system: str, user: str) -> tuple[dict | None, str]:
        if kind not in proposal.KINDS:
            raise ValueError(f"unknown ask kind {kind!r}")
        held = caps_mod.caps()

        def chat(messages: list[dict], max_tokens: int):
            return metered_chat(self.client, messages, purpose=_PURPOSE[kind], conn=self.conn, trace_id=self.trace_id,
                                model=self.model, temperature=0.0, max_tokens=max_tokens, timeout_s=float(held["ask_secs"]))
        try:
            parsed = ask_object(chat, [{"role": "system", "content": system}, {"role": "user", "content": user}], held["ask_tokens"],
                                proposal.parse_json_object)
        except Exception as exc:                                          # noqa: BLE001
            return None, proposal.call_failed(proposal.LEAD[kind], exc)
        return proposal.check(kind, parsed, bounds()) if parsed is not None else (None, proposal.UNUSABLE[kind])
