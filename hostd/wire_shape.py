"""What a model request may say before hostd relays it with the owner's key on it.

A provider does what the body asks with the owner's key: fetch an `image_url`, run a server-side tool, open a
container. Those requests bypass this machine's egress controls, so a hijacked agent could use the forward as an
exit. `check` refuses (never strips) anything that is not a client-side conversation.

An allow-list built from what core sends (`core/inference/sdk_openai.py`, `sdk_anthropic.py`, `embeddings.py`, and the
think controls in `config/providers.json`). A new field is refused until added:
`tests/security/test_provider_wire.py::test_every_request_core_builds_passes_the_shape_check` fails first.
`PROVIDER_SIDE` names known exits for the walls.

The bytes checked are the bytes relayed: strict UTF-8 JSON, no repeated key at any depth, no `NaN`, no nesting past
`MAX_DEPTH`, so hostd's reading is the provider's; the raw bytes go on unchanged (streams and prompt caches intact).

Content is a string or parts of `text`, `tool_use`, `tool_result`, `thinking`, `redacted_thinking`, `image` (Anthropic) or `text`,
`image_url` (OpenAI), each with its own keys only; an image is its own bytes of an `IMAGE_TYPES` type, never a URL to fetch. Tools are client tools only. A field outside messages, system, tools,
input and the think fields holds a scalar. No query string except a listing's `limit`. A refusal names the field,
never a value. Not here: the model name (a model alone can turn a hosted tool on).
"""

from __future__ import annotations

import json
import re
import urllib.parse

from core.config.wire import IMAGE_TYPES

__all__ = ["ANTHROPIC", "OPENAI", "MAX_BODY_BYTES", "MAX_DEPTH", "PROVIDER_SIDE", "Refused", "check", "fields", "images_in"]

ANTHROPIC = "anthropic-messages"
OPENAI = "openai-compat"

#: The largest request body relayed: well above a full 1M-token context and its tool schemas, so it bounds only a body
#: that is not a conversation.
MAX_BODY_BYTES = 32 * 1024 * 1024

#: The deepest a body may nest. Core's deepest is a tool's JSON schema inside `tools`, about a dozen levels.
MAX_DEPTH = 64

#: Top-level fields that make the provider act on its own side: an MCP connector, a code container, web search, a
#: plugin, a hosted file store. Refused by the allow-list; named so the walls and the docs can say which.
PROVIDER_SIDE = frozenset({"mcp_servers", "container", "web_search_options", "plugins", "tool_resources"})

#: Each wire's think fields (`config/providers.json` `think_control`), with the keys each may hold.
_THINK: dict[str, dict[str, frozenset[str] | None]] = {ANTHROPIC: {"thinking": frozenset({"type", "budget_tokens"}), "output_config": frozenset({"effort"})},
          OPENAI: {"reasoning_effort": None}}

_MESSAGES = frozenset({"model", "messages", "max_tokens", "system", "tools", "temperature", "stream"})
_CHAT = frozenset({"model", "messages", "temperature", "max_tokens", "max_completion_tokens", "tools", "prompt_cache_key",
                   "stream", "stream_options"})

#: `(wire, path)` to the top-level fields a request there may carry. `stream` and `stream_options` are the SDKs' own.
_FIELDS: dict[tuple[str, str], frozenset[str]] = {
    (ANTHROPIC, "v1/messages"): _MESSAGES | frozenset(_THINK[ANTHROPIC]),
    (ANTHROPIC, "v1/messages/count_tokens"): frozenset({"model", "messages", "system", "tools"}) | frozenset(_THINK[ANTHROPIC]),
    (OPENAI, "chat/completions"): _CHAT | frozenset(_THINK[OPENAI]),
    (OPENAI, "embeddings"): frozenset({"model", "input", "encoding_format"}),
}

#: Fields read by their own rule below; every other allowed field holds a scalar.
_STRUCTURED = frozenset({"messages", "system", "tools", "input", "stream_options"}) | frozenset(_THINK[ANTHROPIC]) | frozenset(_THINK[OPENAI])

#: The content part types a message may carry, per wire, and the keys each part may hold. None of them names a URL or a
#: file the provider would fetch.
_PARTS = {
    ANTHROPIC: {"text": frozenset({"type", "text", "cache_control"}),
                "tool_use": frozenset({"type", "id", "name", "input", "cache_control"}),
                "tool_result": frozenset({"type", "tool_use_id", "content", "is_error", "cache_control"}),
                "thinking": frozenset({"type", "thinking", "signature"}),
                "redacted_thinking": frozenset({"type", "data"}),
                "image": frozenset({"type", "source", "cache_control"})},
    OPENAI: {"text": frozenset({"type", "text"}), "image_url": frozenset({"type", "image_url"})},
}

