"""`GET /memory/areas` says which areas are sealed and which space owns each."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse
from tests.doubles import fresh_db, write_note

AREAS = "/api/v1/memory/areas"
HOMELAB = {"name": "homelab", "title": "Homelab", "icon": "server", "memory": {"area": "homelab"}}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    SqliteSpaces(lambda: migrations.connect(db)).save(parse(HOMELAB), "checked:homelab")
    write_note("memory/areas/health.md", "## Claims\n- The owner likes tea — you, chat, 2026-03-01\n")
    write_note("memory/areas/homelab.md", "## Claims\n- The nas01 backup runs at 02:40 — you, chat, 2026-02-01\n")
    conn = migrations.connect(db)
    from core.memory.adapters import index as index_mod
    index_mod.reindex(conn)
    conn.close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    client.dbpath = db  # type: ignore[attr-defined]
    return client


def rows(api) -> dict[str, dict]:
    return {a["name"]: a for a in api.get(AREAS).json()["areas"]}


def test_every_area_says_whether_it_is_sealed_and_which_space_owns_it(api):
    got = rows(api)
    assert (got["health"]["sealed"], got["health"]["space"]) == (False, None)
    assert (got["homelab"]["sealed"], got["homelab"]["space"]) == (False, "homelab")


def test_an_area_no_space_owns_is_sealed_and_opened_by_the_route(api):
    answered = api.put(f"{AREAS}/health", json={"sealed": True})
    assert answered.status_code == 200 and answered.json()["sealed"] is True and answered.json()["space"] is None
    assert rows(api)["health"]["sealed"] is True
    assert api.put(f"{AREAS}/health", json={"sealed": False}).json()["sealed"] is False
    assert rows(api)["health"]["sealed"] is False


def test_a_spaces_own_area_is_sealed_through_its_layout_so_both_pages_agree(api):
    assert api.put(f"{AREAS}/homelab", json={"sealed": True}).json() == {"name": "homelab", "sealed": True, "space": "homelab"}
    assert rows(api)["homelab"]["sealed"] is True
    assert api.get("/api/v1/spaces/homelab").json()["memory"]["sealed"] is True
    api.put("/api/v1/spaces/homelab/layout", json={"sealed": False})
    assert rows(api)["homelab"]["sealed"] is False


@pytest.mark.parametrize("body", [{}, {"sealed": "yes"}, {"sealed": 1}, {"sealed": True, "extra": 1}, []])
def test_a_body_that_is_not_one_boolean_is_refused(api, body):
    assert api.put(f"{AREAS}/health", json=body).status_code == 400


def test_an_area_nothing_knows_is_not_found_and_a_slug_that_is_no_area_is_refused(api):
    assert api.put(f"{AREAS}/nowhere", json={"sealed": True}).status_code == 404
    assert api.put(f"{AREAS}/..%2Fhealth", json={"sealed": True}).status_code in (400, 404)
    assert api.put(f"{AREAS}/Health!", json={"sealed": True}).status_code == 400


def test_a_sealed_area_with_no_claim_left_is_still_listed_so_it_can_be_opened(api):
    api.put(f"{AREAS}/health", json={"sealed": True})
    write_note("memory/areas/health.md", "## Claims\n")
    from core.memory.adapters import index as index_mod
    conn = migrations.connect(api.dbpath)
    index_mod.reindex(conn)
    conn.close()
    assert rows(api)["health"]["count"] == 0 and rows(api)["health"]["sealed"] is True


def test_dropping_the_seal_a_removed_space_left_deletes_its_row_and_the_area_goes_from_the_list(api):
    """The Drop button on the Memory page is this call: it forgets the seal, it does not only flip it."""
    api.put(f"{AREAS}/homelab", json={"sealed": True})
    assert SqliteSpaces(lambda: migrations.connect(api.dbpath)).remove("homelab")
    write_note("memory/areas/homelab.md", "## Claims\n")
    from core.memory.adapters import index as index_mod
    conn = migrations.connect(api.dbpath)
    index_mod.reindex(conn)
    assert [r[0] for r in conn.execute("SELECT area FROM area_seals")] == ["homelab"], "the removal kept the seal"
    left = rows(api)["homelab"]
    assert (left["count"], left["sealed"], left["space"]) == (0, True, None)
    assert api.put(f"{AREAS}/homelab", json={"sealed": False}).json() == {"name": "homelab", "sealed": False, "space": None}
    assert conn.execute("SELECT COUNT(*) FROM area_seals WHERE area = 'homelab'").fetchone()[0] == 0, "the row is gone, not flipped"
    conn.close()
    assert "homelab" not in rows(api), "no fact, no seal and no space: nothing is left to list"


def test_the_route_is_the_owners(api):
    assert api.put(f"{AREAS}/health", json={"sealed": True}, headers={"Authorization": ""}).status_code == 401


def test_a_space_that_cannot_be_read_leaves_the_list_with_no_word_on_its_seals(api):
    conn = migrations.connect(api.dbpath)
    with conn:
        conn.execute("UPDATE spaces SET manifest = '{}' WHERE name = 'homelab'")
    conn.close()
    got = api.get(AREAS)
    assert got.status_code == 200 and {a["name"] for a in got.json()["areas"]} == {"health", "homelab"}
    assert all("sealed" not in a for a in got.json()["areas"])
    assert api.put(f"{AREAS}/nowhere", json={"sealed": True}).status_code in (404, 503), "an area nothing can vouch for is not sealed on a guess"


def test_an_area_sealed_before_a_space_owned_it_opens_with_the_spaces_own_switch(api):
    """Seal `health` while no space owns it, then install a Health space."""
    api.put(f"{AREAS}/health", json={"sealed": True})
    SqliteSpaces(lambda: migrations.connect(api.dbpath)).save(
        parse({"name": "health", "title": "Health", "icon": "heart", "memory": {"area": "health"}}), "checked:health")
    assert rows(api)["health"]["sealed"] is True and rows(api)["health"]["space"] == "health"
    assert api.put(f"{AREAS}/health", json={"sealed": False}).json() == {"name": "health", "sealed": False, "space": "health"}
    assert rows(api)["health"]["sealed"] is False
    conn = migrations.connect(api.dbpath)
    assert conn.execute("SELECT COUNT(*) FROM area_seals").fetchone()[0] == 0
    conn.close()
    assert api.put(f"{AREAS}/health", json={"sealed": True}).json()["sealed"] is True
    assert api.get("/api/v1/spaces/health").json()["memory"]["sealed"] is True and rows(api)["health"]["sealed"] is True
