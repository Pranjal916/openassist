"""The plug-in face: OpenAssist speaks OpenAI. A translator, not a pipeline: it reshapes a request
and the answer around `core.chat.turn`, which the native face shares, and has no other way in (a
second way would undo the credential boundary). A paused run is reported, never auto-approved.
"""

from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from core.sessions import moderecord as moderecord_mod, store as sessions_mod
from core.api.v1 import _writable, model_catalog, model_why, require_token, resolve_model, supplied_token
from core import chat as chat_mod
from core.agent.loop import mode as mode_mod, runbus as runbus_mod
from core.clients import hostd as hostd_mod
from core.inference import embeddings as embeddings_mod
from core.security import approvals as approvals_mod, audit as audit_mod, client_tokens as client_tokens_mod
from core.util.fingerprint import sha256_hex

__all__ = ["guarded", "session_key"]

def require_owner_or_client(request: Request) -> None:
    """The owner's bearer or session, else a client token the owner made (`core.security.client_tokens`, wall W11).

    THIS IS THE ONLY DEPENDENCY THAT KNOWS CLIENT TOKENS EXIST, and it is on this router alone: `require_token` (every owner route) compares the bearer with the owner's and nothing
    else, so a client token on `/api/v1/*` is a 401 however it was made. A router added here with other routes would hand them to every client, so the three below are all there is
    (`tests/api/test_client_tokens.py` pins the set). A refusal is the owner path's own 401, so a probe learns nothing about which kind of credential it lacked."""
    try:
        require_token(request)
        return
    except HTTPException as refused:
        if refused.status_code != 401:
            raise
        presented = supplied_token(request)
        if presented and client_tokens_mod.check(presented) is not None:
            return
        raise


#: ONE ROUTER: `GET /v1/models` lists the models this install can spend on, so it wants a credential
#: like `POST /v1/chat/completions` (a client that can call one can call the other).
guarded = APIRouter(prefix="/v1", dependencies=[Depends(require_owner_or_client)])


@guarded.get("/models")
def models() -> dict:
    """Two rows are not models (`openassist-auto`, `openassist-raw`); the `description` says what
    each row is, because a picker that silently means something other than it says is a trap."""
    now = int(time.time())
    return {"object": "list", "data": [
        {"id": name, "object": "model", "created": now, "owned_by": "openassist",
         "description": model_why(spec)}
        for name, spec in model_catalog().items()]}


def session_key(messages: list[dict]) -> str:
    """A stable id for a stateless client's conversation: the hash of its FIRST user message, the
    same for every turn. Two chats opening with identical words collide."""
    first = next((m for m in messages if m.get("role") == "user"), None)
    seed = (first or {}).get("content") or "empty"
    if isinstance(seed, list):  # content parts, as newer clients send
        seed = " ".join(p.get("text", "") for p in seed if isinstance(p, dict))
    return "oai-" + sha256_hex(str(seed))[:24]


def _text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict)).strip()
    return str(content or "").strip()