#: An OpenAI image part's whole `url`: the bytes inline, of an allowed type. A data URL is read here and by the provider the same way.
_DATA_URL = re.compile(r"data:(" + "|".join(re.escape(t) for t in IMAGE_TYPES) + r");base64,[A-Za-z0-9+/]+={0,2}")

#: The keys a message may hold, per wire (`sdk_openai._MESSAGE_KEYS`; `sdk_anthropic.turns`).
_MESSAGE_KEYS = {ANTHROPIC: frozenset({"role", "content"}),
                 OPENAI: frozenset({"role", "content", "tool_calls", "tool_call_id", "name"})}

#: The query a read may carry: the Anthropic SDK's model listing asks for one page by `limit`.
_QUERY = {(ANTHROPIC, "v1/models"): frozenset({"limit"})}

#: The longest field name a refusal repeats: a key is the caller's own text.
_NAME_CAP = 64


class Refused(ValueError):
    """The request is not a shape this route forwards; `field` is where, and the message never holds a value."""

    def __init__(self, field: str, why: str) -> None:
        self.field = field
        super().__init__(f"{field} {why}")


def fields(wire: str, path: str) -> frozenset[str]:
    """The top-level fields a request on `wire` to `path` may carry; empty for a path that takes no body."""
    return _FIELDS.get((wire, path), frozenset())


def _name(key: object) -> str:
    text = key if isinstance(key, str) else type(key).__name__
    return repr(text[:_NAME_CAP])


def _unique(pairs: list[tuple[str, object]]) -> dict:
    """`json`'s object hook: a key said twice is read one way here and maybe another way by the provider."""
    seen: dict = {}
    for key, value in pairs:
        if key in seen:
            raise Refused(_name(key), "is repeated in one object.")
        seen[key] = value
    return seen


def _no_constant(name: str):
    raise Refused("the body", "is not strict JSON.")


def _depth(value: object) -> int:
    """How deep `value` nests, without recursion (a deep body must be a 400, never a `RecursionError`)."""
    deepest, stack = 0, [(value, 1)]
    while stack:
        node, level = stack.pop()
        deepest = max(deepest, level)
        if deepest > MAX_DEPTH:
            break
        if isinstance(node, dict):
            stack.extend((child, level + 1) for child in node.values())
        elif isinstance(node, list):
            stack.extend((child, level + 1) for child in node)
    return deepest


def _parse(raw: bytes) -> object:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("the body", "must be UTF-8.") from None
    try:
        return json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except RecursionError:
        raise Refused("the body", f"nests deeper than {MAX_DEPTH} levels.") from None
    except ValueError as exc:
        if isinstance(exc, Refused):
            raise
        raise Refused("the body", "must be a JSON object.") from None


