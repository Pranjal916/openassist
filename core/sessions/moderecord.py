"""The mode each conversation runs in, kept where the agent cannot write.

SECURITY: `sessions.permission_mode` is on a volume the agent writes, so one `UPDATE` would move a chat to
Auto; a turn is never minted under it. This record (`{conversation id: mode}`) is on the console-only `policy`
volume (`core.datadir.policy_dir`), written wherever the console sets a mode and dropped with the
conversation. It is the mode `GET /sessions` serves (Manual with no entry). `core.chat.turn` states it at the
mint when the turn names none; with no entry or an unreadable record it states none, and the sentinel keeps
the last, else Manual.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
from collections.abc import Iterator
from pathlib import Path

from core import datadir
from core.util import shape
from core.util.atomic import atomic_write_bytes

__all__ = ["FILE", "path", "of", "every", "record", "forget"]

FILE = "chat-modes.json"
#: The four modes (`core.agent.loop.mode.MODES`) and the retired words, read as Manual (`core.agent.loop.mode.LEGACY`).
_MODES = ("manual", "accept_edits", "plan", "auto")
_RETIRED = {"ask": "manual", "act": "manual"}


def path() -> Path:
    return datadir.policy_dir() / FILE


def _read() -> dict[str, str]:
    """The record; a file that is missing, does not read, or holds anything but the four modes is none at all."""
    try:
        raw = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict) or not all(isinstance(k, str) and v in _MODES for k, v in raw.items()):
        return {}
    return raw


def of(conversation_id: str | None) -> str:
    """The mode the console set for the conversation, or "" for none."""
    return _read().get(conversation_id or "", "") if conversation_id else ""


def every() -> dict[str, str]:
    """The whole record, read once for a list of conversations."""
    return _read()


@contextlib.contextmanager
def _locked() -> Iterator[dict[str, str]]:
    where = path()
    with shape.open_lock(where.with_suffix(".lock")) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            found = _read()
            yield found
            atomic_write_bytes(where, json.dumps(found, separators=(",", ":"), sort_keys=True).encode())
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def record(conversation_id: str, mode: str) -> None:
    """The console set the conversation's mode: a retired word is Manual, and any other word is refused."""
    mode = _RETIRED.get(mode, mode)
    if mode not in _MODES:
        raise ValueError(f"mode must be one of {_MODES}, got {mode!r}")
    with _locked() as found:
        found[conversation_id] = mode


def forget(conversation_id: str) -> None:
    """The conversation is gone: its entry goes with it."""
    with _locked() as found:
        found.pop(conversation_id, None)
