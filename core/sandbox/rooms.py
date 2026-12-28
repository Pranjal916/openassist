"""The rooms broker's client (`core.rooms`), over the broker's hop socket.

The broker decides what a room may be (image, mounts, network, privilege); this module only calls its routes.
A start carries the sentinel's ticket, its trace and the spec core derived, which names no image; it answers
the room, the boot id call tickets bind to, and hostd's tool names. A call carries its own ticket. Not a
`Sandbox` driver: `bash` goes to the runner. The console also asks for an image (`image`), pulled or built.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any, NamedTuple

from core.workload.spec import RoomSpec

__all__ = ["Opened", "RoomsBroker", "RoomsError", "RoomsTransport", "URL_ENV"]

logger = logging.getLogger(__name__)

#: Where the broker is: in the stack the hop table's `rooms` (`core.util.hops`); elsewhere a plain URL.
URL_ENV = "OPENASSIST_ROOMS_URL"
DEFAULT_URL = "http://rooms"
#: Outlasts the engine and the bridge's minute to open a session; the broker's own deadlines end a start.
REQUEST_TIMEOUT_S = 120.0
#: A start answers after the bridge lists the tools (`START_GRACE_S`), after any pull or build; a caller that
#: gave up sooner would leave the broker finishing for no one.
START_TIMEOUT_S = 180.0
IMAGE_TIMEOUT_S = 900.0
#: A read the console draws a page from waits seconds: a broker that does not answer must not hold the page.
READ_TIMEOUT_S = 3.0
#: A folder list runs one or two one-shots on the engine (the look at the way, then the list), and a first one may pull the busybox.
FOLDERS_TIMEOUT_S = 45.0

#: `transport(method, path, body, headers)` -> (status, JSON object); `OSError` when unreachable; non-JSON is
#: `{}`.
RoomsTransport = Callable[[str, str, dict[str, Any] | None, dict[str, str]], tuple[int, dict[str, Any]]]


class RoomsError(RuntimeError):
    """The broker refused or failed. `code` is its own (`image_named`, `mounts_named`,
    `mount_reserved`, `no_such_room`, `engine`, ...); `msg` its words, which are the owner's to read; `status` the HTTP status."""

    def __init__(self, status: int, code: str, msg: str) -> None:
        super().__init__(f"{code}: {msg}")
        self.status, self.code, self.msg = status, code, msg


def _urllib(method: str, path: str, body: dict[str, Any] | None,
            headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(
        os.environ.get(URL_ENV, DEFAULT_URL) + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **headers})
    slow = {"/v1/rooms": START_TIMEOUT_S, "/v1/images": IMAGE_TIMEOUT_S}.get(path) if method == "POST" else None
    read = method == "GET" and (path.startswith(("/v1/plugins/", "/v1/egress", "/v1/images/progress/")) or path.partition("?")[0] in ("/healthz", "/v1/rooms"))
    quick = READ_TIMEOUT_S if read or (method == "DELETE" and path.startswith("/v1/plugins/")) else None      # Try now is a flag turned over, not a start
    listing = FOLDERS_TIMEOUT_S if method == "GET" and path.startswith("/v1/folders") else None
    try:
        with urllib.request.urlopen(request, timeout=slow or quick or listing or REQUEST_TIMEOUT_S) as reply:
            status, raw = reply.status, reply.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    try:
        decoded = json.loads(raw)
    except ValueError:
        return status, {}
    return status, decoded if isinstance(decoded, dict) else {}


class Opened(NamedTuple):
    """A started room: its id, the boot id a call's ticket is bound to, the tools hostd named for it, and whether its chat's earlier kept room had closed."""

    room: str
    boot_id: str
    tools: tuple[str, ...]
    renewed: bool = False


