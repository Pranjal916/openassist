"""The Messages dialect: the loop's OpenAI-shaped conversation in, `anthropic`'s Message out, normalised."""

from __future__ import annotations

import json
import re

import anthropic
import httpx2

from core.clients import hostd as hostd_client
from core.inference import sdk
from core.types import CONTEXT_CALL
from core.util.stopped import OwnerStopped

#: Models whose API removed `temperature` (a 400 there). `sdk.unless_refused` covers newer models; this saves
#: a request.
_REJECTS_SAMPLING = re.compile(r"claude-(?:opus-(?:5|4-[78])|sonnet-5|fable-5|mythos-5)", re.I)
#: The parameters `messages.stream` types; anything else (a thinking control, `temperature`) goes in
#: `extra_body`.
_TYPED = ("model", "messages", "max_tokens", "system", "tools")


def _same_model(stamp, model: str | None) -> bool:
    """Was this assistant message produced by `model`, exactly? A signed thought is good only to the model that signed it. The provider answers with the name it
    knows the model by, which the request did not always use (`claude-x` asked, `claude-x-20261001` answered), so the stamp is compared with a dated suffix taken off both."""
    made = str((stamp or {}).get("model") or "") if isinstance(stamp, dict) else ""
    return bool(made and model and _undated(made) == _undated(model))


_DATED = re.compile(r"-\d{8}$")


def _undated(name: str) -> str:
    return _DATED.sub("", name)


def _thought(part: dict) -> dict | None:
    """A stored reasoning part as the API's own thinking block, or None for one that is not Anthropic's to take."""
    if part.get("type") == "thinking" and part.get("signature"):
        return {"type": "thinking", "thinking": part.get("text", ""), "signature": part["signature"]}
    if part.get("type") == "redacted_thinking" and part.get("data"):
        return {"type": "redacted_thinking", "data": part["data"]}
    return None


def _text_part(out: list[dict], text: str) -> None:
    """`text` as one more text part of the user turn that ends `out`, or a user turn of its own when none does."""
    if out and out[-1]["role"] == "user":
        content = out[-1]["content"]
        parts = [{"type": "text", "text": content}] if isinstance(content, str) else list(content)
        out[-1] = {"role": "user", "content": [*parts, {"type": "text", "text": text}]}
    else:
        out.append({"role": "user", "content": [{"type": "text", "text": text}]})


def turns(messages: list[dict], model: str | None = None) -> list[dict]:
    """The conversation as Messages turns: `tool_calls` become `tool_use` blocks, the answering `tool`
    messages one user turn of `tool_result` blocks. A signed thought goes back first, to its signer only."""
    out: list[dict] = []
    context_calls: set[str] = set()
    for m in messages:
        if m.get("role") == "system":
            continue
        calls = m.get("tool_calls") or []
        if len(calls) == 1 and calls[0]["function"]["name"] == CONTEXT_CALL:
            # The system's own call, written as text: a seeded `tool_use` is refused on a thinking model, so
            # what the system looked up is a fenced text part after the question.
            context_calls.add(calls[0]["id"])
            continue
        if m.get("role") == "tool" and m.get("tool_call_id") in context_calls:
            _text_part(out, str(m.get("content") or ""))
            continue
        if m.get("role") == "tool":
            block = {"type": "tool_result", "tool_use_id": m.get("tool_call_id"), "content": str(m.get("content") or "")}
            last = out[-1]["content"] if out and out[-1]["role"] == "user" else None
            if isinstance(last, list) and last[-1].get("type") == "tool_result":
                last.append(block)
            else:
                out.append({"role": "user", "content": [block]})
        elif m.get("tool_calls"):
            held = [t for p in m.get("reasoning") or [] if _same_model(m.get("produced_by"), model) and (t := _thought(p))]
            text = [{"type": "text", "text": m["content"]}] if m.get("content") else []
            out.append({"role": "assistant", "content": held + text + [
                {"type": "tool_use", "id": c["id"], "name": c["function"]["name"],
                 "input": json.loads(a) if isinstance(a := c["function"]["arguments"], str) else a}
                for c in m["tool_calls"]]})
        elif m.get("reasoning") and m["role"] == "assistant" and _same_model(m.get("produced_by"), model) \
                and (held := [t for p in m["reasoning"] if (t := _thought(p))]):
            out.append({"role": "assistant", "content": held + ([{"type": "text", "text": m["content"]}] if m.get("content") else [])})
        elif m.get("images"):
            # The images first, then the words about them, as the Messages API advises; base64 only, which is all hostd relays.
            held, content = sdk.images_sent(m)
            out.append({"role": m["role"], "content": [
                *({"type": "image", "source": {"type": "base64", "media_type": i["media_type"], "data": i["data"]}} for i in held),
                *([{"type": "text", "text": content}] if content else [])]} if held else {"role": m["role"], "content": content})
        else:
            out.append({"role": m["role"], "content": m.get("content")})
    return out


#: The most cache breakpoints one request may carry (the API's limit). Placed by `_breakpoints`: the system block, the last tool, then the newest messages.
BREAKPOINTS = 4
_EPHEMERAL = {"type": "ephemeral"}


def _breakpoints(payload: dict) -> None:
    """Mark `payload`'s cache breakpoints in place: the system block (tools cached with it), the last tool,
    and the newest messages up to the limit. Only a call that offers tools (the loop's own) marks messages; a
    one-shot call marks its system block alone. A message with no text is left alone."""
    room = BREAKPOINTS
    if payload.get("system"):
        payload["system"] = [{"type": "text", "text": payload["system"], "cache_control": _EPHEMERAL}]
        room -= 1
    if not payload.get("tools"):
        return
    payload["tools"][-1]["cache_control"] = _EPHEMERAL
    room -= 1
    for message in reversed(payload["messages"]):
        if room < 1:
            return
        content = message["content"]
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) and content else [dict(b) for b in content or [] if isinstance(b, dict)]
        # NEVER ON A THOUGHT: the API refuses `cache_control` on a thinking block (it is cached with the turn around it), and hostd's shape check does too.
        if blocks and blocks[-1].get("type") not in ("thinking", "redacted_thinking") and (blocks[-1].get("type") != "text" or blocks[-1].get("text")):
            blocks[-1]["cache_control"] = _EPHEMERAL
            message["content"], room = blocks, room - 1


