"""`PUT /plugins/{name}/settings {files}` on a high tier: the folders are read-only (`docs/specs/plugins.md`)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.api.test_plugin_files import CELL_TOKEN, TOKEN, WITH_FILES, save, settings, settings_bytes, stored
from tests.doubles import fresh_db
from tests.plugins.store_room import world  # noqa: F401  (the fixture)


def api_at(world, monkeypatch, tier: str) -> TestClient:  # noqa: F811
    for key, value in {"OPENASSIST_API_TOKEN": TOKEN, "OPENASSIST_CELL_TOKEN": CELL_TOKEN, "OPENASSIST_AUDIT_DIR": world.root / "audit"}.items():
        monkeypatch.setenv(key, str(value))
    (world.root / "audit").mkdir()
    fresh_db(world.root / "openassist.db").close()
    world.install(**WITH_FILES, tier=tier, settings=settings())
    client = TestClient(create_app(world.root / "openassist.db"))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client


@pytest.fixture
def high(world, monkeypatch):  # noqa: F811
    return api_at(world, monkeypatch, "high")


def test_a_read_write_folder_on_a_high_tier_is_a_400_that_names_the_tier_and_saves_nothing(high, world):  # noqa: F811
    before = settings_bytes(world)
    reply = save(high, {"path": "/data", "host_dir": "/srv/docs", "mode": "rw"})
    assert reply.status_code == 400, reply.text
    assert reply.json() == {"error": "folder_refused",
                            "detail": "/data cannot be read-write: widgets is on the high tier, whose folders are read-only."}
    assert settings_bytes(world) == before and stored(world).settings.files == ()


def test_a_folder_with_no_mode_on_a_high_tier_is_saved_read_only_and_the_page_says_so(high, world):  # noqa: F811
    reply = save(high, {"path": "/data", "host_dir": "/srv/docs"})
    assert reply.status_code == 200, reply.text
    assert {f["path"]: f["mode"] for f in reply.json()["files"]}["/data"] == "ro"
    assert [f.mode.value for f in stored(world).settings.files] == ["ro"]
    assert {f["path"]: f["mode"] for f in high.get("/api/v1/plugins/widgets").json()["files"]}["/data"] == "ro"


def test_a_read_only_folder_on_a_high_tier_is_saved(high, world):  # noqa: F811
    assert save(high, {"path": "/data", "host_dir": "/srv/docs", "mode": "ro"}).status_code == 200
    assert [f.mode.value for f in stored(world).settings.files] == ["ro"]


def test_a_medium_tier_keeps_its_declared_ceiling_through_the_same_route(world, monkeypatch):  # noqa: F811
    medium = api_at(world, monkeypatch, "medium")
    assert save(medium, {"path": "/data", "host_dir": "/srv/docs", "mode": "rw"}).status_code == 200
    assert [f.mode.value for f in stored(world).settings.files] == ["rw"]
