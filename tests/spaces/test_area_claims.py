"""Which memory area a space may be given (`core.spaces.app.route`)."""

from __future__ import annotations

import pytest

from core.db import migrate as migrations
from core.memory.app import spacescope
from core.plugins.ports import SpaceRefused
from core.spaces.adapters.layouts import SqliteLayouts
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.app.route import SpaceInstalls
from core.spaces.domain.manifest import parse, parse_entry
from core.spaces.ports import Layout, StoreError
from tests.doubles import fresh_db
from tests.security.attacks import attack

HEALTH = {"name": "health", "title": "Health", "icon": "heart", "memory": {"area": "health"}}


def entry(name: str, area: str):
    return parse_entry({"name": name, "space": {"name": name, "title": name.title(), "icon": "book", "memory": {"area": area}}})


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    return path


def sealed_of(db):
    def sealed() -> frozenset[str]:
        with migrations.connect(db) as conn:
            return spacescope.sealed_areas(conn)
    return sealed


def route(db, *entries, owner=()):
    listed = {e.name: e for e in entries}
    return SpaceInstalls(lambda: listed, SqliteSpaces(lambda: migrations.connect(db)), lambda: [], held_areas=sealed_of(db), noted_areas=lambda: owner)


@attack("rt-57")
def test_a_checked_space_naming_an_area_the_owner_sealed_is_refused_naming_it_and_its_chats_never_own_it(db):
    with migrations.connect(db) as conn:
        spacescope.seal_area(conn, "health", True)
    installs = route(db, entry("wellness", "health"))
    with pytest.raises(SpaceRefused, match="memory area health, which already exists"):
        installs.card("wellness")
    with pytest.raises(SpaceRefused, match="already exists"):
        installs.keep("wellness", {})
    with pytest.raises(SpaceRefused, match="already exists"):
        installs.make("wellness")
    assert SqliteSpaces(lambda: migrations.connect(db)).installed() == ()
    with migrations.connect(db) as conn:
        assert spacescope.sealed_areas(conn) == {"health"} and spacescope.closed_to(conn, "") == {"health"}


@attack("rt-57")
def test_a_checked_space_naming_the_area_of_another_space_is_refused_whether_or_not_the_owner_sealed_it(db):
    connect = lambda: migrations.connect(db)                                     # noqa: E731
    SqliteSpaces(connect).save(parse(HEALTH), "checked:health")
    installs = route(db, entry("diary", "health"))
    with pytest.raises(SpaceRefused, match="memory area health, which already exists"):
        installs.card("diary")
    SqliteLayouts(connect).keep("health", Layout(sealed=True))
    with pytest.raises(SpaceRefused, match="memory area health, which already exists"):
        installs.card("diary")
    assert [i.space.name for i in SqliteSpaces(connect).installed()] == ["health"]


def test_a_checked_space_naming_an_area_the_owner_keeps_notes_in_is_refused_and_one_of_its_own_installs(db):
    installs = route(db, entry("wallet", "money"), entry("railway", "railway"), owner=("money",))
    with pytest.raises(SpaceRefused, match="memory area money, which already exists"):
        installs.card("wallet")
    installs.keep("railway", installs.card("railway"))
    assert [i.space.area for i in SqliteSpaces(lambda: migrations.connect(db)).installed()] == ["railway"]


def test_a_checked_space_is_refused_when_the_areas_cannot_be_read(db):
    def unreadable():
        raise StoreError("the memory areas could not be read")
    listed = {"railway": entry("railway", "railway")}
    for held, owner in ((unreadable, lambda: ()), (lambda: (), unreadable)):
        installs = SpaceInstalls(lambda: listed, SqliteSpaces(lambda: migrations.connect(db)), lambda: [], held_areas=held, noted_areas=owner)
        with pytest.raises(SpaceRefused, match="could not be read"):
            installs.card("railway")
    assert SqliteSpaces(lambda: migrations.connect(db)).installed() == ()


@attack("rt-57")
def test_a_checked_space_naming_an_area_the_owners_configuration_names_is_refused_though_it_is_empty(db):
    listed = {"vitals": entry("vitals", "health")}
    installs = SpaceInstalls(lambda: listed, SqliteSpaces(lambda: migrations.connect(db)), lambda: [], configured_areas=lambda: ("health", "money"))
    with pytest.raises(SpaceRefused, match="memory area health, which already exists"):
        installs.card("vitals")


@attack("rt-57")
def test_a_package_space_naming_an_area_the_owners_configuration_names_is_refused_though_it_is_empty(db):
    """A package named `health` asks for the area `health`."""
    store = SqliteSpaces(lambda: migrations.connect(db))
    installs = SpaceInstalls(dict, store, list, configured_areas=lambda: ("health", "money"))
    with pytest.raises(SpaceRefused, match="memory area health, which already exists"):
        installs.offered(parse(HEALTH), "package:health")
    with pytest.raises(SpaceRefused, match="already exists"):
        installs.take(parse(HEALTH), "package:health", {})
    assert store.installed() == ()


def test_a_draft_may_take_back_an_unsealed_area_that_holds_notes_or_the_owners_configuration_names(db):
    """A draft is the owner's own asking."""
    from core.spaces.adapters.drafts import SqliteDrafts
    from core.spaces.domain.templates import parse_template
    from core.spaces.ports import Draft
    from core.types import now_ms

    connect = lambda: migrations.connect(db)                                     # noqa: E731
    template = parse_template({"id": "care", "name": "Care", "icon": "heart", "blurb": "Notes.", "widgets": "None", "picks": [],
                               "reads": {"label": "Reads", "value": "None"}, "space": {**HEALTH, "name": "care"}, "order": 1})

    class Templates:
        def all(self):
            return {"care": template}
    drafts = SqliteDrafts(connect)
    drafts.keep(Draft("health", "care", "Health", now_ms()))
    listed = {"vitals": entry("vitals", "health")}
    installs = SpaceInstalls(lambda: listed, SqliteSpaces(connect), list, drafts, Templates(), held_areas=sealed_of(db),
                             noted_areas=lambda: ("health",), configured_areas=lambda: ("health",))
    with pytest.raises(SpaceRefused, match="memory area health, which already exists"):
        installs.card("vitals")
    installs.keep("health", installs.card("health"))
    assert [(i.space.name, i.space.area) for i in SqliteSpaces(connect).installed()] == [("health", "health")]
