"""The chat-completions dialect, for every `openai-compat` row (OpenAI, Ollama, a `custom` endpoint): the loop's
conversation goes as it is, and `openai`'s completion, or its stream, comes back normalised."""

from __future__ import annotations

import httpx2
import openai

from core.clients import hostd as hostd_client
from core.inference import sdk
from core.util.stopped import OwnerStopped

#: The parameters `chat.completions.create` types; anything else a request carries (`reasoning_effort`) goes in `extra_body`.
_TYPED = ("model", "messages", "temperature", "max_tokens", "max_completion_tokens", "tools")


#: What a message of this dialect may carry; a reasoning part is stored and not sent, so a strict endpoint
#: never sees a key it refuses.
_MESSAGE_KEYS = ("role", "content", "tool_calls", "tool_call_id", "name")


def _wire(messages: list[dict]) -> list[dict]:
    return [m if all(k in _MESSAGE_KEYS for k in m) else {**{k: v for k, v in m.items() if k in _MESSAGE_KEYS}, **_with_images(m)} for m in messages]


def _with_images(message: dict) -> dict:
    """A message's inlined images (`core.sessions.images.inlined`) as `image_url` parts after its text, each a `data:` URL: hostd relays no other."""
    if not message.get("images"):
        return {}
    held, content = sdk.images_sent(message)
    if not held:
        return {"content": content}
    text = [{"type": "text", "text": content}] if content else []
    return {"content": [*text, *({"type": "image_url", "image_url": {"url": f"data:{i['media_type']};base64,{i['data']}"}}
                                 for i in held)]}


def request(slug: str, model: str, messages: list[dict], *, temperature: float, max_tokens: int,
            tools: list[dict] | None, off: dict | None, cache_key: str | None = None) -> dict:
    """The cap is always sent, because hostd reserves the call at it. OpenAI's own models take
    `max_completion_tokens`; the rest take `max_tokens`. `cache_key` only for a row with `prompt_cache_key`
    (`config/providers.json`); a 400 naming it is retried without."""
    payload: dict = {"model": model, "messages": _wire(messages), "temperature": temperature,
                     "max_completion_tokens" if slug == "openai" else "max_tokens": max_tokens}
    if tools:
        payload["tools"] = tools
    if cache_key:
        payload["prompt_cache_key"] = cache_key
    for name, value in (off or {}).items():
        payload.setdefault(name, value)
    return payload


def _client(http, bearer: str, slug: str) -> openai.OpenAI:
    # The endpoint is the one hostd admits for the slug (a `custom` row's enrolled base_url included): a caller-supplied base_url has no path to a request.
    return openai.OpenAI(base_url=f"{hostd_client.base_url()}/v1/openai/{slug}", api_key=bearer, http_client=http,
                         max_retries=0)


def listing(http, bearer: str, deadline: sdk.Deadline, emit, *, slug: str) -> dict:
    """What the endpoint serves, as `{id, created, owned_by, context_length}` rows. Absent `context_length`
    stays None (a default would be an invented window). A router's `available`/`unavailable_reason` ride the
    row."""
    rows = _client(http, bearer, slug).models.list(timeout=deadline.timeout()).data
    return {"models": [{"id": row["id"], "created": row.get("created"), "owned_by": row.get("owned_by"),
                        "context_length": _window(row), **_availability(row)}
                       for row in (m.model_dump(mode="json") for m in rows) if row.get("id")]}


def _availability(row: dict) -> dict:
    """`available` (and its reason) when the endpoint stated a boolean; nothing otherwise, so a missing field is never read as no."""
    flag = row.get("available")
    if not isinstance(flag, bool):
        return {}
    reason = row.get("unavailable_reason")
    return {"available": flag, **({"unavailable_reason": reason[:80]} if not flag and isinstance(reason, str) and reason else {})}


def _window(row: dict) -> int | None:
    """The window the server published: `context_length` (Ollama, routers), else `max_model_len` (vLLM)."""
    for key in ("context_length", "max_model_len"):
        value = row.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:   # `True` is an int
            return value
    return None


def loaded(http, bearer: str, deadline: sdk.Deadline, emit, *, slug: str) -> dict:
    """Ollama's `GET api/ps`: `{"models": {name: context_length}}` for the loaded models. A row with no
    `context_length` is left out, since a default would be an invented window."""
    body = _client(http, bearer, slug).get("/api/ps", cast_to=object, options={"timeout": deadline.timeout()})
    rows = body.get("models") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise httpx2.RemoteProtocolError("Ollama's /api/ps answered with no list of models")
    return {"models": {str(row.get("name") or row.get("model")): _window(row) for row in rows
                       if isinstance(row, dict) and (row.get("name") or row.get("model")) and _window(row)},
            "listed": len(rows)}


