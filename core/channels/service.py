"""`openassist channels`: the chat platforms' clients in a process of their own, with its own smokescreen and no secret but the channel tokens
hostd lends it (`lender.py`). It answers its hop socket alone: every route is the console's, `/healthz` its own too (`CALLERS`).

| Route | Does |
|---|---|
| `PUT /v1/channels/{platform}` | the token and the owner binding to the vault (`registry.entry`); with `pair`, binds the account that sent the code |
| `DELETE /v1/channels/{platform}`; `POST .../check`, `.../pair`, `.../drained` | forgets, the client staying for replies in flight with `drain`; connects and says who the bot is; a pairing code; the replies are finished, so the client closes |
| `GET /v1/channels`, `/events`; `POST /v1/channels/do` | what is enrolled (never a token), the events after a cursor, one operation |

No answer carries the token: it goes from the lender into one adapter's `connect`. At start each enrolled platform connects again
beside the server (`reconnect`), waiting out a vault that is away; one that will not connect is left for the owner's Check.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from core.channels.adapters.lender import URL_ENV, Lender, VaultAwayError
from core.channels.app.host import MAX_WAIT_S, PAIR_S, LocalHost, opened, paired
from core.channels.app.intake import Intake
from core.channels.domain import wire
from core.channels.domain.inbound import Cursor
from core.channels.domain.platform import BadToken
from core.channels.ports import Channel
from core.channels.registry import CHANNELS, ChannelRow, entry
from core.channels.registry import row as row_of
from core.clients import hostd_api as api
from core.util import hops, watchdog

__all__ = ["ADAPTERS", "CALLEE", "CALLERS", "PROXY_ENV", "create_app", "reconnect", "serve"]

log = logging.getLogger(__name__)

CALLEE = "channels"
#: Who may call which route: the console every one, the service's own healthcheck `/healthz`. `serve` holds the hop table to these names.
CALLERS: Mapping[str, tuple[str, ...] | None] = MappingProxyType({"console": None, "channels": ("/healthz",)})
#: The one way out, its own smokescreen (`config/smokescreen/channels.acl.yaml`).
PROXY_ENV = "OPENASSIST_EGRESS_PROXY"
SHUTDOWN_GRACE_S = 8.0


def _maker(r: ChannelRow) -> Callable[[], Channel]:
    def made() -> Channel:
        module, _, name = r.adapter.partition(":")
        make: Callable[[str | None], Channel] = getattr(importlib.import_module(module), name)
        return make(os.environ.get(PROXY_ENV) or None)
    return made


#: platform -> its adapter, made once per process. The loopback platform is a test double and never here.
ADAPTERS: Mapping[str, Callable[[], Channel]] = MappingProxyType({r.platform: _maker(r) for r in CHANNELS})


#: How long `reconnect` waits before asking a vault that is away again: the first wait, doubled each pass up to the cap.
VAULT_RETRY_S = (1.0, 60.0)


async def reconnect(host: LocalHost, lender: Lender, *, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> list[str]:
    """Connect every platform the vault holds an entry for; the platforms connected. A vault that is away (a host restart starts every container at
    once) is asked again with capped backoff until it answers, logged once each way; any other failure is logged by its kind, never its text."""
    up: list[str] = []
    waiting, wait_s, away = list(host.platforms), VAULT_RETRY_S[0], False
    while waiting:
        missed = []
        for platform in waiting:
            try:
                entry_of = opened(platform, await run_in_threadpool(lender.get, platform))
                if entry_of is not None:
                    await host.connect(*entry_of)
                    up.append(platform)
            except VaultAwayError:
                missed.append(platform)
            except Exception as exc:                                                # noqa: BLE001 - one platform away holds up no other
                log.warning("channels: %s did not connect at start (%s); Check in Settings tries again", platform, type(exc).__name__)
        if missed and not away:
            log.warning("channels: the vault is not answering; asking it again until it does")
        elif away and not missed:
            log.info("channels: the vault answers again")
        away, waiting = bool(missed), [p for p in missed if host.live(p) is None]
        if waiting:
            await sleep(wait_s)
            wait_s = min(wait_s * 2, VAULT_RETRY_S[1])
    return up


async def _gate(request: Request) -> None:
    caller = request.client.host if request.client else ""
    route = getattr(request.scope.get("route"), "path", "")
    if caller not in CALLERS or route not in (CALLERS[caller] or (route,)):
        raise HTTPException(status_code=403, detail=f"{caller or 'an unnamed peer'} is not granted {route}")


def create_app(adapters: Mapping[str, Callable[[], Channel]] | None = None, lender: Lender | None = None) -> FastAPI:
    lender = lender or Lender(url=os.environ.get(URL_ENV) or "http://vault")
    intake = Intake()
    host = LocalHost({name: make() for name, make in (ADAPTERS if adapters is None else adapters).items()}, intake)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        task = asyncio.get_running_loop().create_task(reconnect(host, lender))
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
            await host.close()

    app = FastAPI(title="channels", docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(_gate)], lifespan=lifespan)
    app.state.host = host
    _routes(app, host, intake, lender)
    return app


async def _vault(call: Callable[..., Any], *args: Any) -> Any:
    try:
        return await run_in_threadpool(call, *args)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except VaultAwayError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


def _routes(app: FastAPI, host: LocalHost, intake: Intake, lender: Lender) -> None:  # noqa: C901 - one route each
    router = APIRouter()

    def known(platform: str) -> None:
        if platform not in host.platforms:
            raise HTTPException(status_code=404, detail=f"no channel adapter for {platform!r} in this build")

    @router.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"status": "ok", "platforms": list(host.platforms)}

    @router.get("/v1/channels")
    async def channels() -> api.ChannelsHeld:
        pairing = {p: got for p in host.platforms if (got := host.pairing(p)) is not None}
        return api.ChannelsHeld(platforms=list(host.platforms), channels=[wire.enrolled_out(e) for e in await host.enrolled()],
                                drops=dict(intake.drops), pairing=pairing)

    @router.put("/v1/channels/{platform}")
    async def enrol(platform: str, body: Annotated[Any, Body()] = None) -> api.ChannelEnrolled:
        """Hold the token and the binding, or with `pair` bind the held token to the account that sent the code (`host.paired`). A live
        client of the old entry is disconnected; `check` connects the new one."""
        known(platform)
        if isinstance(body, dict) and body.get("pair") is True:
            if (claim := host.claimed(platform)) is None:
                raise HTTPException(status_code=409, detail="no account has sent the code yet, or it expired: press Pair for a new code")
            held = await _vault(lender.get, platform)
            if not held or not held.get("token"):
                raise HTTPException(status_code=404, detail=f"{platform!r} holds no token: paste it first")
            await _vault(lender.put, platform, paired(held, claim))
        else:
            try:
                checked = entry(body, platform)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None
            await _vault(lender.put, platform, checked)
        await host.disconnect(platform)
        return api.ChannelEnrolled(platform=platform, stored=True)

    @router.delete("/v1/channels/{platform}")
    async def forget(platform: str, drain: bool = Query(default=False)) -> api.ChannelForgotten:
        """The token goes and nobody is obeyed from now. With `drain` (the console has a reply streaming to this channel) the client stays for
        replies alone until `drained` or `host.DRAIN_S`; without it, it closes now."""
        known(platform)
        await host.remove(platform, drain=drain)
        return api.ChannelForgotten(platform=platform, forgotten=await _vault(lender.delete, platform))

    @router.post("/v1/channels/{platform}/drained")
    async def drained(platform: str) -> api.ChannelDrained:
        known(platform)
        return api.ChannelDrained(platform=platform, closed=await host.drained(platform))

    @router.post("/v1/channels/{platform}/check")
    async def check(platform: str) -> api.ChannelChecked:
        """A live client's identity is the answer, so a Check pressed often never spends the platform's identify budget (Discord resets
        a token after 1,000 identifies a day). The adapter's failure is named by its kind, never its text."""
        known(platform)
        if (live := host.live(platform)) is not None:
            return api.ChannelChecked(platform=platform, identity=wire.identity_out(live))
        found_entry = opened(platform, await _vault(lender.get, platform))
        if found_entry is None:
            raise HTTPException(status_code=404, detail=f"{platform!r} is not enrolled")
        try:
            identity = await host.connect(*found_entry)
        except BadToken:
            title = found.title if (found := row_of(platform)) else platform
            raise HTTPException(status_code=400, detail=f"{title} refused this token. Copy it again and paste it here.") from None
        except Exception as exc:                                                    # noqa: BLE001 - the platform refused or is away
            raise HTTPException(status_code=502, detail=f"{platform} did not connect ({type(exc).__name__})") from None
        return api.ChannelChecked(platform=platform, identity=wire.identity_out(identity))

    @router.post("/v1/channels/{platform}/pair")
    async def pair(platform: str) -> api.ChannelPairing:
        """The code is in this answer alone; `GET /v1/channels` says only who answered it."""
        known(platform)
        try:
            return api.ChannelPairing(platform=platform, code=host.pair(platform), expires_s=round(PAIR_S))
        except LookupError:
            raise HTTPException(status_code=409, detail="the bot is not connected: press Check, then Pair") from None

    @router.get("/v1/channels/events")
    async def events(epoch: str = Query(default=""), after: int = Query(default=0, ge=0),
                     wait_s: float = Query(default=0.0, ge=0.0, le=MAX_WAIT_S)) -> api.ChannelEvents:
        """A cursor of another run of this process reads this run from its start."""
        return api.ChannelEvents(**wire.events_out(await host.events(Cursor(epoch, after), wait_s=wait_s)))

    @router.post("/v1/channels/do")
    async def do(body: Annotated[Any, Body()] = None) -> api.ChannelSent:
        try:
            op = wire.op_in(body)
        except wire.WireError as exc:
            raise HTTPException(status_code=400, detail=f"not an operation: {exc}") from None
        return api.ChannelSent(**wire.sent_out(await host.do(op)))

    app.include_router(router)


def serve() -> None:
    """On the hop socket alone; refuses to start when the hop table admits other callers than `CALLERS`."""
    if hops.hop_dir() is None:
        raise hops.HopError(f"{hops.HOP_DIR_ENV} is not set: the channels service answers its hop socket alone")
    admitted = set(hops.load().callers_of(CALLEE))
    if admitted != set(CALLERS):
        raise hops.HopError(f"the hop table admits {sorted(admitted)} to {CALLEE}; core/channels/service.py grants {sorted(CALLERS)}")
    watchdog.start(CALLEE, watchdog.hop_ok(CALLEE, "/healthz"))
    hops.run(create_app(), CALLEE, host="127.0.0.1", port=0, tcp=False, graceful_s=SHUTDOWN_GRACE_S)
