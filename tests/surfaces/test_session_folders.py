"""Folders over conversations, pinned at the store."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db
from core.views.surfaces import folders as folders_mod
from core.sessions import store as sessions_mod


@pytest.fixture()
def db(tmp_path):
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()


def _spoken(db, title: str, **kw):
    """A conversation somebody actually said something in — which is the only kind the rail lists."""
    made = sessions_mod.create(db, title=title, **kw)
    sessions_mod.append(db, made.id, "user", title)
    return made


def test_an_empty_folder_exists(db):
    """The case that rules out the cheap implementation."""
    made = folders_mod.create_folder(db, "Work")
    assert [f["name"] for f in folders_mod.folders(db)] == ["Work"]
    assert made["conversations"] == 0


def test_a_name_that_already_exists_hands_back_the_folder_it_names(db):
    """Idempotent, and it is a decision rather than a shortcut — see the store."""
    first = folders_mod.create_folder(db, "Work")
    again = folders_mod.create_folder(db, "  work  ")
    assert again["id"] == first["id"]
    assert len(folders_mod.folders(db)) == 1
    assert again["name"] == "Work", "the stored capitalisation is the one the user typed first"


def test_a_folder_with_no_name_is_refused(db):
    with pytest.raises(ValueError):
        folders_mod.create_folder(db, "   ")


def test_filing_a_conversation_does_not_move_when_it_was_last_spoken_in(db):
    """The property the whole list ordering rests on."""
    old = _spoken(db, "the one from last month")
    before = sessions_mod.get(db, old.id).updated_ms
    work = folders_mod.create_folder(db, "Work")

    assert folders_mod.file_session(db, old.id, work["id"]) is True
    after = sessions_mod.get(db, old.id)
    assert after.folder_id == work["id"]
    assert after.updated_ms == before, "filing moved the conversation's clock, so putting things away reorders the list"
    assert after.to_dict()["folder_id"] == work["id"], "the wire drops it"


def test_the_folder_moves_so_a_second_tab_can_notice(db):
    """`reads.revisions` fingerprints the folders table precisely because the session row a
    move changes carries nothing a `MAX(updated_ms)` over `sessions` can see."""
    one = _spoken(db, "a conversation")
    work = folders_mod.create_folder(db, "Work")
    quiet = folders_mod.folder(db, work["id"])["updated_ms"]

    folders_mod.file_session(db, one.id, work["id"])
    assert folders_mod.folder(db, work["id"])["updated_ms"] >= quiet

    # And the folder it LEAVES moves too, or emptying a folder would be the invisible half.
    home = folders_mod.create_folder(db, "Home")
    folders_mod.file_session(db, one.id, home["id"])
    assert folders_mod.folder(db, work["id"])["conversations"] == 0
    assert folders_mod.folder(db, home["id"])["conversations"] == 1


def test_filing_something_that_is_not_there_says_so(db):
    """A boolean, like every other write in this module — and the header records what that shape buys."""
    assert folders_mod.file_session(db, "no-such-conversation", None) is False


def test_a_folder_is_asked_of_the_database_not_of_a_page(db):
    """The cap is why this is a query argument and not a browser `groupBy`."""
    filed = _spoken(db, "the filed one")
    work = folders_mod.create_folder(db, "Work")
    folders_mod.file_session(db, filed.id, work["id"])
    for i in range(8):
        _spoken(db, f"a newer conversation {i}")

    page = sessions_mod.listing(db, limit=4, folder=work["id"])
    assert [s.id for s in page] == [filed.id], (
        "the folder's conversation was crowded off the page by rows outside the folder — "
        "the filter is being applied after the limit rather than in the query")


def test_a_conversation_is_in_exactly_one_list(db):
    """Filed conversations leave the day groups, which is what `unfiled_only` is for."""
    filed = _spoken(db, "the filed one")
    loose = _spoken(db, "the loose one")
    work = folders_mod.create_folder(db, "Work")
    folders_mod.file_session(db, filed.id, work["id"])

    assert [s.id for s in sessions_mod.listing(db, unfiled_only=True)] == [loose.id]
    assert [s.id for s in sessions_mod.listing(db, folder=work["id"])] == [filed.id]
    assert len(sessions_mod.listing(db)) == 2, 'saying nothing has to list everything'


def test_the_count_is_the_population_the_rail_actually_lists(db):
    """A count that disagrees with what expanding shows is worse than no count."""
    work = folders_mod.create_folder(db, "Work")
    real = _spoken(db, "a real conversation")
    empty = sessions_mod.create(db, title="")           # made and never spoken in
    machine = _spoken(db, "release smoke test v0.9.9", overhead=True)
    archived = _spoken(db, "an old one")
    for one in (real.id, empty.id, machine.id, archived.id):
        folders_mod.file_session(db, one, work["id"])
    sessions_mod.archive(db, archived.id)

    assert folders_mod.folder(db, work["id"])["conversations"] == 1, (
        "the count includes conversations the rail does not list — an empty one, the "
        "machine's own work, or an archived one")


def test_deleting_a_folder_keeps_every_conversation_in_it(db):
    """THE ONE THAT COSTS SOMETHING TO GET WRONG."""
    db.execute("PRAGMA foreign_keys = OFF")
    work = folders_mod.create_folder(db, "Work")
    kept = [_spoken(db, f"conversation {i}") for i in range(3)]
    for one in kept:
        folders_mod.file_session(db, one.id, work["id"])

    assert folders_mod.delete_folder(db, work["id"]) is True
    assert folders_mod.folders(db) == []
    for one in kept:
        still = sessions_mod.get(db, one.id)
        assert still is not None, "deleting a folder deleted a conversation inside it"
        assert still.folder_id is None, "the conversation still points at a folder that is gone"
    assert len(sessions_mod.listing(db, unfiled_only=True)) == 3, (
        "the conversations survived and then were not listed anywhere — unfiled is where "
        "they have to land")


def test_renaming_a_folder_is_one_row(db):
    work = folders_mod.create_folder(db, "Work")
    one = _spoken(db, "a conversation")
    folders_mod.file_session(db, one.id, work["id"])

    after = folders_mod.rename_folder(db, work["id"], "Reading list")
    assert after["name"] == "Reading list"
    assert after["conversations"] == 1, "the rename moved the conversations out of it"
    assert sessions_mod.get(db, one.id).folder_id == work["id"]


TOKEN = "folders-test-token"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """A migrated database, an app in front of it, and the bearer the write half needs."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    conn = fresh_db(tmp_path / "openassist.db")
    made = TestClient(create_app(tmp_path / "openassist.db"))
    made.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield made
    conn.close()


def test_the_folder_argument_refuses_a_name(client):
    """`folder=Work` is a caller with the wrong idea about this parameter."""
    assert client.get("/api/v1/sessions?folder=none").status_code == 200
    assert client.get("/api/v1/sessions?folder=3").status_code == 200
    for bad in ("Work", "²", "", "3.5", "1,2"):
        answer = client.get(f"/api/v1/sessions?folder={bad}")
        assert answer.status_code == 400, f"folder={bad!r} answered {answer.status_code}"


def test_filing_into_a_folder_that_is_gone_is_refused(client):
    """THE FAILURE THIS PREVENTS IS NOT THE 500, it is the success."""
    session_id = client.post("/api/v1/sessions", json={}).json()["id"]
    answer = client.patch(f"/api/v1/sessions/{session_id}", json={"folder_id": 4242})
    assert answer.status_code == 404, answer.text

    listed = client.get("/api/v1/sessions?folder=none").json()
    assert [one["id"] for one in listed] == [session_id], 'the conversation was filed into a folder that does not exist'


