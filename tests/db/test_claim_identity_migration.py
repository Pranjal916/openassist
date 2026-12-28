"""114 gives `claims` its identity columns: on a fresh database."""

from __future__ import annotations

from core.db import migrate as migrations
from core.memory.adapters import index as index_mod
from core.memory.domain import claimid
from tests.doubles import write_note

COLUMNS = {"claim_id", "kind", "area", "pinned", "state"}
LINE = "- The NAS is called wrenlow — you, chat, 2026-09-23"


def _columns(conn) -> set[str]:
    return {r[1] for r in conn.execute("PRAGMA table_info(claims)")}


def test_a_fresh_database_has_the_columns_and_the_id_index(tmp_path):
    conn = migrations.connect(tmp_path / "fresh.db")
    assert 114 in migrations.migrate(conn)
    assert COLUMNS <= _columns(conn)
    assert {r[1] for r in conn.execute("PRAGMA index_list(claims)")} >= {"idx_claims_claim_id"}


def test_a_database_at_113_is_brought_forward_and_its_claims_are_refilled_with_identity(
        tmp_path, monkeypatch):
    memory = tmp_path / "memory"
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(memory))
    write_note("memory/2026-09-23.md", f"# 2026-09-23\n{LINE}")
    conn = migrations.connect(tmp_path / "old.db")
    real = migrations.discover
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in real() if m[0] <= 113])
    migrations.migrate(conn)
    conn.execute(
        "INSERT INTO notes (ns, path, title, body, sha256, bytes, indexed_ts, origin) "
        "VALUES ('memory', 'memory/2026-09-23.md', '2026-09-23', ?, 'x', 1, 0, 'store')",
        (f"# 2026-09-23\n{LINE}",))
    conn.execute(
        "INSERT INTO claims (path, line_no, day, text, source) VALUES "
        "('memory/2026-09-23.md', 2, '2026-09-23', 'The NAS is called wrenlow', 'you, chat')")
    conn.commit()
    assert migrations.applied_version(conn) == 113 and not COLUMNS & _columns(conn)

    monkeypatch.setattr(migrations, "discover", real)
    assert migrations.migrate(conn)[0] == 114
    assert COLUMNS <= _columns(conn)
    assert conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1

    assert index_mod.backfill_claims(conn) == 1
    [row] = conn.execute("SELECT claim_id, kind, area, pinned, state FROM claims").fetchall()
    assert tuple(row) == (claimid.claim_id("memory/2026-09-23.md", "The NAS is called wrenlow", 0),
                          "day", "", 0, "live")
    assert [h.line_no for h in index_mod.search_claims(conn, "wrenlow")] == [2]
