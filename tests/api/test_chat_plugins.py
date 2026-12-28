"""`GET /chat-plugins` says which plugins a chat in a space sees, by the rule a chat's run is offered by."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse
from tests.doubles import fresh_db
from tests.plugins.store_room import world  # noqa: F401  (the fixture)

TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def client(world, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    SqliteSpaces(lambda: migrations.connect(path)).save(
        parse({"name": "money", "title": "Finance", "icon": "folder", "memory": {"area": "money"}, "plugins": ["checked:widgets"]}), "checked:money")
    world.install()                                    # widgets: the Finance space's
    world.write("gazette")                             # no space's: every chat's
    return TestClient(create_app(path))


def test_a_chat_sees_its_spaces_plugins_and_every_chats_and_the_switch_sets_one_for_every_chat(client):
    plain = client.get("/api/v1/chat-plugins", headers=AUTH).json()
    assert plain["space"] is None and [row["name"] for row in plain["here"]] == ["gazette"]
    assert plain["away"] == [{"name": "widgets", "title": "Widgets", "spaces": ["Finance"]}]

    money = client.get("/api/v1/chat-plugins?space=money", headers=AUTH).json()
    assert money["title"] == "Finance" and money["away"] == []
    assert {row["name"]: (row["own"], row["every_chat"]) for row in money["here"]} == {"gazette": (False, True), "widgets": (True, False)}

    assert client.put("/api/v1/chat-plugins/widgets", json={"every_chat": True}, headers=AUTH).json() == {"name": "widgets", "every_chat": True}
    assert [row["name"] for row in client.get("/api/v1/chat-plugins", headers=AUTH).json()["here"]] == ["gazette", "widgets"]
    assert client.put("/api/v1/chat-plugins/widgets", json={"every_chat": "yes"}, headers=AUTH).status_code == 400
    assert client.put("/api/v1/chat-plugins/nothing", json={"every_chat": True}, headers=AUTH).status_code == 404
