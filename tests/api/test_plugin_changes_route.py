"""`GET /plugin-changes`: what the owner changed on any plugin, newest first, for Activity."""

from __future__ import annotations

import sqlite3

import pytest

from tests.doubles import fresh_db

URL = "/api/v1/plugin-changes"


@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    return client, db


def seed(db, rows):
    conn = sqlite3.connect(db)
    with conn:
        conn.executemany("INSERT INTO plugin_changes (plugin, at, says) VALUES (?, ?, ?)", rows)
    conn.close()


def test_it_lists_every_plugins_changes_newest_first(api):
    client, db = api
    seed(db, [("github", 100, "Raised the tier to high"), ("proxmox", 200, "Widened a folder"), ("github", 300, "Set the runtime to gvisor")])
    body = client.get(URL).json()
    assert [(i["plugin"], i["at"], i["says"]) for i in body["items"]] == [
        ("github", 300, "Set the runtime to gvisor"), ("proxmox", 200, "Widened a folder"), ("github", 100, "Raised the tier to high")]
    assert body["next"] is None


def test_it_pages_by_limit_and_cursor_without_repeating_a_row(api):
    client, db = api
    seed(db, [("github", n, f"change {n}") for n in range(1, 8)])
    first = client.get(URL, params={"limit": 3}).json()
    assert [i["says"] for i in first["items"]] == ["change 7", "change 6", "change 5"]
    second = client.get(URL, params={"limit": 3, "cursor": first["next"]}).json()
    assert [i["says"] for i in second["items"]] == ["change 4", "change 3", "change 2"]
    last = client.get(URL, params={"limit": 3, "cursor": second["next"]}).json()
    assert [i["says"] for i in last["items"]] == ["change 1"] and last["next"] is None


def test_it_narrows_to_one_plugin_and_refuses_a_page_over_the_cap(api):
    client, db = api
    seed(db, [("github", 1, "a"), ("proxmox", 2, "b")])
    assert [i["says"] for i in client.get(URL, params={"plugin": "proxmox"}).json()["items"]] == ["b"]
    assert client.get(URL, params={"limit": 201}).status_code == 422
    assert client.get(URL, params={"plugin": "../x"}).status_code == 400


def test_it_keeps_the_lines_from_a_moment_on(api):
    client, db = api
    seed(db, [("github", 100, "old"), ("github", 200, "edge"), ("proxmox", 300, "new")])
    assert [i["says"] for i in client.get(URL, params={"since": 200}).json()["items"]] == ["new", "edge"]
