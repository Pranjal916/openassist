"""A contributed surface is declared once by name and listed for the Extensions hub."""

from __future__ import annotations

import pytest

from core.views.reads import contributed


def test_a_registered_surface_is_listed_and_a_taken_name_is_refused(monkeypatch):
    monkeypatch.setattr(contributed, "_SURFACES", {})
    assert contributed.registered_surfaces() == {}

    contributed.surface("toolbox", title="Toolbox", route="/x/toolbox",
                        box="reads one folder, nothing else")
    assert contributed.registered_surfaces() == {"toolbox": {
        "title": "Toolbox", "route": "/x/toolbox",
        "box": "reads one folder, nothing else"}}

    with pytest.raises(contributed.NameTaken):
        contributed.surface("toolbox", title="Again", route="/x/again", box="")
    assert contributed.registered_surfaces()["toolbox"]["title"] == "Toolbox"


def test_core_revisions_match_what_push_emits_and_cannot_be_shadowed(db, monkeypatch):
    from core.views.reads import push

    monkeypatch.setattr(contributed, "_REVISIONS", {})
    assert contributed.CORE_REVISIONS == frozenset(push.revisions(db))
    for key in ("memory", "activity"):
        with pytest.raises(contributed.NameTaken):
            contributed.revision(key)(lambda conn: "x")
