"""145 gives memory its meaning arm's table and the space lens its `sealed` flag: on a fresh database."""

from __future__ import annotations

import json
import sqlite3

from core.db import migrate as migrations
from core.memory.adapters import index as index_mod
from core.memory.app import spacescope
from core.memory.domain import claimid
from core.spaces.adapters.layouts import SqliteLayouts
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse
from core.spaces.ports import Layout
from tests.doubles import write_note

LINE = "- The NAS is called wrenlow — you, chat, 2026-09-23"


def _columns(conn, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_a_fresh_database_has_the_vector_table_the_claim_key_and_the_seal(tmp_path):
    conn = migrations.connect(tmp_path / "fresh.db")
    assert 145 in migrations.migrate(conn)
    assert _columns(conn, "claim_vectors") == {"id", "text_key", "model", "dim", "vec", "embedded_ms"}
    assert "text_key" in _columns(conn, "claims") and {"idx_claims_text_key"} <= {r[1] for r in conn.execute("PRAGMA index_list(claims)")}
    layouts = _columns(conn, "space_layouts")
    assert "memory_sealed" in layouts and "memory_shared" not in layouts


def test_the_vector_table_is_a_plain_table_that_a_connection_without_the_extension_reads_and_writes(tmp_path):
    conn = migrations.connect(tmp_path / "plain.db")
    migrations.migrate(conn)
    assert "VIRTUAL" not in conn.execute("SELECT sql FROM sqlite_master WHERE name = 'claim_vectors'").fetchone()[0].upper()
    plain = sqlite3.connect(tmp_path / "plain.db")
    plain.execute("INSERT INTO claim_vectors (text_key, model, dim, vec, embedded_ms) VALUES ('k', 'm', 2, zeroblob(8), 0)")
    assert plain.execute("SELECT COUNT(*) FROM claim_vectors").fetchone()[0] == 1


def test_a_database_before_145_is_brought_forward_with_its_layouts_kept_and_its_claims_refilled_with_their_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    write_note("memory/2026-09-23.md", f"# 2026-09-23\n{LINE}")
    conn = migrations.connect(tmp_path / "old.db")
    real = migrations.discover
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in real() if m[0] <= 144])
    migrations.migrate(conn)
    conn.execute("INSERT INTO spaces (name, manifest, source, installed_at) VALUES ('homelab', '{}', 'checked:homelab', 1)")
    conn.execute("INSERT INTO space_layouts (space, hide, title, memory_shared, updated_ms) VALUES ('homelab', '[\"hosts\"]', 'Rack', 1, 1)")
    conn.execute("INSERT INTO notes (ns, path, title, body, sha256, bytes, indexed_ts, origin) VALUES ('memory', 'memory/2026-09-23.md', '2026-09-23', ?, 'x', 1, 0, 'store')",
                 (f"# 2026-09-23\n{LINE}",))
    conn.execute("INSERT INTO claims (path, line_no, day, text, source) VALUES ('memory/2026-09-23.md', 2, '2026-09-23', 'The NAS is called wrenlow', 'you, chat')")
    conn.commit()
    assert migrations.applied_version(conn) < 145 and "memory_shared" in _columns(conn, "space_layouts")

    monkeypatch.setattr(migrations, "discover", real)
    assert migrations.migrate(conn)[0] == 145
    assert tuple(conn.execute("SELECT hide, title, memory_sealed FROM space_layouts").fetchone()) == ('["hosts"]', "Rack", 0), "a space the owner had shared stays open"
    assert conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 0

    assert index_mod.backfill_claims(conn) == 1
    assert conn.execute("SELECT text_key FROM claims").fetchone()[0] == claimid.text_key("The NAS is called wrenlow")


def _space(conn, name: str) -> None:
    manifest = json.dumps({"name": name, "title": name.title(), "icon": "server", "memory": {"area": name}})
    conn.execute("INSERT INTO spaces (name, manifest, source, installed_at) VALUES (?, ?, ?, 1)", (name, manifest, f"checked:{name}"))


def test_an_area_that_was_walled_before_145_is_sealed_after_it_and_only_one_the_owner_shared_is_open(tmp_path, monkeypatch):
    """Own area was the default, so a space with no layout row."""
    path = tmp_path / "walls.db"
    conn = migrations.connect(path)
    real = migrations.discover
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in real() if m[0] <= 144])
    migrations.migrate(conn)
    for name in ("shared", "own", "hidden", "bare"):
        _space(conn, name)
    conn.execute("INSERT INTO space_layouts (space, hide, title, memory_shared, updated_ms) VALUES ('shared', '[]', NULL, 1, 1)")
    conn.execute("INSERT INTO space_layouts (space, hide, title, memory_shared, updated_ms) VALUES ('own', '[]', NULL, 0, 1)")
    conn.execute("INSERT INTO space_layouts (space, hide, title, memory_shared, updated_ms) VALUES ('hidden', '[\"hosts\"]', 'Rack', 0, 1)")
    conn.commit()

    monkeypatch.setattr(migrations, "discover", real)
    assert migrations.migrate(conn)[0] == 145
    assert {a.space: a.sealed for a in spacescope.space_areas(conn)} == {"shared": False, "own": True, "hidden": True, "bare": True}
    layouts = SqliteLayouts(lambda: migrations.connect(path))
    assert layouts.of("hidden") == Layout(("hosts",), "Rack", True), "a row keeps its blocks and its name"
    assert layouts.of("bare") == Layout((), "", True), "a space with no row gets one that hides nothing and names nothing"

    SqliteSpaces(lambda: migrations.connect(path)).save(parse(json.loads(conn.execute("SELECT manifest FROM spaces WHERE name = 'bare'").fetchone()[0]) | {"name": "later", "memory": {"area": "later"}}), "checked:later")
    assert {a.space: a.sealed for a in spacescope.space_areas(conn)}["later"] is False, "an area that is new is open"


