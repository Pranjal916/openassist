"""The retrieved-set manifest, in isolation: a copy of identities frozen at a pause, never a live join."""

from __future__ import annotations

from tests.doubles import fresh_db
from core.agent.loop import replay


def _conn(tmp_path):
    c = fresh_db(tmp_path / "m.db")
    return c


def test_the_manifest_copies_the_sha_it_does_not_join_to_it(tmp_path):
    conn = _conn(tmp_path)
    conn.execute(
        "INSERT INTO notes (ns, path, title, body, sha256, bytes, indexed_ts, origin) "
        "VALUES ('work', 'a.md', 't', 'body', 'abc123', 44, 1, 'test')")
    m = replay.retrieved_set_manifest(conn, [{"ns": "work", "path": "a.md"}])
    assert m["count"] == 1 and m["notes"][0]["sha256"] == "abc123"
    assert m["notes"][0]["bytes"] == 44 and len(m["set_sha256"]) == 64
    conn.execute("UPDATE notes SET sha256 = 'zzz' WHERE ns='work' AND path='a.md'")
    assert m["notes"][0]["sha256"] == "abc123", "the manifest is a live join, not a copy"


def test_a_note_gone_from_the_index_is_named_with_null_hashes(tmp_path):
    conn = _conn(tmp_path)
    m = replay.retrieved_set_manifest(conn, [{"ns": "work", "path": "vanished.md"}])
    assert m["count"] == 1
    assert m["notes"][0]["sha256"] is None and m["notes"][0]["bytes"] is None


def test_the_set_hash_is_order_independent(tmp_path):
    conn = _conn(tmp_path)
    for path in ("a.md", "b.md"):
        conn.execute(
            "INSERT INTO notes (ns, path, title, body, sha256, bytes, indexed_ts, origin) "
            "VALUES ('work', ?, 't', 'x', ?, 1, 1, 'test')", (path, path[0] * 6))
    forward = replay.retrieved_set_manifest(
        conn, [{"ns": "work", "path": "a.md"}, {"ns": "work", "path": "b.md"}])
    reverse = replay.retrieved_set_manifest(
        conn, [{"ns": "work", "path": "b.md"}, {"ns": "work", "path": "a.md"}])
    assert forward["set_sha256"] == reverse["set_sha256"], 'the same set in two orders must hash the same'


def test_the_pause_freezes_the_retrieved_set_a_later_rewrite_cannot_alter_it(tmp_path):
    """Unit test of `checkpoint_the_pause` for the retrieved-set manifest."""
    conn = _conn(tmp_path)
    conn.execute(
        "INSERT INTO notes (ns, path, title, body, sha256, bytes, indexed_ts, origin) "
        "VALUES ('work', 'a.md', 't', 'body', 'abc123', 44, 1, 'test')")
    replay.checkpoint_the_pause(
        conn, "trace-freeze", "the prompt bytes the tap authorises",
        [{"ns": "work", "path": "a.md"}])

    kept = replay.last_checkpoint(conn, "trace-freeze", "retrieved_set")
    assert kept, "the pause filed no retrieved-set manifest"
    assert kept["count"] == 1 and kept["notes"][0]["sha256"] == "abc123"
    assert kept["notes"][0]["bytes"] == 44 and len(kept["set_sha256"]) == 64

    # The vault moves on after the tap: rewrite the used note, then read the row back.
    conn.execute(
        "UPDATE notes SET sha256 = 'zzz', body = 'rewritten' "
        "WHERE ns = 'work' AND path = 'a.md'")
    again = replay.last_checkpoint(conn, "trace-freeze", "retrieved_set")
    assert again["notes"][0]["sha256"] == "abc123", 'the manifest follows the live row — it must be a copy, not a join'
    assert again["set_sha256"] == kept["set_sha256"]