class RoomsBroker:
    def __init__(self, transport: RoomsTransport = _urllib) -> None:
        self._transport = transport

    def open(self, spec: RoomSpec, ticket: str, trace: str, *, chat: str = "", expect: str = "") -> Opened:
        """The room; `RoomsError` carries the broker's refusal. The broker takes no start without `spec`
        and the sentinel's `ticket` for turn `trace`; the request names no image (`as_request`): that is the
        broker's. `chat` joins the chat's kept room; `expect` is the one a resumed step was approved in."""
        reply = self.started(spec, ticket, trace, chat=chat, expect=expect)
        return Opened(str(reply["room"]), str(reply.get("boot_id", "")), tuple(str(t) for t in reply.get("tools", ())), reply.get("renewed") is True)

    def start(self, spec: RoomSpec, ticket: str, trace: str) -> str:
        """The new room's id, for a caller that has no call to make."""
        return self.open(spec, ticket, trace).room

    def started(self, spec: RoomSpec, ticket: str, trace: str, *, chat: str = "", expect: str = "") -> dict[str, Any]:
        """`open`, with the broker's whole answer: `room`, `boot_id`, `tools` (hostd's), what the server
        listed (`listed`, `pin`, `closure` = the image key) and `summary`, the plugin's own one line
        (untrusted)."""
        kept = {key: value for key, value in (("X-Room-Chat", chat), ("X-Room-Expect", expect)) if value}
        return self._call("POST", "/v1/rooms", spec.as_request(), {"X-Room-Ticket": ticket, "X-Room-Trace": trace, **kept})

    def call(self, room: str, tool: str, arguments: dict[str, Any], *, ns: str, ticket: str) -> dict[str, Any]:
        """`{result, stripped}`: the plugin's answer, struck of the room's secrets and filtered by the broker. `ticket` is the
        sentinel's for exactly this call in exactly this room, and `ns` the namespace its fingerprint was taken in."""
        return self._call("POST", f"/v1/rooms/{room}/call", {"tool": tool, "arguments": arguments, "ns": ns, "ticket": ticket})

    def image(self, request: dict[str, Any]) -> dict[str, Any]:
        """Have the broker pull (`oci`) or build (`pypi`, `npm`) an image, by `core.rooms.domain.image`'s request shape. The broker
        names it and holds it under its own tag; nothing here can name an image a start runs."""
        return self._call("POST", "/v1/images", request)

    def package(self, url: str) -> dict[str, Any]:
        """`{size, body}`: the tarball at `url` as base64, read by a room of the broker's own that reaches that host alone
        (`core.rooms.domain.fetch`). The broker checks no hash; the caller holds the owner's sha256."""
        return self._call("POST", "/v1/packages", {"url": url})

    def refusal(self, plugin: str) -> dict[str, Any] | None:
        """`{at, code, sentence}`: why the broker last refused a start of `plugin`, since its last successful one, or None. The console's
        read alone (`grants.py`); it waits seconds, not the minutes a start may."""
        found = self.starts(plugin).get("refusal")
        return found if isinstance(found, dict) else None

    def starts(self, plugin: str) -> dict[str, Any]:
        """What the broker says of how `plugin`'s starts stand: `refusal` (see `refusal`), and `rest` while its starts have failed three times in a row,
        `{since, until, failures, sentence}` with both times in epoch seconds. The one read the plugin's page makes."""
        return self._call("GET", f"/v1/plugins/{urllib.parse.quote(plugin, safe='')}/refusal", None)

    def try_now(self, plugin: str) -> bool:
        """The owner's Try now: the broker begins counting `plugin`'s failed starts again, so a rest ends and the next start is tried. Whether there was
        a count or a rest to end. The console's alone (`grants.py`)."""
        return self._call("DELETE", f"/v1/plugins/{urllib.parse.quote(plugin, safe='')}/rest", None).get("lifted") is True

    def egress(self, trace: str | None = None, *, since_ms: int | None = None) -> dict[str, Any]:
        """`{rooms, rows, truncated}`: what crossed the smokescreens of the plugin rooms turn `trace` started,
        or (exactly one of the two) of every room up `since_ms`. At most 500 rows, newest kept, each with its
        call. A `gap` means some was not seen. The console's read alone (`grants.py`); it waits seconds."""
        query = urllib.parse.urlencode({key: value for key, value in (("trace", trace), ("since_ms", since_ms)) if value is not None})
        return self._call("GET", f"/v1/egress?{query}", None)

    def folders(self, path: str = "") -> dict[str, Any]:
        """`{path, root, folders, truncated}`: the names of the folders in `path` (the start of the picker for none) that a plugin may be given.
        The console's read alone (`grants.py`); `RoomsError` 403 carries the mount rule's code and sentence for a folder it may not."""
        return self._call("GET", "/v1/folders" + (f"?{urllib.parse.urlencode({'path': path})}" if path else ""), None)

    def runtimes(self) -> tuple[str, ...]:
        """The runtimes a room may ask for here: those the engine lists that the spec's vocabulary names (`/healthz`)."""
        listed = self._call("GET", "/healthz", None).get("runtimes")
        if not isinstance(listed, list):
            raise RoomsError(502, "bad_health", "the broker's health answer lists no runtimes")
        return tuple(str(name) for name in listed)

    def images(self) -> list[dict[str, Any]]:
        """`[{key, image, id, arch}]`: the images the broker holds under its own tag. The console's read alone (`grants.py`)."""
        return list(self._call("GET", "/v1/images", None)["images"])

    def image_progress(self, request_id: str) -> dict[str, Any]:
        """What a pull or build of the request with this id has streamed so far (`core/rooms/domain/progress.py`). The console's read alone.
        `RoomsError` 404 `no_such_request` for one the broker has not seen since it started."""
        return self._call("GET", f"/v1/images/progress/{urllib.parse.quote(request_id, safe='')}", None)

    def remove_image(self, key: str) -> dict[str, Any]:
        """Remove an image the broker holds, by its key. `RoomsError` 404 `no_such_image` for one it does not."""
        return self._call("DELETE", f"/v1/images/{key}", None)

    def state(self, room: str) -> dict[str, Any]:
        return self._call("GET", f"/v1/rooms/{room}", None)

    def stop(self, room: str) -> int | None:
        """The room's exit code, None when the engine did not know it."""
        return self._call("DELETE", f"/v1/rooms/{room}", None).get("exit")

    def live(self, *, stats: bool = True) -> list[dict[str, Any]]:
        """The live rooms; `stats=False` has the broker take no memory sample, and each `memory_bytes` is null."""
        return list(self._call("GET", "/v1/rooms" if stats else "/v1/rooms?stats=0", None)["rooms"])

    def stop_chat(self, chat: str) -> None:
        """Stop the rooms kept for `chat`, whose chat was deleted; a broker that cannot be asked leaves them to its idle sweep."""
        try:
            for room in self.live(stats=False):
                if room.get("chat") == chat:
                    self.stop(str(room["room"]))
        except (RoomsError, OSError, KeyError) as exc:
            logger.warning("the rooms kept for a deleted chat were not all stopped (%s); the broker's sweep ends them", type(exc).__name__)

    def _call(self, method: str, path: str, body: dict[str, Any] | None,
              headers: dict[str, str] | None = None) -> dict[str, Any]:
        status, reply = self._transport(method, path, body, headers or {})
        if status // 100 != 2:
            error = reply.get("error") if isinstance(reply.get("error"), dict) else {}
            raise RoomsError(status, str(error.get("code") or "unavailable"),
                             str(error.get("msg") or f"the broker answered HTTP {status}"))
        return reply
