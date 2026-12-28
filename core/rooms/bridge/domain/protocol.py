"""What the broker may ask the bridge, and what it answers: one closed JSON object per line each way.

    {"op": "ping"}                                                  -> {"ok": true}
    {"op": "open", "room", "deadline_s"?, "max_bytes"?}  + 1 fd    -> {"ok": true, "tools": [...], "pin": "<sha256>", "instructions": "..."}
    {"op": "call", "tool", "arguments"?, "deadline_s"?, "max_bytes"?} -> {"ok": true, "result": {...}}
    any refusal                                                     -> {"ok": false, "error": "<code>", "detail"?}

The connection is the session. `flood`, `deadline`, `closed`, `memory` and `protocol` end it; `bad_request`, `busy`
and `server_error` do not, except an over-long request line. A request may ask for less than the bridge's ceilings, never more.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

__all__ = ["BadRequest", "CHILD_MEMORY_BYTES", "DEFAULT_BYTES", "DEFAULT_DEADLINE_S", "MAX_BYTES", "MAX_DEADLINE_S",
           "MAX_REQUEST_BYTES", "MAX_ROOMS", "PARENT_MEMORY_BYTES", "ROOM_BASE_BYTES", "Request", "failure", "ok", "parse_request"]

#: Bytes read per operation, sized with the child memory ceiling so the largest admitted answer fits repeatedly.
DEFAULT_BYTES = 1 << 20
MAX_BYTES = DEFAULT_BYTES
#: Memory: parsing can multiply a line, so each room's child may map only `CHILD_MEMORY_BYTES` more, past which its
#: session ends as `memory` and no other room is hurt. The container holds
#:     PARENT_MEMORY_BYTES + MAX_ROOMS * (ROOM_BASE_BYTES + CHILD_MEMORY_BYTES) <= its `mem_limit`
#: (`tests/deploy/test_bridge_service.py`; `tests/bridge/test_service.py` repeats the largest answer).
PARENT_MEMORY_BYTES = 64 << 20
ROOM_BASE_BYTES = 20 << 20
CHILD_MEMORY_BYTES = 24 << 20
MAX_ROOMS = 8
DEFAULT_DEADLINE_S = 30.0
MAX_DEADLINE_S = 300.0
#: A request line: a call's arguments, which the broker forwarded to a ticket's fingerprint, plus its envelope.
MAX_REQUEST_BYTES = MAX_BYTES + 4096

_ROOM = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_TOOL = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
_FIELDS = MappingProxyType({
    "ping": frozenset(),
    "open": frozenset({"room", "deadline_s", "max_bytes"}),
    "call": frozenset({"tool", "arguments", "deadline_s", "max_bytes"})})


class BadRequest(ValueError):  # noqa: N818
    """The line is not a request the bridge knows; the message is for the broker's log."""


@dataclass(frozen=True)
class Request:
    op: str
    room: str = ""
    tool: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    deadline_s: float = DEFAULT_DEADLINE_S
    max_bytes: int = DEFAULT_BYTES


def _number(body: dict[str, Any], key: str, default: float, ceiling: float) -> float:
    value = body.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 < value <= ceiling:
        raise BadRequest(f"{key} is a number above 0 and at most {ceiling:g}")
    return float(value)


def parse_request(line: bytes) -> Request:
    try:
        body = json.loads(line)
    except (ValueError, RecursionError):
        raise BadRequest("not JSON") from None
    op = body.get("op") if isinstance(body, dict) else None
    if not isinstance(op, str) or op not in _FIELDS:
        raise BadRequest("not a request the bridge knows")
    if stray := set(body) - {"op"} - _FIELDS[op]:
        raise BadRequest(f"{op} takes no {sorted(stray)[0]}")
    room, tool, arguments = str(body.get("room", "")), str(body.get("tool", "")), body.get("arguments", {})
    if (op == "open" and not _ROOM.fullmatch(room)) or (op == "call" and not _TOOL.fullmatch(tool)):
        raise BadRequest("the room or the tool is not a name")
    if not isinstance(arguments, dict):
        raise BadRequest("arguments is an object")
    return Request(op, room, tool, arguments, _number(body, "deadline_s", DEFAULT_DEADLINE_S, MAX_DEADLINE_S),
                   max(1, int(_number(body, "max_bytes", DEFAULT_BYTES, MAX_BYTES))))


def _line(body: dict[str, Any]) -> bytes:
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode() + b"\n"


def ok(**fields: Any) -> bytes:
    return _line({"ok": True, **fields})


def failure(code: str, detail: str = "") -> bytes:
    return _line({"ok": False, "error": code, **({"detail": detail} if detail else {})})
