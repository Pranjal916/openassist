"""`/api/v1/spaces/{name}/files`: the overview of a space's file index, the search over it and the owner's patterns."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.fileindex.adapters.store import SqliteIndex
from core.jobs.fileindex import index_path
from core.fileindex.domain.model import Folder
from core.fileindex.ports import Listing, Reading
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse
from tests.doubles import fresh_db

TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
DOCS = Folder("filesystem", "/mnt/docs", "/Users/me/Documents", "ro")
MAC = {"name": "mac", "title": "My Mac", "icon": "laptop", "memory": {"area": "mac"}, "files": "filesystem"}
NOTES = {"name": "notes", "title": "Notes", "icon": "book", "memory": {"area": "notes"}}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_FILEINDEX_DIR", str(tmp_path / "fileindex"))
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    spaces = SqliteSpaces(lambda: migrations.connect(path))
    spaces.save(parse(MAC), "checked:mac")
    spaces.save(parse(NOTES), "checked:notes")
    return path


@pytest.fixture()
def client(db, monkeypatch):
    from core.api.v1 import fileindex as route

    class Plugin:
        def standing(self, tool: str) -> str:
            return ""

        def tree(self, room_path, patterns):
            return Listing(("notes.md",))

        def read(self, paths):
            return Reading({p: "The warranty expires in March" for p in paths})

    class Given:
        def given(self, plugin):
            return (DOCS,)

    monkeypatch.setattr(route, "PluginFolders", Given)
    monkeypatch.setattr(route, "PluginFiles", lambda plugin, reads: Plugin())
    return TestClient(create_app(db))


def index_of(db) -> SqliteIndex:
    return SqliteIndex(index_path())


def test_a_space_that_reads_no_folders_has_no_index_and_a_space_that_is_not_there_is_not_one(client):
    assert client.get("/api/v1/spaces/notes/files", headers=AUTH).json()["error"] == "no_files"
    assert client.get("/api/v1/spaces/nowhere/files", headers=AUTH).json()["error"] == "no_such_space"
    assert client.get("/api/v1/spaces/notes/files/search?q=x", headers=AUTH).status_code == 404


def test_the_routes_are_the_owners(client):
    assert client.get("/api/v1/spaces/mac/files", headers={"Authorization": ""}).status_code == 401
    assert client.put("/api/v1/spaces/mac/files/exclusions", json={"patterns": []}, headers={"Authorization": ""}).status_code == 401


def test_a_folder_given_and_not_yet_listed_is_waiting_not_absent_or_empty(client):
    page = client.get("/api/v1/spaces/mac/files", headers=AUTH).json()
    assert page["folders"] == [{"path": "/Users/me/Documents", "mode": "ro", "files": 0, "done": 0, "percent": None, "state": "waiting", "says": ""}]
    assert page["never"]["shipped"] and page["never"]["own"] == [] and page["indexing"] is True


def test_the_overview_and_the_search_read_what_the_index_holds(client, db):
    index = index_of(db)
    index.sync("filesystem", (DOCS,))
    index.put_tree(DOCS, ["notes.md", "manual.pdf"], 1000)
    (pending,) = index.pending("filesystem", 0, 5)
    index.put_text(pending.id, "The warranty expires in March 2027", 2000)
    page = client.get("/api/v1/spaces/mac/files", headers=AUTH).json()
    assert (page["files"], page["done"], page["percent"], page["indexing"]) == (2, 2, 100, False)
    found = client.get("/api/v1/spaces/mac/files/search", params={"q": "when does my warranty expire"}, headers=AUTH).json()
    assert found["partial"] is False and found["hits"][0]["path"] == "/Users/me/Documents/notes.md"
    assert "warranty expires" in found["hits"][0]["excerpt"]


def test_the_index_and_the_owners_patterns_are_kept_on_the_consoles_own_volume_not_beside_the_database(client, db, tmp_path):
    """Wall: beside `openassist.db` is the `state` volume, which the agent mounts read-write."""
    assert client.put("/api/v1/spaces/mac/files/exclusions", json={"patterns": ["*.bak"]}, headers=AUTH).status_code == 200
    assert client.get("/api/v1/spaces/mac/files", headers=AUTH).status_code == 200
    assert (tmp_path / "fileindex" / "fileindex.db").is_file()
    beside = sorted(p.name for p in db.parent.iterdir() if "fileindex" in p.name and p.name != "fileindex")
    assert beside == [], f"the index was written beside the database: {beside}"


def test_the_owners_patterns_are_replaced_whole_and_the_page_shows_them(client):
    answer = client.put("/api/v1/spaces/mac/files/exclusions", json={"patterns": ["*.bak", "Documents/Old"]}, headers=AUTH)
    assert answer.status_code == 200 and answer.json()["never"]["own"] == ["*.bak", "Documents/Old"]
    assert client.put("/api/v1/spaces/mac/files/exclusions", json={"patterns": []}, headers=AUTH).json()["never"]["own"] == []


@pytest.mark.parametrize("body,code", [({"patterns": ["/etc"]}, "bad_pattern"), ({"patterns": ["*"]}, "bad_pattern"), ({"patterns": [3]}, "bad_patterns"),
                                       ({"patterns": "x"}, "bad_patterns"), ({"patterns": ["a"] * 41}, "bad_patterns"), ({"other": []}, "bad_patterns"), ([], "bad_patterns")])
def test_patterns_that_are_not_patterns_are_a_400_in_the_one_error_shape_and_change_nothing(client, body, code):
    got = client.put("/api/v1/spaces/mac/files/exclusions", json=body, headers=AUTH)
    assert got.status_code == 400 and got.json()["error"] == code
    assert client.get("/api/v1/spaces/mac/files", headers=AUTH).json()["never"]["own"] == []


def test_the_space_row_names_the_plugin_whose_folders_it_reads(client):
    rows = {row["name"]: row for row in client.get("/api/v1/spaces", headers=AUTH).json()}
    assert rows["mac"]["files"] == "filesystem" and rows["notes"]["files"] is None


def test_the_shipped_documents_template_reads_the_files_plugin():
    from core.spaces.adapters import templates

    assert templates.load()["documents"].space.files == "filesystem"
    assert json.loads(json.dumps(templates.load()["documents"].space.to_dict()))["files"] == "filesystem"
