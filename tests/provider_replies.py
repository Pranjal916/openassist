"""What a provider answers, as hostd relays it: the bytes `anthropic` and `openai` read."""
from __future__ import annotations

import json

import httpx2


def _headers(reservation: int | None, **more) -> dict:
    return {**({"X-OA-Reservation": str(reservation)} if reservation else {}), **more}


def refusal(status: int, body: dict | str, **headers) -> httpx2.Response:
    """A provider's, or hostd's, error: a JSON body under a status."""
    return httpx2.Response(status, headers=headers, content=body if isinstance(body, str) else json.dumps(body))


def anthropic_stream(text: str = "", *, thinking: str = "", calls=(), usage: dict | None = None,
                     stop: str = "end_turn", model: str = "claude-sonnet-5-5", reservation: int | None = 7,
                     fail_after: bool = False, cut: bool = False) -> httpx2.Response:
    """A Messages stream. `calls` is `[(id, name, arguments)]`; `fail_after` ends it on an `error` event instead,
    `cut` closes it cleanly before the model finished."""
    used = {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
            **(usage or {})}
    # The thinking count arrives with the final figures, on `message_delta`, as the API sends it.
    details = {"output_tokens_details": used.pop("output_tokens_details")} if "output_tokens_details" in used else {}
    events = [("message_start", {"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": model, "content": [], "stop_reason": None,
        "usage": {**used, "output_tokens": 1}}})]
    blocks = ([({"type": "thinking", "thinking": "", "signature": ""}, {"type": "thinking_delta", "thinking": thinking})]
              if thinking else [])
    blocks += [({"type": "text", "text": ""}, {"type": "text_delta", "text": text})] if text else []
    blocks += [({"type": "tool_use", "id": i, "name": n, "input": {}},
                {"type": "input_json_delta", "partial_json": json.dumps(a)}) for i, n, a in calls]
    for index, (start, delta) in enumerate(blocks):
        events += [("content_block_start", {"type": "content_block_start", "index": index, "content_block": start}),
                   ("content_block_delta", {"type": "content_block_delta", "index": index, "delta": delta}),
                   ("content_block_stop", {"type": "content_block_stop", "index": index})]
    events += ([] if cut else
               [("error", {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})]
               if fail_after else
               [("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                                   "usage": {"output_tokens": used["output_tokens"], **details}}),
                ("message_stop", {"type": "message_stop"})])
    body = "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events)
    return httpx2.Response(200, headers=_headers(reservation, **{"content-type": "text/event-stream"}),
                           content=body.encode())


def _completion_usage(prompt: int, out: int, cached: int, reasoning: int | None = None) -> dict:
    return {"prompt_tokens": prompt, "completion_tokens": out, "total_tokens": prompt + out,
            "prompt_tokens_details": {"cached_tokens": cached},
            **({"completion_tokens_details": {"reasoning_tokens": reasoning}} if reasoning is not None else {})}


def openai_completion(text: str = "", *, thinking: str = "", calls=(), prompt: int = 20, out: int = 5,
                      cached: int = 0, finish: str = "stop", model: str = "gpt-x", reservation: int | None = 7,
                      scratchpad_key: str = "reasoning_content", usage: bool = True, reasoning: int | None = None) -> httpx2.Response:
    """A buffered chat completion. `calls` is `[(id, name, arguments)]`; `usage=False` leaves the figures out."""
    message = {"role": "assistant", "content": text,
               **({scratchpad_key: thinking} if thinking else {}),
               **({"tool_calls": [{"id": i, "type": "function",
                                   "function": {"name": n, "arguments": json.dumps(a)}} for i, n, a in calls]}
                  if calls else {})}
    return httpx2.Response(200, headers=_headers(reservation), json={
        "id": "c1", "object": "chat.completion", "created": 1, "model": model,
        **({"usage": _completion_usage(prompt, out, cached, reasoning)} if usage else {}),
        "choices": [{"index": 0, "finish_reason": finish, "message": message}]})


def openai_stream(text: str = "", *, thinking: str = "", calls=(), prompt: int = 20, out: int = 5, cached: int = 0,
                  finish: str = "stop", model: str = "gpt-x", reservation: int | None = 7,
                  fail_after: bool = False, usage: bool = True, reasoning: int | None = None) -> httpx2.Response:
    """A chat-completions stream: the thought, then the words, then each call in two pieces (its name, then its
    arguments, which is how a server splits them), then the usage-only chunk `include_usage` asks for."""
    def chunk(delta=None, finish_reason=None, **more):
        return {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": model, **more,
                "choices": [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish_reason}]}

    frames = [chunk({"role": "assistant", "reasoning_content": thinking})] if thinking else []
    frames += [chunk({"content": text[:2]}), chunk({"content": text[2:]})] if text else []
    for index, (i, n, a) in enumerate(calls):
        raw = json.dumps(a)
        frames += [chunk({"tool_calls": [{"index": index, "id": i, "type": "function",
                                          "function": {"name": n, "arguments": raw[:3]}}]}),
                   chunk({"tool_calls": [{"index": index, "function": {"arguments": raw[3:]}}]})]
    if fail_after:
        frames.append({"error": {"message": "upstream failed", "code": 502}})
    else:
        frames.append(chunk({}, finish))
        frames += [chunk(usage=_completion_usage(prompt, out, cached, reasoning))] if usage else []
    body = "".join(f"data: {json.dumps(f)}\n\n" for f in frames) + ("" if fail_after else "data: [DONE]\n\n")
    return httpx2.Response(200, headers=_headers(reservation, **{"content-type": "text/event-stream"}),
                           content=body.encode())
