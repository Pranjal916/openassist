"""`GET /api/v1/spaces` and `GET /api/v1/spaces/{name}`: the installed spaces, for the rail's Spaces group."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse
from tests.doubles import fresh_db
from tests.spaces.test_manifest import HOMELAB, MINIMAL

TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    return path


@pytest.fixture()
def client(db):
    return TestClient(create_app(db))


def test_the_route_is_the_owners_and_refuses_a_caller_with_no_credential(client):
    answer = client.get("/api/v1/spaces", headers={"Authorization": ""})
    assert answer.status_code == 401 and answer.json()["error"] == "unauthorized"


def test_an_install_with_no_spaces_lists_none(client):
    answer = client.get("/api/v1/spaces", headers=AUTH)
    assert (answer.status_code, answer.json()) == (200, [])


def test_an_installed_space_lists_with_its_header_its_plugins_and_where_it_came_from(client, db):
    store = SqliteSpaces(lambda: migrations.connect(db))
    store.save(parse(HOMELAB), "checked:homelab")
    store.save(parse(MINIMAL), "checked:notes")
    answer = client.get("/api/v1/spaces", headers=AUTH)
    assert answer.status_code == 200
    first, second = answer.json()
    assert {k: v for k, v in first.items() if k != "installed_at"} == {
        "name": "homelab", "title": "Homelab", "manifest_title": "Homelab", "icon": "server", "hue": None, "template": None, "files": None, "memory": {"area": "homelab", "sealed": False},
        "source": "checked:homelab", "plugins": ["checked:proxmox", "registry:io.github.grafana/mcp-grafana"], "asks": ["Did every backup finish?"],
        "layout": {"hide": [], "title": None}, "chats": 0}
    assert second["name"] == "notes" and second["plugins"] == [] and second["asks"] == []
    assert first["installed_at"] <= second["installed_at"]


def test_the_list_carries_no_watch_rule_arguments_or_blocks(client, db):
    SqliteSpaces(lambda: migrations.connect(db)).save(parse(HOMELAB), "checked:homelab")
    (row,) = client.get("/api/v1/spaces", headers=AUTH).json()
    assert not {"watch", "blocks"} & row.keys()


def test_one_space_by_name_is_the_row_the_list_gives_it(client, db):
    store = SqliteSpaces(lambda: migrations.connect(db))
    store.save(parse(HOMELAB), "checked:homelab")
    store.save(parse(MINIMAL), "checked:notes")
    listed = {row["name"]: row for row in client.get("/api/v1/spaces", headers=AUTH).json()}
    for name in ("homelab", "notes"):
        answer = client.get(f"/api/v1/spaces/{name}", headers=AUTH)
        assert (answer.status_code, answer.json()) == (200, listed[name])


def test_a_space_that_is_not_installed_is_a_404_in_the_one_error_shape(client, db):
    SqliteSpaces(lambda: migrations.connect(db)).save(parse(MINIMAL), "checked:notes")
    answer = client.get("/api/v1/spaces/homelab", headers=AUTH)
    assert answer.status_code == 404 and answer.json()["error"] == "no_such_space"


def test_one_space_is_the_owners_and_refuses_a_caller_with_no_credential(client):
    answer = client.get("/api/v1/spaces/homelab", headers={"Authorization": ""})
    assert answer.status_code == 401 and answer.json()["error"] == "unauthorized"


def test_a_row_that_cannot_be_read_is_a_503_in_the_one_error_shape_and_not_a_shorter_list(client, db):
    SqliteSpaces(lambda: migrations.connect(db)).save(parse(MINIMAL), "checked:notes")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE spaces SET manifest = '{}'")
    answer = client.get("/api/v1/spaces", headers=AUTH)
    assert answer.status_code == 503
    assert answer.json()["error"] == "spaces_unreadable" and "notes" in answer.json()["detail"]
    one = client.get("/api/v1/spaces/notes", headers=AUTH)
    assert one.status_code == 503 and one.json()["error"] == "spaces_unreadable"


def _failed_rule(db):
    """`homelab` with its first rule read and failed, so the blocks say `failed` and it waits."""
    from core.spaces.adapters.results import SqliteResults
    from core.spaces.ports import Result

    SqliteSpaces(lambda: migrations.connect(db)).save(parse(HOMELAB), "checked:homelab")
    rule = parse(HOMELAB).watch[0].id
    SqliteResults(lambda: migrations.connect(db)).keep("homelab", Result(rule, None, "the call took too long", 5_000_000_000_000, None, 3))
    return rule, SqliteResults(lambda: migrations.connect(db))


def test_retrying_a_failed_rule_makes_it_due_at_the_next_pass_and_answers_so(client, db):
    rule, results = _failed_rule(db)
    answer = client.post(f"/api/v1/spaces/homelab/rules/{rule}/retry", headers=AUTH)
    assert (answer.status_code, answer.json()) == (200, {"rule": rule, "retrying": True})
    kept = results.of("homelab")[rule]
    assert (kept.at_ms, kept.fails) == (0, 0)


def test_retrying_a_rule_or_a_space_that_is_not_there_is_a_404_in_the_one_error_shape(client, db):
    rule, results = _failed_rule(db)
    for path, error in ((f"/api/v1/spaces/nowhere/rules/{rule}/retry", "no_such_space"), ("/api/v1/spaces/homelab/rules/nothing/retry", "no_such_rule")):
        answer = client.post(path, headers=AUTH)
        assert answer.status_code == 404 and answer.json()["error"] == error
    assert results.of("homelab")[rule].fails == 3


def test_retrying_a_rule_that_did_not_fail_says_nothing_was_re_armed(client, db):
    from core.spaces.ports import Result

    rule, results = _failed_rule(db)
    results.keep("homelab", Result(rule, {"entries": []}, "", 5_000_000_000_000, 5_000_000_000_000))
    answer = client.post(f"/api/v1/spaces/homelab/rules/{rule}/retry", headers=AUTH)
    assert (answer.status_code, answer.json()) == (200, {"rule": rule, "retrying": False})
    assert results.of("homelab")[rule].at_ms == 5_000_000_000_000, "its clock was not touched"


def test_retrying_is_the_owners_and_refuses_a_caller_with_no_credential(client):
    answer = client.post("/api/v1/spaces/homelab/rules/x/retry", headers={"Authorization": ""})
    assert answer.status_code == 401


def test_a_corrupt_neighbour_does_not_hide_a_healthy_space_or_turn_a_gone_name_into_a_503(client, db):
    store = SqliteSpaces(lambda: migrations.connect(db))
    store.save(parse(HOMELAB), "checked:homelab")
    store.save(parse(MINIMAL), "checked:notes")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE spaces SET manifest = '{}' WHERE name = 'homelab'")
        conn.execute("INSERT INTO space_layouts (space, hide, updated_ms) VALUES ('homelab', 'nope', 1)")
    assert client.get("/api/v1/spaces/notes", headers=AUTH).json()["name"] == "notes"
    assert client.get("/api/v1/spaces/notes/blocks", headers=AUTH).status_code == 200
    gone = client.get("/api/v1/spaces/missing", headers=AUTH)
    assert gone.status_code == 404 and gone.json()["error"] == "no_such_space"
    assert client.get("/api/v1/spaces/homelab", headers=AUTH).status_code == 503