def embed(http, bearer: str, deadline: sdk.Deadline, emit, *, slug: str, payload: dict) -> dict:
    """The vectors in input order. `float` is named because the SDK asks for base64 otherwise, which a compatible
    server may not speak. `tokens_in` is None where the server reports no usage."""
    done = _client(http, bearer, slug).embeddings.create(**payload, encoding_format="float", timeout=deadline.timeout())
    return {"vectors": [row.embedding for row in sorted(done.data, key=lambda row: row.index)], "model": done.model,
            "tokens_in": done.usage.prompt_tokens if done.usage else None}


def run(http, bearer: str, deadline: sdk.Deadline, emit, *, slug: str, payload: dict) -> dict:
    """Streamed only when somebody watches, so a buffered caller keeps a provider's own usage figures even where the
    server ignores `include_usage`."""
    client = _client(http, bearer, slug)

    def send(sent: dict) -> dict:
        typed = {k: v for k, v in sent.items() if k in _TYPED}
        extra = {k: v for k, v in sent.items() if k not in _TYPED}
        if emit is not None:
            typed.update(stream=True, stream_options={"include_usage": True})
        raw = client.chat.completions.with_raw_response.create(**typed, extra_body=extra, timeout=deadline.timeout())
        got = {"text": "", "thinking": "", "tools": {}, "finish": "", "usage": None, "model": ""}
        if emit is None:
            done = raw.parse()
            if not done.choices:
                raise httpx2.RemoteProtocolError("the provider answered with no choices")
            message = done.choices[0].message
            got.update(text=message.content or "", thinking=_scratchpad(message), model=done.model, usage=done.usage,
                       finish=done.choices[0].finish_reason or "",
                       tools=dict(enumerate(t.model_dump() for t in message.tool_calls or [])))
        else:
            deadline.watch(raw.http_response)
            with raw.parse() as stream:
                try:
                    for chunk in stream:
                        deadline.watch(raw.http_response, word=_fold(chunk, got, emit))
                except OwnerStopped:
                    # Stopped while it spoke: what was said is the answer and no tool call survives. No usage
                    # was reported, so the reservation settles at its estimate.
                    got["tools"], got["finish"] = {}, "stopped"
        return _answer(got, sdk.reservation_of(raw))

    return sdk.unless_refused(send, payload, ("temperature", *(k for k in payload if k not in _TYPED)), thinking=("reasoning_effort",))


def _scratchpad(delta) -> str:
    """Where a reasoning model puts its thinking: servers disagree on the key, and the SDK keeps both as extras."""
    extra = delta.model_extra or {}
    return extra.get("reasoning_content") or extra.get("reasoning") or ""


def _fold(chunk, got: dict, emit) -> bool:
    """One streamed chunk into the answer; True when it carried a word, a thought or a tool-call piece. Tool
    calls arrive keyed by `index`, not `id`: only the first piece has the id and name."""
    got["usage"] = chunk.usage or got["usage"]
    got["model"] = chunk.model or got["model"]
    if not chunk.choices:
        return False
    choice, heard = chunk.choices[0], False
    got["finish"] = choice.finish_reason or got["finish"]
    for channel, key, piece in (("answer", "text", choice.delta.content), ("thinking", "thinking", _scratchpad(choice.delta))):
        if piece:
            heard, got[key] = True, got[key] + piece
            emit(channel, piece)
    for part in choice.delta.tool_calls or []:
        heard = True
        slot = got["tools"].setdefault(getattr(part, "index", len(got["tools"])),
                                       {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
        slot["id"] = part.id or slot["id"]
        slot["function"]["name"] = (part.function and part.function.name) or slot["function"]["name"]
        slot["function"]["arguments"] += (part.function and part.function.arguments) or ""
    return heard


def _answer(got: dict, reservation: int | None) -> dict:
    """A cache read is part of `prompt_tokens` here, so the settle figure leaves it out (hostd adds it back).
    No usage, or all zeros, settles nothing (`usage` None) and the reservation stays at its estimate.
    `usage_reported` says which, for the receipt. `thought_tokens` is the reasoning inside `completion_tokens`, None when not reported."""
    usage = got["usage"]
    if usage is not None and not (usage.prompt_tokens or usage.completion_tokens):
        usage = None
    prompt, out = (usage.prompt_tokens, usage.completion_tokens) if usage else (0, 0)
    cached = ((usage.prompt_tokens_details and usage.prompt_tokens_details.cached_tokens) or 0) if usage else 0
    thought = getattr(getattr(usage, "completion_tokens_details", None), "reasoning_tokens", None)
    return {"text": got["text"], "thinking": got["thinking"], "model": got["model"], "tokens_in": prompt,
            "tokens_out": out, "cached_in": cached, "thought_tokens": thought if isinstance(thought, int) else None, "tool_calls": list(got["tools"].values()),
            "finish_reason": got["finish"], "reservation": reservation, "usage_reported": usage is not None,
            "usage": {"input_tokens": max(prompt - cached, 0), "output_tokens": out, "cache_read_tokens": cached,
                      "cache_write_tokens": 0} if usage else None}