def _chunk(completion_id: str, model: str, delta: dict, finish: str | None = None) -> bytes:
    payload = {
        "id": completion_id, "object": "chat.completion.chunk",
        "created": int(time.time()), "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    return f"data: {json.dumps(payload)}\n\n".encode()


def _named_by_caller(body: dict) -> str:
    """The label a machine caller gave its own work, under our `openassist` key (OpenAI's schema
    has no such field). Read defensively: `{"openassist": "yes"}` must not crash a chat."""
    extension = body.get("openassist")
    if not isinstance(extension, dict):
        return ""
    return " ".join(str(extension.get("label") or "").split())[:120]


def _is_our_own_work(body: dict) -> bool:
    """Is this the control plane asking itself something, rather than a person? The explicit
    `overhead` wins; absent it, a caller that NAMED ITS OWN WORK counts as a machine."""
    extension = body.get("openassist")
    if not isinstance(extension, dict):
        return False
    declared = extension.get("overhead")
    if isinstance(declared, bool):
        return declared
    return bool(_named_by_caller(body))


def _attribution_of(body: dict) -> str:
    """The bucket of "not the owner" a machine-shaped turn belongs to; `owner` is never a value
    here. 'smoke' IS DECLARED (`{"kind": "smoke"}`), never guessed; the rest is 'test_poke'."""
    extension = body.get("openassist")
    kind = extension.get("kind") if isinstance(extension, dict) else None
    if kind == "smoke":
        return "smoke"
    return "test_poke"


def _answer_text(conn, outcome) -> str:
    """What this protocol's transcript shows: an OpenAI client has one channel, text, so a pause
    and a refusal are said in words. The rest is shared: `core.chat.default_answer_text`."""

    text = outcome.output or ""
    if outcome.status == "needs_approval":
        # The pause does not weaken because the caller speaks another protocol.

        audit_mod.ingest(conn)
        waiting = [r for r in approvals_mod.pending_approvals(conn)
                   if r["trace_id"] == outcome.trace_id]
        names = ", ".join(f"#{r['id']} {r['tool']}" for r in waiting) or "an action"
        return (f"{text}\n\n⏸ **Paused for your approval** — {names}. Nothing was "
                f"done. Approve it in mission control, or run "
                f"`openassist approve` in a terminal.").strip()
    if outcome.status == "refused":
        return f"⛔ Refused by policy: {outcome.output}"
    if not text:
        return chat_mod.default_answer_text(conn, outcome)
    return text


@guarded.post("/chat/completions")
async def chat_completions(request: Request, body: dict = Body(...)):

    messages = body.get("messages") or []
    prompt = next((_text_of(m) for m in reversed(messages) if m.get("role") == "user"), "")
    if not prompt:
        raise HTTPException(400, "no user message")

    model_name = str(body.get("model") or "openassist-auto")
    picked = resolve_model(model_name)

    # The work is handed to `core.agent.loop.runbus`, which this face merely waits for: a caller that
    # hangs up loses the reply, never the run. The `finally` closes this connection just after the
    # launch, for the reason `core/api/v1/chat.py` states at the same place: `chat.turn` both
    # appends and launches. No write lock is held across the call and the database is WAL.
    conn = _writable(request)
    try:
        key = session_key(messages)
        label = _named_by_caller(body)
        overhead = _is_our_own_work(body)
        found = sessions_mod.get(conn, key)
        if found is None:
            # A NEW CHAT STARTS IN THE OWNER'S `chat.mode` and is recorded, as at every other door (`core.sessions.moderecord`).
            opened = mode_mod.default(conn)
            found = sessions_mod.create(
                conn, session_id=key, source="openai", title=label,
                overhead=overhead,
                # NOT `else "owner"`: that would make every undeclared turn through this door the
                # owner's, against the asymmetry rule `core.types` states. `None` hands the decision to
                # `sessions.create`'s default, `unverified`: the truth about a turn that sent no
                # extension.
                attribution=(_attribution_of(body) if overhead else None),
                ns=picked.get("ns"), tier=picked.get("tier"), mode=opened)
            moderecord_mod.record(found.id, opened)
        started = chat_mod.turn(
            conn, request.app.state.openassist_db, found, prompt,
            picked=picked,
            source="openai",
            # A CALLER MAY NAME ITS OWN WORK; the prompt's first line is only the fallback, because
            # a machine caller's first line is an instruction addressed to a model and would become
            # the headline of a failure card. An older instance ignores the extension, so the label
            # is safe across version skew.
            kind="openai",
            # THE NEWEST MESSAGE ARRIVES UNDER THE OWNER'S OWN BEARER, so it is vouched for (source `api`); what the client assembled before it is not a row at all.
            via_api=True,
            label=label or prompt.splitlines()[0][:120],
            answer_text=_answer_text,
            # The reply IS the row this face just wrote, never a second rendering of the outcome: a
            # client that disconnects mid-turn still leaves a complete transcript.
            extras=lambda _c, _o, written: {"reply": written.answered.content})
        trace_id = started.trace_id
        future = started.future
    finally:
        conn.close()

    completion_id = f"chatcmpl-{found.id[:24]}"

    async def settled() -> tuple[Any, dict]:
        outcome = await runbus_mod.wait(future)
        frame = runbus_mod.terminal_frame(trace_id)
        payload = frame[1] if frame and isinstance(frame[1], dict) else {}
        return outcome, payload

    if not body.get("stream"):
        outcome, payload = await settled()
        text = payload.get("reply") or outcome.output or f"({outcome.status})"
        cost = payload.get("cost") or {"tokens_in": 0, "tokens_out": 0, "cost": 0}
        return {
            "id": completion_id, "object": "chat.completion", "created": int(time.time()),
            "model": model_name,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": cost["tokens_in"], "completion_tokens": cost["tokens_out"],
                      "total_tokens": cost["tokens_in"] + cost["tokens_out"]},
            # Not part of the OpenAI schema: the run's trace id, status, cost and the session. A
            # client that ignores it loses nothing.
            "openassist": {"trace_id": outcome.trace_id, "status": outcome.status,
                       "cost": cost["cost"], "session": key},
        }

    async def stream():
        try:
            yield _chunk(completion_id, model_name, {"role": "assistant", "content": ""})
            outcome, payload = await settled()
            text = payload.get("reply") or outcome.output or f"({outcome.status})"
            yield _chunk(completion_id, model_name, {"content": text})
            yield _chunk(completion_id, model_name, {}, finish="stop")
            yield b"data: [DONE]\n\n"
        except Exception as exc:
            # The run is not this generator's to clean up — it has its own thread, its own
            # connection and its own row. All that is lost here is the reply.
            yield _chunk(completion_id, model_name,
                         {"content": f"\n\n[openassist error: {type(exc).__name__}: {exc} — "
                                     f"the run itself is at {trace_id}]"},
                         finish="stop")
            yield b"data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store"})


@guarded.post("/embeddings")
def embeddings(body: dict = Body(...)) -> dict:
    """A vector, made on this machine through hostd's route for `ollama-local` (`core.inference.embeddings`). NOT A
    TURN: no session or run to file it under."""

    # `HostdRefused` is a 400 naming the condition hostd's own gate refused, `HostdUnavailable` a
    # 503: "not answering" and "answered no" want different next steps.
    try:
        return embeddings_mod.embed(body)
    except hostd_mod.HostdRefused as exc:
        raise HTTPException(400, str(exc)) from None
    except hostd_mod.HostdUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
