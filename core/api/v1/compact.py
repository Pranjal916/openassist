"""Manual session compaction, `POST /api/v1/sessions/{id}/compact`: the same engine the loop calls (`core.compaction`), forced to rung 2 and anchored on the newest question.
The route is thin: `core.compaction.adapters.route` does the work."""

from __future__ import annotations

from contextlib import closing

from fastapi import Body, HTTPException, Request

from core.agent import prompt as loopprompt
from core.agent import specs as toolspecs
from core.agent import toolbox as tools_mod
from core.agent.turn import answer_tokens
from core.api.v1._base import _writable, guarded
from core.views import reads
from core.compaction.adapters import route as route_mod
from core.agent.context import persona as persona_mod
from core.agent.loop import threadorigin
from core.runs.replay_rows import last_checkpoint
from core.sessions import store as sessions_mod
from core.settings import store as settings_mod
from core.types import MEMORY_NS

__all__ = ["compact_session"]

#: The most of the owner's words a `/compact` carries: a note to the summariser, not a message.
MAX_FOCUS_CHARS = 1_000


def _system_message(conn) -> dict:
    """The cheap half of a real turn's system prompt, without retrieval or billing: the loop's own pieces, read here because `core.compaction` imports neither the loop nor the context."""
    try:
        persona_text = persona_mod.system_prompt(conn, name=settings_mod.get(conn, "assistant.name"))
    except Exception:                                                       # noqa: BLE001 -- a persona that cannot be read must not be why a conversation cannot be compacted
        persona_text = ""
    return {"role": "system", "content": "\n\n".join(p for p in (persona_text, loopprompt.SYSTEM_PROMPT, loopprompt.skills_block(conn, MEMORY_NS)) if p)}


def _last_request(conn, session_id: str) -> dict | None:
    """The system message, tool list and `think` of the conversation's last normal call, as its run filed them (`ContextOpsMixin._note_request`, plugin tools included), or None for a
    conversation with no such record (one older than the checkpoint). A reader fork or a task is another run's, never the chat's."""
    for trace_id in reads.chat_traces(conn, session_id, 5):
        held = last_checkpoint(conn, trace_id, "request")
        if isinstance(held, dict) and isinstance(held.get("tools"), list):
            return held
    return None


def _request_of(conn, session_id: str) -> tuple[dict, list[dict], bool | None]:
    """`(system message, tools, think)` for the summary request: the last call's, so a cloud call reads its cache; failing that the registry's tools with `recall_output`, the cheap system
    message and no `think`, which shares the tool block of the cache and not the messages."""
    held = _last_request(conn, session_id)
    if held is None:
        return _system_message(conn), [*tools_mod.offered_specs(None), toolspecs.RECALL_SPEC], None
    system = {"role": "system", "content": held["system"]} if isinstance(held.get("system"), str) else _system_message(conn)
    think = held.get("think")
    return system, held["tools"], think if isinstance(think, bool) else None


@guarded.post("/sessions/{session_id}/compact")
def compact_session(request: Request, session_id: str, body: dict = Body(default={})) -> dict:
    """`{compacted, before, after, trigger: "manual", trace_id?, message_id?, reason?, folded?}`; `trace_id` is absent only when no run started, `reason` rides only on
    `compacted: false` (`nothing to compact`, `too short` with the `folded` tokens a summary would replace, `no summariser` or `not-smaller`). The body may carry `instructions`, the words after `/compact`: what to keep, for the one request."""
    instructions = body.get("instructions", "")
    if not isinstance(instructions, str) or len(instructions.strip()) > MAX_FOCUS_CHARS:
        raise HTTPException(422, f"instructions are text of at most {MAX_FOCUS_CHARS:,} characters")
    with closing(_writable(request)) as conn:
        if sessions_mod.get(conn, session_id) is None:
            raise HTTPException(404, "no such session")
        # A resume later rewrites the pause bubble it answers IN PLACE (`sessions.answer_in_place`): a boundary drawn now could put that bubble inside the folded span, and the
        # answer a resume writes into it would never be replayed.
        if sessions_mod.is_busy(conn, session_id):
            raise HTTPException(409, {"error": "busy", "detail": "Finish or stop the current turn before compacting this conversation."})
        system, tools, think = _request_of(conn, session_id)
        return route_mod.compact(conn, session_id, system=system, reserve=answer_tokens(), instructions=instructions.strip(), tools=tools, think=think,
                                 vouch=threadorigin.vouch_folded_summary)
