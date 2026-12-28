"""The session's template database: built once, copied per test, nothing shared after."""
from __future__ import annotations

from core.db import migrate as migrations
from tests import doubles
from tests.doubles import fresh_db


def test_the_template_is_built_once_per_session(template_db):
    """Under xdist eight workers ask for it; the file lock lets exactly one build."""
    builds = (template_db.parent / "builds.log").read_text().splitlines()
    assert len(builds) == 1, f"template built {len(builds)} times: {builds}"
    assert doubles.TEMPLATE_DB == template_db


def test_the_template_is_one_checkpointed_file_at_the_latest_version(template_db):
    assert not (template_db.parent / "template.db-wal").exists()
    conn = migrations.read_only(template_db, immutable=True)
    try:
        latest = max(v for v, _, _ in migrations.discover())
        assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == latest
    finally:
        conn.close()


def test_a_fresh_db_is_migrated_wal_and_private_to_its_test(tmp_path, template_db):
    one = fresh_db(tmp_path / "one.db")
    two = fresh_db(tmp_path / "sub" / "two.db")
    try:
        assert migrations.migrate(one) == [], "a copy of the template is already fully migrated"
        assert one.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert one.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        one.execute("CREATE TABLE only_in_one (x INTEGER)")
        one.commit()
        names = {r[0] for r in two.execute("SELECT name FROM sqlite_master")}
        assert "only_in_one" not in names
        template = migrations.read_only(template_db, immutable=True)
        try:
            names = {r[0] for r in template.execute("SELECT name FROM sqlite_master")}
        finally:
            template.close()
        assert "only_in_one" not in names, "a test wrote into the shared template"
    finally:
        one.close()
        two.close()


def test_test_connections_skip_fsync_and_production_connect_is_unchanged(tmp_path):
    conn = migrations.connect(tmp_path / "x.db")
    raw = migrations.connect.__wrapped__(tmp_path / "y.db")
    try:
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 0
        assert raw.execute("PRAGMA synchronous").fetchone()[0] != 0
    finally:
        conn.close()
        raw.close()