def _query(wire: str, method: str, path: str, query: str) -> None:
    if not query:
        return
    allowed = _QUERY.get((wire, path), frozenset()) if method == "GET" else frozenset()
    try:
        pairs = urllib.parse.parse_qsl(query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise Refused("the query string", "is not one this route forwards.") from None
    for key, _value in pairs:
        if key not in allowed:
            raise Refused(f"query {_name(key)}", "is not one this route forwards.")


def check(wire: str, method: str, path: str, raw: bytes, query: str = "") -> None:
    """Nothing, or `Refused`. A GET carries no body; a POST is a JSON object of the fields `fields` names, whose
    messages, system prompt, tools and think fields are the client-side shapes above. Anything this cannot read is refused."""
    _query(wire, method, path, query)
    if len(raw) > MAX_BODY_BYTES:
        raise Refused("the body", f"is over {MAX_BODY_BYTES} bytes.")
    if method != "POST":
        if raw.strip():
            raise Refused("the body", "must be empty on a read.")
        return
    allowed = fields(wire, path)
    body = _parse(raw)
    if not isinstance(body, dict):
        raise Refused("the body", "must be a JSON object.")
    if _depth(body) > MAX_DEPTH:
        raise Refused("the body", f"nests deeper than {MAX_DEPTH} levels.")
    for key, value in body.items():
        if key not in allowed:
            raise Refused(_name(key), "is not a field this route forwards.")
        if key not in _STRUCTURED and isinstance(value, (dict, list)):
            raise Refused(_name(key), "must be a single value.")
    if "messages" in body:
        _messages(wire, body["messages"])
    if "system" in body:
        _content(wire, body["system"], "'system'")
    if "tools" in body:
        _tools(wire, body["tools"])
    if "input" in body:
        _input(body["input"])
    if "stream_options" in body:
        _flat(body["stream_options"], "'stream_options'", frozenset({"include_usage"}))
    for name, keys in _THINK[wire].items():
        if name in body:
            if keys is None:
                if isinstance(body[name], (dict, list)):
                    raise Refused(_name(name), "must be a single value.")
            else:
                _flat(body[name], _name(name), keys)


def _flat(value: object, where: str, keys: frozenset[str]) -> None:
    """An object of the named keys, each holding a scalar."""
    if not isinstance(value, dict):
        raise Refused(where, "must be an object.")
    for key, inner in value.items():
        if key not in keys or isinstance(inner, (dict, list)):
            raise Refused(f"{where}.{_name(key)}", "is not a key this route forwards.")


def _input(value: object) -> None:
    """An embedding's input: text, or a list of texts or of token ids."""
    items = value if isinstance(value, list) else [value]
    for item in items:
        tokens = item if isinstance(item, list) else [item]
        if not all(isinstance(t, (str, int)) and not isinstance(t, bool) for t in tokens):
            raise Refused("'input'", "must be text or token ids.")


def _messages(wire: str, messages: object) -> None:
    if not isinstance(messages, list):
        raise Refused("'messages'", "must be a list.")
    for i, message in enumerate(messages):
        if not isinstance(message, dict):
            raise Refused(f"messages[{i}]", "must be an object.")
        for key in message:
            if key not in _MESSAGE_KEYS[wire]:
                raise Refused(f"messages[{i}].{_name(key)}", "is not a key this route forwards.")
        if "content" in message:
            _content(wire, message["content"], f"messages[{i}].content")


def _content(wire: str, content: object, where: str) -> None:
    """A string, null, or a list of parts of an allowed type with that type's keys; a `tool_result`'s own content is read
    the same way, without recursion beyond it (a result inside a result is refused)."""
    if content is None or isinstance(content, str):
        return
    if not isinstance(content, list):
        raise Refused(where, "must be text or a list of parts.")
    for j, part in enumerate(content):
        at = f"{where}[{j}]"
        keys = _PARTS[wire].get(str(part.get("type"))) if isinstance(part, dict) else None
        if keys is None or not part.keys() <= keys:
            raise Refused(at, "is a content part of a type or with a key this route does not forward.")
        if part["type"] in ("image", "image_url"):
            _image(wire, part, at)
        elif part["type"] == "tool_result" and isinstance(part.get("content"), list):
            for k, inner in enumerate(part["content"]):
                if not isinstance(inner, dict) or inner.get("type") != "text" or not inner.keys() <= _PARTS[wire]["text"]:
                    raise Refused(f"{at}.content[{k}]", "is a content part of a type or with a key this route does not forward.")
        elif part["type"] == "tool_result" and not (part.get("content") is None or isinstance(part.get("content"), str)):
            raise Refused(f"{at}.content", "must be text or a list of parts.")


def _image(wire: str, part: dict, at: str) -> None:
    """An image part holds its bytes, never a place to fetch them from."""
    if wire == ANTHROPIC:
        source = part.get("source")
        ok = (isinstance(source, dict) and source.keys() == {"type", "media_type", "data"} and source["type"] == "base64"
              and source["media_type"] in IMAGE_TYPES and isinstance(source["data"], str))
    else:
        inner = part.get("image_url")
        ok = (isinstance(inner, dict) and inner.keys() == {"url"} and isinstance(inner["url"], str)
              and _DATA_URL.fullmatch(inner["url"]) is not None)
    if not ok:
        raise Refused(f"{at}", "is an image that is not its own bytes of an allowed type.")


def images_in(body: dict) -> tuple[int, int]:
    """How many image parts a checked body's messages carry, and the characters of their bytes."""
    count = chars = 0
    for message in body.get("messages") or ():
        content = message.get("content") if isinstance(message, dict) else None
        for part in content if isinstance(content, list) else ():
            if isinstance(part, dict) and part.get("type") == "image":
                count, chars = count + 1, chars + len(part["source"]["data"])
            elif isinstance(part, dict) and part.get("type") == "image_url":
                count, chars = count + 1, chars + len(part["image_url"]["url"])
    return count, chars


def _tools(wire: str, tools: object) -> None:
    if not isinstance(tools, list):
        raise Refused("'tools'", "must be a list.")
    for k, tool in enumerate(tools):
        if not isinstance(tool, dict):
            raise Refused(f"tools[{k}]", "must be an object.")
        kind = tool.get("type")
        client_side = kind == "function" if wire == OPENAI else kind in (None, "custom")
        # A second spelling of `type` is a type to a provider that reads keys without case.
        respelled = any(isinstance(key, str) and key != "type" and key.lower() == "type" for key in tool)
        if not client_side or respelled:
            raise Refused(f"tools[{k}]", "is a provider-side tool; only tools the client runs are forwarded.")
