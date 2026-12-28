"""The console's read of the rooms broker for the folder picker: the names of the folders in one host directory (`core.sandbox.rooms`'s `folders`
behind `ports.Folders`). The console holds no host folder and no rule about which a plugin may be given (that is the broker's, `core/rooms/app/browse.py`),
so a directory the broker refuses is its sentence, and a broker that is down or answers in another shape is `Unavailable`, never an empty list."""

from __future__ import annotations

from core.plugins.ports import FolderList, FolderRefused, Unavailable
from core.sandbox.rooms import RoomsBroker, RoomsError

__all__ = ["BrokerFolders"]

#: What the broker answers when the owner asked for a directory no plugin may be given: a 403 with a mount rule's code (`mount_*`, a look it could
#: not make among them). Any other 403 (`caller_not_granted`: the grants and the hop table disagree) is not the owner's folder and is `Unavailable`.
REFUSED = 403
RULE = "mount_"
DOWN = "the rooms broker could not be reached"


class BrokerFolders:
    def __init__(self, client: RoomsBroker | None = None) -> None:
        self._client = client or RoomsBroker()

    def list(self, path: str) -> FolderList:
        try:
            reply = self._client.folders(path)
        except RoomsError as exc:
            if exc.status == REFUSED and exc.code.startswith(RULE):
                raise FolderRefused(exc.code, exc.msg) from None
            raise Unavailable(str(exc)) from None
        except OSError:
            raise Unavailable(DOWN) from None
        where, root, names = reply.get("path"), reply.get("root"), reply.get("folders")
        flags = [reply.get(key) for key in ("truncated", "pickable", "home")]
        if not (isinstance(where, str) and isinstance(root, str) and all(isinstance(flag, bool) for flag in flags)
                and isinstance(names, list) and all(isinstance(name, str) for name in names)):
            raise Unavailable("the rooms broker's list of folders was not the shape of one")
        return FolderList(where, root, tuple(names), flags[0], flags[1], flags[2])
