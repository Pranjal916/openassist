"""`GET /api/v1/folders?path=`: the names of the folders in one host directory, for the owner's folder picker on the install card and a plugin's page.

The owner's read, behind the bearer like the rest. The console holds none of the host's folders and no rule about which a plugin may be given: the
rooms broker lists the directory on the engine and offers only folders it would give (`core/rooms/app/browse.py`), so the answer is names and never
a path outside that rule, a file or a folder's contents. No `path` is the picker's start (the owner's home, or `/home` where the engine names none). A
directory the broker refuses is a 400 with its code and sentence; a broker that cannot be asked (or that refuses the console for a reason that is not a
folder's, a grant that disagrees with the hop table) is a 502.

`GET /api/v1/folders/check?path=` is the owner's check of one typed path before a save (`core/plugins/app/foldercheck.py`): `{ok, says, code, looked, path}`, a 200 whether the answer
is yes or no, so a field can say it under itself. A path the console can refuse by its spelling (not a full path, the disk, a place the system keeps, a whole home) costs no broker
call; one that passes is listed through the same broker as the picker, so it takes the same one-at-a-time wait. A broker that cannot be asked is `ok` with `looked` false: it is no
refusal, and the plugin's start judges every folder again. The add and the save routes refuse by the same spelling rules (`postures`), and the add route asks the broker too (`plugins_slot`).

One list at a time: each costs the broker up to two one-shots on the engine, so a second waits for the first (`_ONE`, at most `WAIT_S`, then a 503 `folders_busy`)
and the console never has more than one in flight. No CSRF header is added, since a GET is no write and the answer is for the owner's eyes: the session cookie is `SameSite=Strict`
(`core/api/v1/account.py`), so a request another site causes carries no credential and is a 401, and a bearer cannot be put on one cross-origin.
"""

from __future__ import annotations

import threading

from fastapi import HTTPException, Query

from core.api.v1._base import guarded
from core.plugins.adapters.folders import BrokerFolders
from core.plugins.app import foldercheck
from core.plugins.ports import FolderList, FolderRefused, Unavailable

__all__ = ["check_folder", "list_folders"]

_ONE = threading.Lock()
#: How long a list waits for the one in flight; the broker's own one-shots end sooner, so a longer wait means a broker that is not answering.
WAIT_S = 60.0


@guarded.get("/folders")
def list_folders(path: str = Query("", max_length=4096)) -> dict:
    if not _ONE.acquire(timeout=WAIT_S):
        raise HTTPException(503, {"error": "folders_busy", "detail": "Another folder list is still running; try again in a moment."})
    try:
        found = BrokerFolders().list(path)
    except FolderRefused as exc:
        raise HTTPException(400, {"error": exc.code, "detail": str(exc)}) from None
    except Unavailable as exc:
        raise HTTPException(502, {"error": "folders_unavailable", "detail": str(exc)}) from None
    finally:
        _ONE.release()
    return {"path": found.path, "root": found.root, "folders": list(found.folders), "truncated": found.truncated, "pickable": found.pickable,
            "home": found.home}


def _listed_alone(path: str) -> FolderList:
    """The broker's list of `path` under the one-in-flight rule of `list_folders`: a second check waits for the first, and a wait that runs out is `Unavailable`, which
    `foldercheck.check` reads as "could not look", never as a no."""
    if not _ONE.acquire(timeout=WAIT_S):
        raise Unavailable("another folder list is still running")
    try:
        return BrokerFolders().list(path)
    finally:
        _ONE.release()


@guarded.get("/folders/check")
def check_folder(path: str = Query("", max_length=4096)) -> dict:
    """May a plugin be given this folder? `{ok, says, code, looked, path}`; `says` is a plain sentence when it is not (or could not be looked at)."""
    verdict = foldercheck.check(path, _listed_alone)
    return {"ok": verdict.ok, "says": verdict.says, "code": verdict.code, "looked": verdict.looked, "path": foldercheck.spelling(path)[0]}
