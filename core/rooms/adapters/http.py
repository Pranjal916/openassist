"""The broker's API, served only on the hop socket; the hop gate already refused unlisted uids, so handlers never ask who calls.

  POST   /v1/rooms        a RoomSpec, `X-Room-Ticket`, `X-Room-Trace` (`X-Room-Chat`, `X-Room-Expect`: `app/kept.py`) -> 201 {room, boot_id, tools, listed, pin, closure, summary, renewed}
  POST   /v1/rooms/{id}/call  {tool, arguments, ns, ticket} -> {result, stripped}: secrets struck, codes and sign-in links removed
  GET    /v1/rooms        live rooms, each with its plugin, `busy`, the `chat` it is kept for and its `memory_bytes` (`?stats=0`: null, no engine sample)
  GET    /v1/rooms/{id}   one room's record and the engine's word on it
  DELETE /v1/rooms/{id}   stop and remove -> {room, exit}
  POST   /v1/images       an image request -> 201 {kind, image, id, arch, digest | tree, lock, scripts_skipped?, bins?}
  POST   /v1/packages     {url} -> {size, body}: a package tarball (base64, at most 256 KiB) read by a one-shot room
  GET    /v1/images       the images the broker holds, by its tag
  GET    /v1/images/progress/{request}  a pull or build's streamed progress
  DELETE /v1/images/{key} -> {removed}, or {kept} for one this broker did not make
  GET    /v1/plugins/{plugin}/refusal  why its last start was refused, and `rest` while it rests; DELETE .../rest is Try now, the console's alone (`app/rests.py`)
  GET    /v1/folders?path=  the folders a plugin may be given (`app/browse.py`); a refused one is 403 with its code
  GET    /v1/egress?trace=  (or `?since_ms=`) what crossed the rooms' smokescreens, at most 500 rows
  GET    /healthz         the listener, the engine socket, and the runtimes a room may ask for

Which caller may reach which route is `core/rooms/domain/grants.py` (else 403 `caller_not_granted`). Errors are
`{"error": {"code", "msg"}}`: 403 refusals, 400 malformed, 502 engine/vault/bridge, 504 call deadline, 503 no room
left, 404 unknown.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from types import MappingProxyType
from typing import Annotated, Any

from fastapi import Body, Depends, FastAPI, Header, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from core.workload.spec import NAME, Refused, RoomSpecError
from core.rooms.app.broker import Answer, Broker, Listing, NoSuchRoomError, Unavailable
from core.rooms.app.fetch import Packages
from core.rooms.app.images import Images, Made, NoSuchImageError
from core.rooms.app.rests import Rest
from core.rooms.domain.crossing import Crossing, Crossings, outlived
from core.rooms.domain.fetch import FetchError
from core.rooms.domain.grants import Grants
from core.rooms.domain.image import KEY, ImageError, reference
from core.rooms.domain.record import Refusal, RoomRecord
from core.rooms.ports import EngineError, SecretsUnavailable

__all__ = ["create_app", "shown"]

ROOM_ID = r"^[0-9a-f]{16}$"
IMAGE_KEY = "^" + KEY.pattern + "$"
PLUGIN_NAME = "^" + NAME + "$"
#: Where a bridge failure sits among the statuses; any other is a plugin that failed.
UNAVAILABLE = MappingProxyType({"busy": 503, "deadline": 504})
#: Threads `/healthz` pings the engine on, so the watchdog's probe never waits behind slow calls and restarts the broker.
PROBE_THREADS = 2


class CallBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str = Field(min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)
    ns: str = Field(default="", max_length=128)
    ticket: str = Field(min_length=1, max_length=2048)


class NotGrantedError(Exception):
    """The hop-named caller is not one the route answers."""


def _error(status: int, code: str, msg: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "msg": msg}}, status_code=status)


def _public(record: RoomRecord, state: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "room": record.room, "plugin": record.plugin, "digest": record.digest, "image": record.image,
        "mounts": list(record.mounts), "network": record.network, "started": record.started,
        "stopped": record.stopped, "exit": record.exit_code,
        "secrets": list(record.secrets), "runtime": record.runtime,
        # What the room could reach and the turn whose ticket bought it: the Overview draws a room's egress and ties it to a run.
        "hosts": list(record.hosts), "trace": record.trace}
    return out if state is None else {**out, "state": state}


def _started(broker: Broker, room: str) -> dict[str, Any]:
    closure, listed, pin, summary = broker.listed(room)
    return {"room": room, "boot_id": broker.boot_id(room), "tools": list(broker.offered(room)), "listed": listed, "pin": pin, "closure": closure, "summary": summary,
            "renewed": broker.kept_for(room)[1]}


def _answered(answer: Answer) -> dict[str, Any]:
    return {"result": answer.result, "stripped": answer.stripped}


def _stopped(record: RoomRecord) -> dict[str, Any]:
    return {"room": record.room, "exit": record.exit_code}


def _refused(refusal: Refusal | None, rest: Rest | None = None) -> dict[str, Any]:
    """`{refusal}`, and `rest` too while the plugin rests: when it began and the epoch second it ends, as whole seconds."""
    out: dict[str, Any] = {"refusal": None if refusal is None else {"at": refusal.at, "code": refusal.code, "sentence": refusal.sentence}}
    if rest is not None:
        out["rest"] = {"since": math.floor(rest.since), "until": math.ceil(rest.until), "failures": rest.failures, "sentence": rest.said}
    return out


def _listed(listing: Listing) -> dict[str, Any]:
    return {"path": listing.path, "root": listing.root, "folders": list(listing.folders), "truncated": listing.truncated, "pickable": listing.pickable,
            "home": listing.home}


def _row(row: Crossing) -> dict[str, Any]:
    return {"room": row.room, "conn": row.conn, "kind": row.kind, "host": row.host, "allowed": row.allow, "reason": row.reason, "opened_ms": row.opened_ms,
            "closed_ms": row.closed_ms, "bytes_in": row.bytes_in, "bytes_out": row.bytes_out, "error": row.error,
            "call": None if row.call is None else asdict(row.call), "outlived_call": outlived(row.call, row.closed_ms),
            "between_calls": row.call is None and row.kind == "conn"}


def shown(found: Crossings) -> dict[str, Any]:
    """What `GET /v1/egress` answers: the one shape the console and the journey read (`allowed`, not the dataclass's `allow`)."""
    return {"rooms": [asdict(room) for room in found.rooms], "rows": [_row(row) for row in found.rows], "truncated": found.truncated}


def _made(made: Made) -> dict[str, Any]:
    return {key: value for key, value in asdict(made).items() if value}


def _removed(images: Images, key: str) -> dict[str, str]:
    """`{removed}`, or `{kept}` for an image this broker did not make, which another install on the engine may run."""
    return {"removed": key} if images.remove(key) else {"kept": key}


def _gate(grants: Grants) -> Callable[[Request], Any]:
    """The caller is the hop gate's name for the connection, checked first; `async` so it takes no server thread."""

    async def gate(request: Request) -> None:
        caller, route = request.client.host if request.client else "", request.scope["route"].path
        if not grants.allows(caller, route):
            raise NotGrantedError(f"{caller or 'an unnamed peer'} is not granted {route}")

    return gate


def _guard(call: Callable[[], Any]) -> Any:
    """The route's answer, or the error its failure maps to."""
    try:
        return call()
    except RoomSpecError as exc:
        return _error(400, "bad_spec", str(exc))
    except ImageError as exc:
        return _error(400, "bad_image", str(exc))
    except FetchError as exc:
        return _error(400, "bad_fetch", str(exc))
    except Refused as exc:
        return _error(403, exc.code, str(exc))
    except NoSuchRoomError:
        return _error(404, "no_such_room", "no live room has this id")
    except NoSuchImageError:
        return _error(404, "no_such_image", "the broker holds no image under this key")
    except Unavailable as exc:
        return _error(UNAVAILABLE.get(exc.code, 502), exc.code, str(exc))
    except EngineError as exc:
        return _error(502, "engine", str(exc))
    except SecretsUnavailable as exc:
        return _error(502, "secrets", str(exc))


def create_app(broker: Broker, images: Images, grants: Grants, packages: Packages | None = None) -> FastAPI:
    probes = ThreadPoolExecutor(max_workers=PROBE_THREADS, thread_name_prefix="rooms-healthz")

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            probes.shutdown(wait=False, cancel_futures=True)         # a pool nobody shuts down is joined at interpreter exit, and a hung engine ping holds the process

    app = FastAPI(title="rooms", docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(_gate(grants))], lifespan=lifespan)

    @app.exception_handler(NotGrantedError)
    def not_granted(_request: Request, exc: NotGrantedError) -> JSONResponse:
        return _error(403, "caller_not_granted", str(exc))

    @app.exception_handler(RequestValidationError)
    def unreadable(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return _error(400, "bad_request", "not a shape this route reads")

    @app.post("/v1/rooms", status_code=201, response_model=None)
    def start(body: Annotated[dict[str, Any], Body()], x_room_ticket: Annotated[str | None, Header()] = None,
              x_room_trace: Annotated[str | None, Header()] = None, x_room_chat: Annotated[str, Header(max_length=128)] = "",
              x_room_expect: Annotated[str, Header(max_length=16)] = "") -> Any:
        return _guard(lambda: _started(broker, broker.start(body, x_room_ticket or "", x_room_trace or "", chat=x_room_chat, expect=x_room_expect)))

    @app.post("/v1/rooms/{room}/call", response_model=None)
    def call(room: Annotated[str, Path(pattern=ROOM_ID)], body: CallBody) -> Any:
        return _guard(lambda: _answered(broker.call(room, body.tool, body.arguments, body.ns, body.ticket)))

    @app.get("/v1/rooms")
    def live(stats: Annotated[int, Query(ge=0, le=1)] = 1) -> dict[str, Any]:
        """`?stats=0` is the lean list a chat's kept-room chip polls: each room's memory is a docker stats sample, so it is not taken and reads null."""
        return {"rooms": [{**_public(record), "busy": broker.busy(record.room), "memory_bytes": broker.memory(record.room) if stats else None,
                           "chat": broker.kept_for(record.room)[0]} for record in broker.live()]}

    @app.get("/v1/rooms/{room}", response_model=None)
    def get(room: Annotated[str, Path(pattern=ROOM_ID)]) -> Any:
        return _guard(lambda: _public(*broker.get(room)))

    @app.delete("/v1/rooms/{room}", response_model=None)
    def stop(room: Annotated[str, Path(pattern=ROOM_ID)]) -> Any:
        return _guard(lambda: _stopped(broker.stop(room)))

    _health(app, broker, probes)
    _console_reads(app, broker)
    _image_routes(app, images)
    _package_routes(app, packages)
    return app


def _health(app: FastAPI, broker: Broker, probes: ThreadPoolExecutor) -> None:
    """`GET /healthz`: answered on `probes`' threads and not the server's 40, so calls held in the pool cannot starve the watchdog's probe (`PROBE_THREADS`)."""

    def ping() -> dict[str, Any]:
        return {"ok": True, "engine": broker.engine_reachable(), "runtimes": list(broker.runtimes())}

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return await asyncio.get_running_loop().run_in_executor(probes, ping)


def _console_reads(app: FastAPI, broker: Broker) -> None:
    """What only the console reads or does for the owner's pages: refusals and rests, folders and egress."""

    @app.get("/v1/plugins/{plugin}/refusal")
    def refusal(plugin: Annotated[str, Path(pattern=PLUGIN_NAME)]) -> dict[str, Any]:
        return _refused(broker.last_refusal(plugin), broker.rest_of(plugin))

    @app.delete("/v1/plugins/{plugin}/rest")
    def try_now(plugin: Annotated[str, Path(pattern=PLUGIN_NAME)]) -> dict[str, Any]:
        """The owner's Try now. A route of its own and not the room stop's (`DELETE /v1/rooms/{room}`, which the agent may call), so no hop but the console's reaches it."""
        return {"lifted": broker.try_now(plugin)}

    @app.get("/v1/egress", response_model=None)
    def egress(trace: Annotated[str | None, Query(min_length=1, max_length=128)] = None, since_ms: Annotated[int | None, Query(ge=0)] = None) -> Any:
        if (trace is None) == (since_ms is None):
            return _error(400, "bad_request", "ask for one trace or for what crossed since a time, not both and not neither")
        return shown(broker.egress(trace, since_ms=since_ms))

    @app.get("/v1/folders", response_model=None)
    def folders(path: Annotated[str, Query(max_length=4096)] = "") -> Any:
        return _guard(lambda: _listed(broker.folders(path)))


def _package_routes(app: FastAPI, packages: Packages | None) -> None:
    @app.post("/v1/packages", response_model=None)
    def package(body: Annotated[dict[str, Any], Body()]) -> Any:
        if packages is None:
            return _error(503, "no_fetch", "this broker was started without the package fetch")
        return _guard(lambda: dict(zip(("size", "body"), packages.fetch(body), strict=True)))


def _image_routes(app: FastAPI, images: Images) -> None:
    @app.post("/v1/images", status_code=201, response_model=None)
    def make(body: Annotated[dict[str, Any], Body()]) -> Any:
        return _guard(lambda: _made(images.create(body)))

    @app.get("/v1/images", response_model=None)
    def held() -> Any:
        return _guard(lambda: {"images": [{"key": b.key, "image": reference(b.key), "id": b.id, "arch": b.arch}
                                          for b in images.held()]})

    @app.get("/v1/images/progress/{request}", response_model=None)
    def progress(request: Annotated[str, Path(pattern=IMAGE_KEY)]) -> Any:
        """What an image request has done so far (`domain/progress.py`): the console's poll, for the install page. 404 for one not seen."""
        found = images.progress(request)
        return found if found is not None else _error(404, "no_such_request", "this broker has not pulled or built that request since it started")

    @app.delete("/v1/images/{key}", response_model=None)
    def remove(key: Annotated[str, Path(pattern=IMAGE_KEY)]) -> Any:
        return _guard(lambda: _removed(images, key))
