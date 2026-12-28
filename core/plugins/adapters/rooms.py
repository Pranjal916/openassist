"""The console's door to the rooms broker for an install: `core.sandbox.rooms`'s client behind `ports.Rooms`.

The console reaches the broker over the hop table's `console` to `rooms` row, and the broker's route grants say which routes it may
ask (`core/rooms/domain/grants.py`): the image routes and the start and stop of a room, not a call into one.
"""

from __future__ import annotations

import base64
import os
from typing import Any

from core.plugins.domain.image import Image
from core.rooms.domain.image import ImageError, parse
from core.plugins.ports import Held, Room, Started, Unavailable
from core.workload.spec import RoomSpec
from core.sandbox.rooms import URL_ENV, RoomsBroker, RoomsError

__all__ = ["ConsoleRooms"]


class ConsoleRooms:
    def __init__(self, client: RoomsBroker | None = None) -> None:
        self._client = client or RoomsBroker()

    def pull(self, image: Image) -> Held:
        try:
            reply = self._client.image(image.to_dict())
            bins = reply.get("bins", {})
            if not (isinstance(bins, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in bins.items())):
                raise Unavailable("the rooms broker's answer was not the shape of an image")
            return Held(dict(bins))
        except RoomsError as exc:
            raise Unavailable(str(exc)) from None
        except OSError:
            raise Unavailable("the rooms broker could not be reached") from None

    def progress(self, image: dict[str, Any]) -> dict[str, Any] | None:
        """The broker's tail for the request this image is (its `ImageRequest.id`), held to the shape the page reads; None for anything else."""
        try:
            reply = self._client.image_progress(parse(image).id)
        except (RoomsError, OSError, ImageError, ValueError, TypeError):
            return None
        tail, lines = reply.get("tail"), reply.get("lines")
        if not isinstance(tail, str) or not isinstance(lines, int):
            return None
        step = reply.get("step")
        return {"tail": tail[-16 * 1024:], "lines": lines, "bytes": int(reply.get("bytes") or 0) if isinstance(reply.get("bytes"), int) else 0,
                "percent": reply.get("percent") if isinstance(reply.get("percent"), int) else None,
                "step": step if isinstance(step, list) and len(step) == 2 and all(isinstance(n, int) for n in step) else None,
                "failed": reply.get("failed") is True}

    def package(self, url: str) -> bytes:
        try:
            reply = self._client.package(url)
            return base64.b64decode(reply["body"], validate=True)
        except RoomsError as exc:
            raise Unavailable(str(exc)) from None
        except OSError:
            raise Unavailable("the rooms broker could not be reached") from None
        except (KeyError, TypeError, ValueError):
            raise Unavailable("the rooms broker's answer was not the shape of a package") from None

    def start(self, spec: RoomSpec, ticket: str, trace: str) -> Started:
        try:
            reply = self._client.started(spec, ticket, trace)
            return Started(str(reply["room"]), str(reply["closure"]), tuple(reply["listed"]), str(reply["pin"]), str(reply.get("summary") or ""))
        except RoomsError as exc:
            raise Unavailable(str(exc)) from None
        except OSError:
            raise Unavailable("the rooms broker could not be reached") from None
        except (KeyError, TypeError):
            raise Unavailable("the rooms broker's answer was not the shape of a started room") from None

    def stop(self, room: str) -> None:
        try:
            self._client.stop(room)
        except RoomsError as exc:
            if exc.code == "no_such_room":                     # a room that ended on its own between the list and the stop is stopped
                return
            raise Unavailable(str(exc)) from None
        except OSError:
            raise Unavailable("the rooms broker could not be reached") from None

    def configured(self) -> bool:
        """Whether this stack names a broker: one that does not has no room to stop and no rest to lift."""
        return bool(os.environ.get(URL_ENV))

    def try_now(self, plugin: str) -> bool:
        """The owner's Try now (`RoomsBroker.try_now`): whether the plugin had failed starts counted, or a rest, to end."""
        try:
            return self._client.try_now(plugin)
        except RoomsError as exc:
            raise Unavailable(str(exc)) from None
        except OSError:
            raise Unavailable("the rooms broker could not be reached") from None

    def of(self, plugin: str) -> tuple[Room, ...]:
        try:
            listed = self._client.live()
            return tuple(Room(str(row["room"]), row.get("busy") is True) for row in listed if row.get("plugin") == plugin)
        except RoomsError as exc:
            raise Unavailable(str(exc)) from None
        except OSError:
            raise Unavailable("the rooms broker could not be reached") from None
        except (KeyError, TypeError, AttributeError):
            raise Unavailable("the rooms broker's list of rooms was not the shape of one") from None

    def drop_image(self, key: str) -> bool:
        try:
            reply = self._client.remove_image(key)
        except RoomsError as exc:
            if exc.status != 404:                       # an image the broker does not hold is already gone
                raise Unavailable(str(exc)) from None
            return True
        except OSError:
            raise Unavailable("the rooms broker could not be reached") from None
        return not (isinstance(reply, dict) and "kept" in reply)            # `{kept}`: an image this broker did not make, left for whoever did

    def held(self) -> frozenset[str]:
        try:
            listed = self._client.images()
            return frozenset(str(row["key"]) for row in listed)
        except RoomsError as exc:
            raise Unavailable(str(exc)) from None
        except OSError:
            raise Unavailable("the rooms broker could not be reached") from None
        except (KeyError, TypeError):
            raise Unavailable("the rooms broker's list of images was not the shape of one") from None
