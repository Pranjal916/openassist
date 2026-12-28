"""A model's answer read as one JSON object, and the one re-ask every ask for one gets (`ask_object`)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

__all__ = ["REASK", "ask_object", "parse_object"]

#: What an answer that was not one JSON object is told when it is asked again.
REASK = "That answer was not one valid JSON object. Answer again with only the corrected JSON object and nothing else."

_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def parse_object(text: str) -> dict[str, object] | None:
    """The model's answer as one JSON object: the text straight, or what a ```json fence holds. None when it is neither."""
    text = (text or "").strip()
    fenced = _FENCE.search(text)
    for candidate in (text, fenced.group(1) if fenced else ""):
        try:
            parsed = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def ask_object(chat: Callable[[list[dict], int], Any], messages: list[dict], max_tokens: int,
               parse: Callable[[str], dict | None] = parse_object) -> dict | None:
    """`chat(messages, max_tokens)` read as one JSON object, asked once more when it is not: a
    truncated answer with twice the tokens, a malformed one shown its answer and `REASK`. None when
    neither parses. What `chat` raises is the caller's."""
    for last in (False, True):
        result = chat(messages, max_tokens)
        text = getattr(result, "text", "") or ""
        parsed = parse(text)
        if parsed is not None or last:
            return parsed
        if getattr(result, "status", "") == "truncated":
            max_tokens *= 2
        else:
            messages = [*messages, {"role": "assistant", "content": text}, {"role": "user", "content": REASK}]
    return None
