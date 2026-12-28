"""`GET /api/v1/folders`: the owner's folder picker reads the names of the folders in one host directory."""

from __future__ import annotations

import importlib
import threading
import time

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.plugins.adapters.folders import BrokerFolders
from core.sandbox.rooms import RoomsBroker
from tests.doubles import fresh_db

folder_routes = importlib.import_module("core.api.v1.plugins_folders")
TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SENTENCE = "'/etc' is at or under /etc, which the kernel or the system keeps and no room is given"


class Broker:
    """What the rooms broker answers, as (status, body), and the paths the console asked for."""

    def __init__(self) -> None:
        self.says: tuple[int, dict] = (200, {"path": "/home", "root": "/home", "folders": ["alice", "bob"], "truncated": False, "pickable": False, "home": False})
        self.asked: list[str] = []
        self.down = False
        #: Runs while a request is with the broker, for a test that holds it there.
        self.meanwhile = None

    def __call__(self, method, path, body, headers):
        if self.down:
            raise OSError("no route to the broker")
        self.asked.append(f"{method} {path}")
        if self.meanwhile:
            self.meanwhile()
        return self.says


@pytest.fixture
def broker(monkeypatch) -> Broker:
    stand_in = Broker()
    monkeypatch.setattr(folder_routes, "BrokerFolders", lambda: BrokerFolders(RoomsBroker(stand_in)))
    return stand_in


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update(AUTH)
    return client


def test_the_owner_reads_the_names_the_broker_listed_and_nothing_else(api, broker):
    found = api.get("/api/v1/folders")
    assert found.status_code == 200
    assert found.json() == {"path": "/home", "root": "/home", "folders": ["alice", "bob"], "truncated": False, "pickable": False, "home": False}
    assert broker.asked == ["GET /v1/folders"], "no path is the picker's start"


def test_the_path_asked_for_reaches_the_broker_whole_and_encoded(api, broker):
    api.get("/api/v1/folders", params={"path": "/home/me/My Docs/a&b"})
    assert broker.asked == ["GET /v1/folders?path=%2Fhome%2Fme%2FMy+Docs%2Fa%26b"]


def test_a_directory_the_broker_refuses_is_a_400_with_its_code_and_sentence(api, broker):
    broker.says = (403, {"error": {"code": "mount_system", "msg": SENTENCE}})
    refused = api.get("/api/v1/folders", params={"path": "/etc"})
    assert refused.status_code == 400
    assert refused.json()["error"] == "mount_system" and refused.json()["detail"] == SENTENCE


@pytest.mark.parametrize("says", [(502, {"error": {"code": "engine", "msg": "the engine did not answer"}}), (500, {}), (200, {}),
                                  (200, {"path": "/home", "root": "/home", "folders": "alice", "truncated": False, "pickable": False, "home": False}),
                                  (200, {"path": "/home", "root": "/home", "folders": ["a", 1], "truncated": False, "pickable": False, "home": False}),
                                  (200, {"path": "/home", "root": "/home", "folders": ["a"], "truncated": False, "pickable": False}),
                                  (200, {"path": "/home", "root": "/home", "folders": ["a"], "truncated": False, "pickable": "yes", "home": False}),
                                  (403, {"error": {"code": "caller_not_granted", "msg": "console is not granted /v1/folders"}}),
                                  (403, {"error": {"code": "own_has_mounts", "msg": "a room of the broker's own mounts nothing"}})])
def test_a_broker_that_fails_or_answers_in_another_shape_is_a_502_and_never_an_empty_list(api, broker, says):
    broker.says = says
    gone = api.get("/api/v1/folders")
    assert gone.status_code == 502 and gone.json()["error"] == "folders_unavailable"


def test_a_403_that_is_not_a_folder_rule_is_never_shown_as_the_owners_folder_being_refused(api, broker):
    """`caller_not_granted` is the grants and the hop table disagreeing: a configuration fault, which is a 502 and not a sentence about a folder."""
    broker.says = (403, {"error": {"code": "caller_not_granted", "msg": "console is not granted /v1/folders"}})
    gone = api.get("/api/v1/folders")
    assert gone.status_code == 502 and gone.json()["error"] == "folders_unavailable"


