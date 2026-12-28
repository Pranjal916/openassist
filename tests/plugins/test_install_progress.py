"""The install page's log."""

from __future__ import annotations

from core.plugins.adapters.rooms import ConsoleRooms
from core.rooms.domain.image import parse
from core.sandbox.rooms import RoomsBroker

NPM = {"kind": "npm", "ref": "@acme/widgets-mcp@1.2.3"}


def _rooms(status: int, reply: dict, asked: list[str]) -> ConsoleRooms:
    def transport(method, path, body, headers):
        asked.append(f"{method} {path}")
        return status, reply
    return ConsoleRooms(RoomsBroker(transport))


def test_the_console_reads_its_requests_tail_by_the_requests_id():
    asked: list[str] = []
    said = {"tail": "Step 4/7 : RUN npm ci\nadded 212 packages", "lines": 9, "bytes": 0, "percent": None, "step": [4, 7], "done": False, "failed": False}
    got = _rooms(200, said, asked).progress(NPM)
    assert asked == [f"GET /v1/images/progress/{parse(NPM).id}"]
    assert got == {"tail": said["tail"], "lines": 9, "bytes": 0, "percent": None, "step": [4, 7], "failed": False}


def test_anything_the_poll_cannot_read_is_no_progress():
    assert _rooms(404, {"error": {"code": "no_such_request", "msg": "x"}}, []).progress(NPM) is None
    assert _rooms(200, {"tail": 3}, []).progress(NPM) is None
    assert _rooms(200, {}, []).progress({"kind": "nonsense"}) is None


def test_a_tail_is_cut_to_the_page_and_a_step_that_is_not_two_numbers_is_none():
    got = _rooms(200, {"tail": "x" * 40_000, "lines": 1, "step": ["a", 1], "percent": "50"}, []).progress(NPM)
    assert len(got["tail"]) == 16 * 1024 and got["step"] is None and got["percent"] is None