#: The instant the corrected 145 reached master, which 150 tells the two files' databases apart by (`schema_version.applied_at` of 145).
CORRECTED_MS = 1794723807000


def _first_145(tmp_path):
    """The first 145: the same file up to the seal, which then dropped `memory_shared` and added `memory_sealed` at 0, so every area on the database came out open."""
    real = (migrations.SCHEMA_DIR / "145_claim_vectors.sql").read_text()
    path = tmp_path / "145_claim_vectors.sql"
    path.write_text(real[:real.index("-- A space's area is open to every chat by default")]
                    + "ALTER TABLE space_layouts DROP COLUMN memory_shared;\n"
                      "ALTER TABLE space_layouts ADD COLUMN memory_sealed INTEGER NOT NULL DEFAULT 0 CHECK (memory_sealed IN (0, 1));\n")
    return path


def _before_145(conn, monkeypatch):
    real = migrations.discover
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in real() if m[0] <= 144])
    migrations.migrate(conn)
    for name in ("shared", "own", "hidden", "bare"):
        _space(conn, name)
    conn.execute("INSERT INTO space_layouts (space, hide, title, memory_shared, updated_ms) VALUES ('shared', '[]', NULL, 1, 1)")
    conn.execute("INSERT INTO space_layouts (space, hide, title, memory_shared, updated_ms) VALUES ('own', '[]', NULL, 0, 1)")
    conn.execute("INSERT INTO space_layouts (space, hide, title, memory_shared, updated_ms) VALUES ('hidden', '[\"hosts\"]', 'Rack', 0, 1)")
    conn.commit()
    return real


def _sealed(conn) -> dict[str, bool]:
    return {a.space: a.sealed for a in spacescope.space_areas(conn)}


def test_a_database_that_ran_the_first_145_has_every_wall_back_at_150(tmp_path, monkeypatch):
    """The first 145 left every area open with no record of which were walled."""
    path = tmp_path / "first.db"
    conn = migrations.connect(path)
    real = _before_145(conn, monkeypatch)
    first = _first_145(tmp_path)
    monkeypatch.setattr(migrations, "discover", lambda: [(v, n, first if v == 145 else p) for v, n, p in real() if v <= 145])
    with monkeypatch.context() as clock:
        clock.setattr(migrations.time, "time", lambda: CORRECTED_MS / 1000 - 3600)
        assert migrations.migrate(conn) == [145]
    assert _sealed(conn) == {"shared": False, "own": False, "hidden": False, "bare": False}, "control: the first 145 left every area open"

    monkeypatch.setattr(migrations, "discover", real)
    assert 150 in migrations.migrate(conn)
    assert _sealed(conn) == {"shared": True, "own": True, "hidden": True, "bare": True}
    layouts = SqliteLayouts(lambda: migrations.connect(path))
    assert layouts.of("hidden") == Layout(("hosts",), "Rack", True), "a row keeps its blocks and its name"
    assert layouts.of("bare") == Layout((), "", True)
    SqliteSpaces(lambda: migrations.connect(path)).save(parse(json.loads(conn.execute("SELECT manifest FROM spaces WHERE name = 'bare'").fetchone()[0]) | {"name": "later", "memory": {"area": "later"}}), "checked:later")
    assert _sealed(conn)["later"] is False, "an area that is new is open"


def test_a_database_that_ran_the_corrected_145_keeps_what_its_owner_opened_since(tmp_path, monkeypatch):
    conn = migrations.connect(tmp_path / "corrected.db")
    real = _before_145(conn, monkeypatch)
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in real() if m[0] <= 149])
    assert 145 in migrations.migrate(conn)
    assert _sealed(conn) == {"shared": False, "own": True, "hidden": True, "bare": True}, "control: the corrected 145 sealed every wall"
    with conn:
        conn.execute("UPDATE space_layouts SET memory_sealed = 0 WHERE space = 'own'")
    monkeypatch.setattr(migrations, "discover", real)
    assert 150 in migrations.migrate(conn)
    assert _sealed(conn) == {"shared": False, "own": False, "hidden": True, "bare": True}, "the owner's own opening is not undone"