def test_two_lists_at_once_are_one_after_the_other_never_two_in_flight(api, broker):
    """Each list costs the broker up to two one-shots on the engine, so the console holds one in flight and a second waits for it."""
    inside, most, gate = [0], [0], threading.Lock()

    def slow():
        with gate:
            inside[0] += 1
            most[0] = max(most[0], inside[0])
        time.sleep(0.1)
        with gate:
            inside[0] -= 1

    broker.meanwhile = slow
    answers: list[int] = []
    threads = [threading.Thread(target=lambda: answers.append(api.get("/api/v1/folders").status_code)) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert answers == [200] * 4 and most[0] == 1


def test_a_broker_that_cannot_be_reached_is_a_502(api, broker):
    broker.down = True
    assert api.get("/api/v1/folders").status_code == 502


@pytest.mark.parametrize("bearer", ["", "Bearer the-agents-cell-token-not-a-real-secret"])
def test_only_the_owner_reads_it(api, broker, bearer):
    """The suite hands every client the owner's bearer by default; these two are the anonymous caller and the agent's cell token."""
    anyone = TestClient(api.app)
    anyone.headers["Authorization"] = bearer
    assert anyone.get("/api/v1/folders").status_code == 401
    assert broker.asked == []


def test_a_list_that_waits_longer_than_the_wait_is_a_503_and_not_a_hung_request(api, broker, monkeypatch):
    """A broker that never answers holds the one slot; the next list says the picker is busy and gives up, so the console is not held by it."""
    from core.api.v1 import plugins_folders

    monkeypatch.setattr(plugins_folders, "WAIT_S", 0.05)
    with plugins_folders._ONE:
        busy = api.get("/api/v1/folders")
    assert busy.status_code == 503 and busy.json()["error"] == "folders_busy"
    assert api.get("/api/v1/folders").status_code == 200


def check(api, path):
    return api.get("/api/v1/folders/check", params={"path": path})


def test_the_check_says_yes_for_a_folder_the_broker_lists_and_no_for_the_ones_the_console_can_tell_by_their_spelling(api, broker):
    broker.says = (200, {"path": "/srv/docs", "root": "/home", "folders": [], "truncated": False, "pickable": True, "home": False})
    assert check(api, "/srv/docs").json() == {"ok": True, "says": "", "code": "", "looked": True, "path": "/srv/docs"}
    asked = len(broker.asked)
    for path, code in (("relative/dir", "not_full"), ("/etc", "system_folder"), ("/usr/share", "system_folder"), ("/", "whole_disk"), ("/home/alice", "home_folder"), ("", "empty")):
        got = check(api, path)
        assert got.status_code == 200 and got.json()["ok"] is False and got.json()["code"] == code and got.json()["looked"] is False, (path, got.text)
        assert got.json()["says"], "every no is a sentence"
    assert len(broker.asked) == asked, "a path the console refuses never costs the broker a one-shot"


def test_the_check_names_a_folder_that_is_not_there_and_a_folder_the_broker_refuses(api, broker):
    broker.says = (403, {"error": {"code": "mount_unreadable", "msg": "'/srv/gone' could not be read, so no folder of it is offered"}})
    assert check(api, "/srv/gone").json()["code"] == "not_found"
    broker.says = (403, {"error": {"code": "mount_home_private", "msg": SENTENCE}})
    got = check(api, "/home/alice/.ssh").json()
    assert (got["ok"], got["code"], got["says"]) == (False, "mount_home_private", SENTENCE)


def test_a_broker_that_cannot_be_asked_does_not_turn_the_check_into_a_no(api, broker):
    broker.down = True
    got = check(api, "/srv/docs")
    assert got.status_code == 200 and got.json()["ok"] is True and got.json()["looked"] is False and got.json()["code"] == "unchecked"


def test_the_check_is_the_owners_and_the_agent_holds_no_key_to_it(api, broker):
    assert TestClient(api.app).get("/api/v1/folders/check", params={"path": "/srv/docs"}, headers={"Authorization": ""}).status_code == 401
