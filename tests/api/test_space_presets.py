"""The first-run presets over the routes: `GET /spaces/presets`, and `POST /spaces/presets/{id}`."""

from __future__ import annotations

import contextlib

import pytest

from core.db import migrate as migrations
from tests.plugins.labfile import PATH as LAB_EXAMPLE
from tests.api.test_space_install import (  # noqa: F401  (fixtures)
    api, card_of, connect, events, listed, settle, sentinel, spaces, tap, vault, world)

pytestmark = pytest.mark.usefixtures("api")


def drafts(api) -> list[str]:
    with contextlib.closing(migrations.connect(api.app.state.openassist_db)) as conn:
        return [row[0] for row in conn.execute("SELECT name FROM space_drafts ORDER BY name")]


def chosen(api) -> str:
    return next(s["value"] for s in api.get("/api/v1/settings").json()["settings"] if s["key"] == "setup.preset")


def test_a_default_install_lists_no_preset_of_the_homelab_pack(api):
    assert [p["id"] for p in api.get("/api/v1/spaces/presets").json()] == ["documents", "work", "personal", "custom"]


def test_the_presets_are_listed_in_the_prototypes_order_with_the_spaces_each_brings(api, monkeypatch):
    monkeypatch.setenv("OPENASSIST_LAB_FILE", str(LAB_EXAMPLE))
    got = api.get("/api/v1/spaces/presets")
    assert got.status_code == 200
    assert [p["id"] for p in got.json()] == ["documents", "work", "personal", "custom"], "a lab file adds no preset: none ships for a pack"
    work = got.json()[1]
    assert (work["name"], work["layout"]) == ("Work", "Today + Work, My Mac")
    assert work["spaces"] == [{"template": "work", "title": "Work", "held": False}, {"template": "documents", "title": "My Mac", "held": False}]


def test_the_routes_are_the_owners(api):
    assert api.get("/api/v1/spaces/presets", headers={"Authorization": ""}).status_code == 401
    assert api.post("/api/v1/spaces/presets/work", headers={"Authorization": ""}).status_code == 401


def test_nothing_is_chosen_until_it_is_and_the_choice_survives_a_read(api):
    assert chosen(api) == ""
    assert api.post("/api/v1/spaces/presets/personal").status_code == 200
    assert chosen(api) == "personal"


def test_choosing_remembers_it_asks_for_each_space_and_writes_no_space(api):
    got = api.post("/api/v1/spaces/presets/work")
    assert got.status_code == 200
    assert got.json()["preset"] == "work"
    assert [(s["template"], s["name"], s["source"]) for s in got.json()["spaces"]] == [("work", "work", "checked:work"), ("documents", "my-mac", "checked:my-mac")]
    assert chosen(api) == "work" and drafts(api) == ["my-mac", "work"] and listed(api) == []


def test_choosing_again_asks_for_nothing_twice(api):
    first = api.post("/api/v1/spaces/presets/work").json()
    again = api.post("/api/v1/spaces/presets/work").json()
    assert again == first and drafts(api) == ["my-mac", "work"]


def test_a_space_the_owner_holds_is_not_asked_for_again(api):
    api.post("/api/v1/spaces/presets/documents")
    assert tap(api, card_of(api, "checked:my-mac")).json()["status"] == "installed"
    got = api.post("/api/v1/spaces/presets/work").json()
    assert [s["template"] for s in got["spaces"]] == ["work"]
    (documents,) = [p for p in api.get("/api/v1/spaces/presets").json() if p["id"] == "documents"]
    assert [s["held"] for s in documents["spaces"]] == [True]


def test_the_empty_preset_asks_for_nothing_and_an_unknown_one_is_a_400_that_changes_nothing(api):
    assert api.post("/api/v1/spaces/presets/custom").json() == {"preset": "custom", "spaces": []}
    bad = api.post("/api/v1/spaces/presets/nope")
    assert bad.status_code == 400 and bad.json()["error"] == "bad_preset"
    assert chosen(api) == "custom" and drafts(api) == []


def test_no_space_can_be_called_presets(api):
    got = api.post("/api/v1/spaces", json={"template": "custom", "title": "presets"})
    assert got.status_code == 200 and got.json()["name"] == "presets-2"