def request(slug: str, model: str, messages: list[dict], *, temperature: float, max_tokens: int,
            tools: list[dict] | None, off: dict | None, cache_key: str | None = None) -> dict:
    """`max_tokens` is required, and hostd reserves the call at it. `system` is a top-level field and `off` is the
    catalog row's "do not think" fields. The prompt's cache breakpoints are marked (`_breakpoints`); `cache_key` is the other wire's."""
    payload: dict = {"model": model, "messages": turns(messages, model), "max_tokens": max_tokens}
    if not _REJECTS_SAMPLING.search(model):
        payload["temperature"] = temperature
    system = " ".join(str(m.get("content") or "") for m in messages if m.get("role") == "system").strip()
    if system:
        payload["system"] = system
    if tools:
        payload["tools"] = [{"name": f["name"], "description": f.get("description") or "",
                             "input_schema": f.get("parameters") or {"type": "object", "properties": {}}}
                            for f in ((t.get("function") or t) for t in tools)]
    for name, value in (off or {}).items():
        payload.setdefault(name, value)
    _breakpoints(payload)
    return payload


def _client(http, bearer: str) -> anthropic.Anthropic:
    # The endpoint is the one hostd admits for the slug (a `custom` row's enrolled base_url included): a caller-supplied base_url has no path to a request.
    return anthropic.Anthropic(base_url=f"{hostd_client.base_url()}/v1/anthropic", auth_token=bearer,
                               http_client=http, max_retries=0)


def listing(http, bearer: str, deadline: sdk.Deadline, emit, *, slug: str) -> dict:
    """What the API serves, as `{id, created, owned_by}` rows. One page of a hundred, more than it serves today."""
    rows = _client(http, bearer).models.list(limit=100, timeout=deadline.timeout()).data
    return {"models": [{"id": row["id"], "created": row.get("created_at"), "owned_by": row.get("display_name")}
                       for row in (m.model_dump(mode="json") for m in rows) if row.get("id")]}


def run(http, bearer: str, deadline: sdk.Deadline, emit, *, slug: str, payload: dict) -> dict:
    client = _client(http, bearer)

    def send(sent: dict) -> dict:
        typed = {k: v for k, v in sent.items() if k in _TYPED}
        extra = {k: v for k, v in sent.items() if k not in _TYPED}
        with client.messages.stream(**typed, extra_body=extra, timeout=deadline.timeout()) as stream:
            reservation = sdk.reservation_of(stream.response)
            deadline.watch(stream.response)
            said = {"text": "", "thinking": ""}
            try:
                for event in stream:
                    deadline.watch(stream.response, word=event.type in ("text", "thinking", "input_json"))
                    if emit is not None and event.type in ("text", "thinking"):
                        piece = getattr(event, event.type)
                        said["text" if event.type == "text" else "thinking"] += piece
                        emit("answer" if event.type == "text" else "thinking", piece)
            except OwnerStopped:
                # THE OWNER STOPPED THE RUN WHILE IT SPOKE: the stream closes with what was said and no tool call (see `sdk_openai`).
                return {"text": said["text"], "thinking": said["thinking"], "model": payload.get("model", ""), "tokens_in": 0, "tokens_out": 0,
                        "cached_in": 0, "tool_calls": [], "finish_reason": "stopped", "reservation": reservation, "usage": None}
            message = stream.get_final_message()
            if message.stop_reason is None:     # closed cleanly before `message_delta`: cut, so not a finished answer
                raise httpx2.RemoteProtocolError("the stream ended before the model finished")
            return _answer(message, reservation)

    return sdk.unless_refused(send, payload, [k for k in payload if k not in _TYPED], thinking=("thinking", "output_config"))


def _answer(message, reservation: int | None) -> dict:
    """`tokens_in` is everything the model read: `input_tokens` excludes both cache figures here. `thought_tokens` is the thinking
    inside `output_tokens` (`output_tokens_details.thinking_tokens`), None when the API gave no count."""
    usage, blocks = message.usage, message.content
    read, wrote = usage.cache_read_input_tokens or 0, usage.cache_creation_input_tokens or 0
    thought = getattr(getattr(usage, "output_tokens_details", None), "thinking_tokens", None)
    return {
        "text": "".join(b.text for b in blocks if b.type == "text"),
        "thinking": "".join(b.thinking for b in blocks if b.type == "thinking"),
        "reasoning": [{"type": "thinking", "text": b.thinking, "signature": b.signature} if b.type == "thinking"
                      else {"type": "redacted_thinking", "data": b.data} for b in blocks if b.type in ("thinking", "redacted_thinking")],
        "model": message.model,
        "tokens_in": usage.input_tokens + read + wrote,
        "tokens_out": usage.output_tokens,
        "cached_in": read,
        "thought_tokens": thought if isinstance(thought, int) else None,
        "tool_calls": [{"id": b.id, "type": "function", "function": {"name": b.name, "arguments": b.input}}
                       for b in blocks if b.type == "tool_use"],
        "finish_reason": "length" if message.stop_reason == "max_tokens" else message.stop_reason or "",
        "reservation": reservation,
        "usage": {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                  "cache_read_tokens": read, "cache_write_tokens": wrote},
    }
