"""`Door` on the console's chat door (`core/chat.py`): the browser's turn, steer and Stop, for words a channel's pump took from the owner.

The decision is the browser face's, one function both call (`core.chat.into_the_going_run`): a message for a conversation with a run going
steers that run, a run nothing reads takes nothing, and anything else is a new turn. The words go in as `owner_typed`, so the sentinel hears them as the owner's, and the
receipt names the platform they came by. Each call opens its own connection on a worker thread, as the browser face's request does.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from collections.abc import AsyncIterator, Callable
from contextlib import closing
from typing import Any

from core import chat as chat_mod
from core.channels.ports import Said
from core.db import migrate
from core.agent.loop import mode as mode_mod
from core.agent.loop import runbus as runbus_mod
from core.runs import cancel as cancel_mod
from core.runs import inflight as inflight_mod
from core.security import parks as parks_mod
from core.security import rails as rails_mod
from core.sessions import moderecord as moderecord_mod
from core.sessions import store as sessions_mod
from core.agent.subagents import followup as followup_mod
from core.types import new_id

__all__ = ["ChatDoor"]


class ChatDoor:
    def __init__(self, db_path: Path | str, resolve_model: Callable[[str | None], dict[str, Any]]) -> None:
        self._db = db_path
        self._resolve = resolve_model

    async def open_session(self, platform: str, title: str) -> str:
        return await asyncio.to_thread(self._open, platform, title)

    async def exists(self, session_id: str) -> bool:
        return await asyncio.to_thread(self._exists, session_id)

    async def say(self, session_id: str, text: str, *, client_msg_id: str, via: str, space: str | None) -> Said | None:
        return await asyncio.to_thread(self._say, session_id, text, client_msg_id, via, space)

    async def stop(self, session_id: str) -> bool:
        return await asyncio.to_thread(self._stop, session_id)

    def frames(self, trace_id: str) -> AsyncIterator[tuple[str, Any]]:
        return runbus_mod.follow(trace_id)

    def follow_ups(self, serve: Callable[[str], tuple[str | None, Callable[[str], None]] | None]) -> None:
        followup_mod.register_channel(serve)

    def _open(self, platform: str, title: str) -> str:
        with closing(migrate.connect(self._db)) as conn:
            made = sessions_mod.create(conn, title=title, source=platform, mode=mode_mod.default(conn))
            moderecord_mod.record(made.id, made.mode)
            return made.id

    def _exists(self, session_id: str) -> bool:
        with closing(migrate.connect(self._db)) as conn:
            return sessions_mod.get(conn, session_id) is not None

    def _say(self, session_id: str, text: str, client_msg_id: str, via: str, space: str | None) -> Said | None:
        with closing(migrate.connect(self._db)) as conn:
            found = sessions_mod.get(conn, session_id)
            if found is None:
                raise LookupError(f"no conversation {session_id}")
            picked = self._resolve(found.model)
            into = chat_mod.into_the_going_run(conn, found, text, client_msg_id=client_msg_id, picked=picked)
            if isinstance(into, chat_mod.NotAnswering):
                return None
            if into is not None:
                return Said(into.trace_id, steered=True, trusted=into.trusted, duplicate=into.duplicate)
            trace_id = new_id()
            try:
                first = chat_mod.claim_turn(conn, found, client_msg_id, trace_id)
            except chat_mod.ClaimContended:
                return None                                                                         # nothing started: the chat hears it was not delivered
            if first is not None:                                                                   # a redelivery of the message that started a turn
                return Said(first.trace_id, steered=True, trusted=first.trusted, duplicate=True)
            label = text.splitlines()[0][:_label_chars()] if text else ""
            try:
                started = chat_mod.turn(conn, self._db, found, text, picked=picked, source=via, kind="chat", label=label,
                                        owner_typed=True, said_via=via, trace_id=trace_id, pinned_space=(space,))
            except BaseException:
                chat_mod.release_turn(conn, found, client_msg_id, trace_id)
                raise
            return Said(started.trace_id)

    def _stop(self, session_id: str) -> bool:
        with closing(migrate.connect(self._db)) as conn:
            live = inflight_mod.live_run(conn, session_id)
            if live is None:
                return False
            try:
                cancel_mod.request(conn, live["trace_id"])
            except cancel_mod.CancelRefused:
                return False
        parks_mod.close_run(live["trace_id"], "the run was stopped")   # the owner's Stop closes the run's parks, as the browser's does
        return True


def _label_chars() -> int:
    return rails_mod.agent_optional_positive_int("run_label_chars_max") or 80
