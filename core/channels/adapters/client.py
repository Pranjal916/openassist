"""The console's side of the channels service (`service.py`) over its hop socket: `ServiceHost`, the `ChannelHost`, and `RemoteChannel`, a
platform whose every call is one operation on it, so the app's stream and delivery run in the console while the adapter and its token stay
in the service. The console never connects a platform, and a card goes as a `PromptOp`, which the service fits.

Calls go through `core.clients.hostd.fetch_json` with `base` the service's URL, which sends no bearer: the console's uid is what the service
checks. Each call runs on a worker thread, so a long read of the events never holds the console's loop.

An operation the service could not be asked is `transient`, and one it refused (a wrong shape, a wire of another build, a target outside the
binding) is `forbidden`, so the stream and delivery treat each as any failed send and only the first invites a retry. A read of the
events that fails raises: the pump owns the retry.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

from core.channels.domain import wire
from core.channels.domain.card_fit import Shown
from core.channels.domain.enrolled import Enrolled
from core.channels.domain.inbound import Cursor, Events
from core.channels.domain.ops import EditOp, Op, RetireOp, SendOp, ThreadOp, TypingOp
from core.channels.domain.outbound import Body, ErrorKind, Sent
from core.channels.domain.platform import Identity, Limits, NotSupported, Secret
from core.channels.domain.refs import ChatRef, MessageRef
from core.channels.ports import ChannelHost, Sink
from core.clients import hostd as hostd_client

__all__ = ["URL_ENV", "RemoteChannel", "ServiceHost", "deployed", "fetch"]

#: Where the channels service answers: the hop table's `channels`, which `core.util.hops` turns into its socket. Unset where no channels
#: service is deployed (the host lane): `deployed` is False and nothing here is called.
URL_ENV = "OPENASSIST_CHANNELS_URL"

#: Beyond the host's own longest wait, so a read that waited it out is answered rather than cut.
READ_SLACK_S = 10.0

Fetch = Callable[..., dict[str, Any]]


def deployed() -> bool:
    return bool(os.environ.get(URL_ENV, "").strip())


def fetch(path: str, **kw: Any) -> dict[str, Any]:
    """One call to the channels service, with `fetch_json`'s errors and no bearer."""
    if not deployed():
        raise hostd_client.HostdUnavailable("no channels service is deployed here")
    return hostd_client.fetch_json(path, base=os.environ[URL_ENV].strip(), **kw)


class ServiceHost:
    def __init__(self, fetch: Fetch = fetch) -> None:
        self._fetch = fetch

    async def enrolled(self) -> tuple[Enrolled, ...]:
        got = await asyncio.to_thread(self._fetch, "/v1/channels")
        return tuple(wire.enrolled_in(e) for e in got.get("channels", []))

    async def events(self, after: Cursor, *, wait_s: float = 0.0) -> Events:
        query = urlencode({"epoch": after.epoch, "after": after.seq, "wait_s": wait_s})
        got = await asyncio.to_thread(self._fetch, f"/v1/channels/events?{query}", timeout=wait_s + READ_SLACK_S)
        return wire.events_in(got)

    async def do(self, op: Op) -> Sent:
        try:
            got = await asyncio.to_thread(self._fetch, "/v1/channels/do", method="POST", body=wire.op_out(op))
        except hostd_client.HostdRefused:
            return Sent(False, error_kind=ErrorKind.FORBIDDEN)       # refused stays refused: a retry would be refused again
        except hostd_client.HostdUnavailable:
            return Sent(False, error_kind=ErrorKind.TRANSIENT)
        return wire.sent_in(got)

    async def drained(self, platform: str) -> bool:
        """The replies to a removed channel are finished; whether the service had its client staying for them. The service closes that client
        at its own deadline when this is not heard."""
        got = await asyncio.to_thread(self._fetch, f"/v1/channels/{platform}/drained", method="POST")
        return bool(got.get("closed"))


class RemoteChannel:
    def __init__(self, host: ChannelHost, enrolled: Enrolled) -> None:
        self._host = host
        self._enrolled = enrolled

    @property
    def platform(self) -> str:
        return self._enrolled.platform

    @property
    def limits(self) -> Limits:
        return self._enrolled.limits

    async def connect(self, secret: Secret, sink: Sink, *, is_reconnect: bool = False, owner_id: str = "") -> Identity:
        raise NotSupported("the console connects no platform: the host does, with the token it holds")

    async def disconnect(self) -> None:
        raise NotSupported("the console connects no platform")

    async def send(self, to: ChatRef, body: Body) -> Sent:
        return await self._host.do(SendOp(to, body))

    async def edit(self, msg: MessageRef, text: str, *, final: bool) -> Sent:
        return await self._host.do(EditOp(msg, text, final))

    async def typing(self, to: ChatRef) -> Sent:
        return await self._host.do(TypingOp(to))

    async def open_thread(self, at: MessageRef, title: str) -> Sent:
        return await self._host.do(ThreadOp(at, title))

    async def prompt(self, to: ChatRef, view: Shown) -> Sent:
        raise NotSupported("a card goes to the host as a PromptOp, which fits it")

    async def retire(self, msg: MessageRef, outcome: str) -> Sent:
        return await self._host.do(RetireOp(msg, outcome))
