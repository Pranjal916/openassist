"""The audit row: what the product changed in the brain, readable after the fact."""

from __future__ import annotations

import hashlib
import json
import pathlib

import pytest

from core.memory.adapters import writes as writes_mod
from core.security import audit as audit_mod
from tests.doubles import fresh_db
from core.memory.adapters.safe_write import SafeWriteError, read_for_write, safe_write

BEFORE = ("---\ntitle: Pilots\ncreated: 2026-01-02\nns: work\ntags: [ops]\n---\n\n"
          "The pilot ran on 3 machines.\n")


@pytest.fixture
def brain(tmp_path, monkeypatch):
    """A database, an audit directory and a memory folder with one note in it."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    (tmp_path / "audit").mkdir()
    note = tmp_path / "memory" / "work" / "pilots.md"
    note.parent.mkdir(parents=True)
    note.write_text(BEFORE)

    conn = fresh_db(tmp_path / "openassist.db")
    yield conn, note
    conn.close()


def correct_the_note(conn, **kwargs):
    sha, _block, body = read_for_write("work/pilots.md")
    kwargs.setdefault("trace_id", "trace-correction")
    return safe_write("work/pilots.md", expected_sha256=sha,
                      body=body.replace("3 machines", "5 machines"), **kwargs)


def a_live_grant(conn) -> tuple[str, str]:
    """A synthetic (id, content-hash) pair for the two grant columns on a `memory_writes` row;
    `safe_write` handles the pair the same whichever approval the id came from."""
    return "41", "a" * 64


def test_a_write_becomes_one_row_carrying_every_field_claude_md_names(brain):
    """Asserted as a list: a row missing the grant hash and one missing the diff digest fail differently."""
    conn, _note = brain
    grant_id, grant_sha = a_live_grant(conn)
    artifact = hashlib.sha256(b"the proposal this write realises").hexdigest()

    receipt = correct_the_note(conn, approval_id="41", grant_id=grant_id,
                               grant_sha256=grant_sha, artifact_sha256=artifact)
    audit_mod.ingest(conn)

    rows = writes_mod.memory_writes(conn)
    assert len(rows) == 1, "intent and commit must collapse to one row, not two"
    row = rows[0]

    assert row["audit_id"] == receipt.audit_id
    assert row["path"] == "work/pilots.md"                         # what changed
    assert row["trace_id"] == "trace-correction"                   # which run
    assert row["approval_id"] == "41"                              # which approval
    assert row["grant_id"] == grant_id                             # standing-grant id
    assert row["grant_sha256"] == grant_sha                        # + its content hash
    assert row["artifact_sha256"] == artifact                      # artifact content hash
    assert row["diff_path"] and row["diff_sha256"]                 # retained diff
    assert row["sha256_before"] != row["sha256_after"]
    assert row["committed"] is True


def test_the_three_questions_a_reader_actually_has_are_each_one_query(brain):
    conn, _note = brain
    correct_the_note(conn, trace_id="trace-one")
    audit_mod.ingest(conn)

    assert len(writes_mod.memory_writes(conn)) == 1
    assert len(writes_mod.memory_writes(conn, path="work/pilots.md")) == 1
    assert len(writes_mod.memory_writes(conn, path="other.md")) == 0
    assert len(writes_mod.memory_writes(conn, trace_id="trace-one")) == 1
    assert len(writes_mod.memory_writes(conn, trace_id="trace-two")) == 0


def test_the_retained_diff_reconstructs_the_previous_content(brain):
    conn, _note = brain
    receipt = correct_the_note(conn)
    audit_mod.ingest(conn)

    detail = writes_mod.memory_write_detail(conn, receipt.audit_id)
    assert detail is not None
    assert detail["diff_intact"] is True
    assert "-The pilot ran on 3 machines." in detail["diff"]
    assert "+The pilot ran on 5 machines." in detail["diff"]


def test_a_tampered_diff_is_reported_and_still_shown(brain):
    """A diff that no longer hashes to its recorded digest is a FINDING, reported beside the text."""
    conn, _note = brain
    receipt = correct_the_note(conn)
    audit_mod.ingest(conn)

    row = writes_mod.memory_writes(conn)[0]
    pathlib.Path(row["diff_path"]).write_text("this is not the diff that was retained\n")

    detail = writes_mod.memory_write_detail(conn, receipt.audit_id)
    assert detail["diff_intact"] is False
    assert detail["diff"] is not None, "the evidence was withheld instead of flagged"


def test_a_diff_that_is_gone_says_so_rather_than_raising(brain):
    conn, _note = brain
    receipt = correct_the_note(conn)
    audit_mod.ingest(conn)
    pathlib.Path(writes_mod.memory_writes(conn)[0]["diff_path"]).unlink()

    detail = writes_mod.memory_write_detail(conn, receipt.audit_id)
    assert detail["diff"] is None
    assert detail["diff_intact"] is None, "unknown is not the same as tampered"
    assert "not readable" in detail["diff_missing_reason"]


def test_an_intent_with_no_commit_stays_visibly_unfinished(brain):
    """A kill between `intent` and `commit` leaves a row that must not claim to have finished."""
    conn, _note = brain
    directory = audit_mod.audit_dir()
    intent = {
        "audit_id": "half-written", "phase": "intent", "ts_ms": 1000,
        "ns": "memory", "path": "work/pilots.md", "trace_id": "trace-crash", "actor": "product",
        "approval_id": None, "grant_id": None, "grant_sha256": None, "artifact_sha256": None,
        "sha256_before": "a" * 64, "sha256_after": "b" * 64,
        "bytes_before": 10, "bytes_after": 12, "created_note": False,
        "frontmatter_keys_changed": [], "diff_path": str(directory / "x.diff"),
        "diff_sha256": "c" * 64,
    }
    (directory / "memwrite-2026-08-13.jsonl").write_text(json.dumps(intent) + "\n")

    audit_mod.ingest(conn)
    row = writes_mod.memory_writes(conn)[0]
    assert row["committed"] is False
    assert row["committed_ms"] is None
    assert row["sha256_before"] == "a" * 64, (
        "which side of the swap the file is on is the only thing that makes this row useful")


def test_a_commit_whose_intent_was_never_read_still_lands(brain):
    """Dropping the record of a write that really did occur is worse than an approximate timestamp."""
    conn, _note = brain
    directory = audit_mod.audit_dir()
    commit = {
        "audit_id": "orphan", "phase": "commit", "ts_ms": 2000,
        "ns": "memory", "path": "work/pilots.md", "trace_id": "trace-orphan", "actor": "product",
        "sha256_before": "a" * 64, "sha256_after": "b" * 64,
        "bytes_before": 10, "bytes_after": 12, "created_note": False,
        "diff_path": str(directory / "y.diff"), "diff_sha256": "c" * 64,
    }
    (directory / "memwrite-2026-08-13.jsonl").write_text(json.dumps(commit) + "\n")

    summary = audit_mod.ingest(conn)["memory_writes"]
    assert summary["orphan_commits"] == 1, "counted, so it is visible rather than silent"
    row = writes_mod.memory_writes(conn)[0]
    assert row["audit_id"] == "orphan" and row["committed"] is True


def test_the_ingest_is_incremental_and_idempotent(brain):
    """Re-reading the whole log each time would be slow; re-applying it would double-count every write."""
    conn, _note = brain
    correct_the_note(conn)

    first = audit_mod.ingest(conn)["memory_writes"]
    assert first["lines"] == 2 and first["intents"] == 1 and first["commits"] == 1

    second = audit_mod.ingest(conn)["memory_writes"]
    assert second["lines"] == 0 and second["intents"] == 0 and second["commits"] == 0
    assert len(writes_mod.memory_writes(conn)) == 1


def test_a_full_re_read_of_the_log_changes_nothing(brain):
    """A restored backup, a rotated database or a hand-cleared `audit_cursor` presents the whole log again."""
    conn, _note = brain
    correct_the_note(conn)
    audit_mod.ingest(conn)
    was = writes_mod.memory_writes(conn)[0]["committed_ms"]

    conn.execute("DELETE FROM audit_cursor")   # force a full re-read of the log
    conn.commit()
    audit_mod.ingest(conn)

    assert len(writes_mod.memory_writes(conn)) == 1, "a re-read duplicated the write"
    assert writes_mod.memory_writes(conn)[0]["committed_ms"] == was


def test_a_torn_final_line_does_not_stop_the_ingest(brain):
    """A crash mid-append is possible; losing every write before the bad line would be the wrong trade."""
    conn, _note = brain
    correct_the_note(conn)
    log = sorted(audit_mod.audit_dir().glob("memwrite-*.jsonl"))[0]
    with log.open("a") as handle:
        handle.write('{"audit_id": "torn", "pha')  # power cut here

    assert audit_mod.ingest(conn)["memory_writes"]["intents"] == 1
    assert len(writes_mod.memory_writes(conn)) == 1


def test_a_malformed_but_parseable_line_does_not_wedge_the_fold(brain):
    """A valid-JSON line with garbage in an int field is counted and skipped like a torn line."""
    conn, _note = brain
    audit_dir = audit_mod.memwrite_dir()

    def line(audit_id, **fields):
        # The NOT NULL columns the projection requires: what `safe_write` emits.
        record = {"audit_id": audit_id, "phase": "intent", "ts_ms": 1000,
                  "ns": "work", "path": "pilots.md",
                  "sha256_before": "a" * 64, "sha256_after": "b" * 64,
                  "bytes_before": 10, "bytes_after": 12,
                  "trace_id": "trace-1", "actor": "test",
                  "diff_path": "x.diff", "diff_sha256": "c" * 64}
        record.update(fields)
        return json.dumps(record) + "\n"

    (audit_dir / "memwrite-2026-01-01.jsonl").write_text(line("a1"))
    (audit_dir / "memwrite-2026-01-02.jsonl").write_text(
        line("bad-ts", ts_ms="a hand edit")
        + line("bad-bytes", bytes_before="twelve")
        # `json.loads` accepts the Infinity literal, but `int(inf)` raises `OverflowError`,
        # which must be caught like a garbage string.
        + line("bad-inf", ts_ms=float("inf"))
        + line("a2"))
    (audit_dir / "memwrite-2026-01-03.jsonl").write_text(line("a3"))

    summary = writes_mod.ingest_memory_writes(conn)

    assert summary["malformed"] == 3
    assert summary["intents"] == 3
    assert {row["audit_id"] for row in writes_mod.memory_writes(conn)} == {"a1", "a2", "a3"}
    cursor = {pathlib.Path(path).name: lines_read
              for path, lines_read in conn.execute("SELECT file, lines_read FROM audit_cursor")}
    assert cursor == {"memwrite-2026-01-01.jsonl": 1,
                      "memwrite-2026-01-02.jsonl": 4,
                      "memwrite-2026-01-03.jsonl": 1}


def test_a_commit_line_with_garbage_bytes_is_malformed_not_committed(brain):
    conn, _note = brain
    audit_dir = audit_mod.memwrite_dir()

    def line(audit_id, **fields):
        record = {"audit_id": audit_id, "phase": "intent", "ts_ms": 1000,
                  "ns": "work", "path": "pilots.md",
                  "sha256_before": "a" * 64, "sha256_after": "b" * 64,
                  "bytes_before": 10, "bytes_after": 12,
                  "trace_id": "trace-1", "actor": "test",
                  "diff_path": "x.diff", "diff_sha256": "c" * 64}
        record.update(fields)
        return json.dumps(record) + "\n"

    (audit_dir / "memwrite-2026-01-01.jsonl").write_text(
        line("b1") + line("b1", phase="commit", bytes_before="twelve"))

    summary = writes_mod.ingest_memory_writes(conn)

    assert summary["malformed"] == 1
    assert summary["commits"] == 0
    row = writes_mod.memory_writes(conn)[0]
    assert row["audit_id"] == "b1"
    assert row["committed_ms"] is None, "a malformed commit line marked the row committed"


def test_the_two_logs_do_not_consume_each_other(brain):
    """The log is `memwrite-`, not `gateway-`, so the gateway ingest does not count a brain write as a decision."""
    conn, _note = brain
    correct_the_note(conn)

    summary = audit_mod.ingest(conn)
    assert summary["unmatched"] == 0, "brain writes were reconciled as gateway decisions"
    assert summary["lines"] == 0, "the gateway ingest read the memwrite log's lines"
    assert summary["memory_writes"]["lines"] == 2


def test_reconciliation_happens_wherever_the_gateway_audit_is_folded(brain, monkeypatch):
    """Through `run.ingest_quietly`, the product's own call site: the fold is deliberately inside `ingest`."""
    conn, _note = brain
    monkeypatch.setattr("core.security.critic.review_pending", lambda conn, **kw: [])
    correct_the_note(conn)

    from core.agent.loop import run as run_mod

    run_mod.ingest_quietly(conn)
    assert len(writes_mod.memory_writes(conn)) == 1


def test_a_grant_id_without_its_content_hash_is_refused(brain):
    """An id alone points into a mutable table (`revoke` restamps `decided_by`)."""
    conn, _note = brain
    grant_id, grant_sha = a_live_grant(conn)

    with pytest.raises(SafeWriteError, match="go together"):
        correct_the_note(conn, grant_id=grant_id)
    with pytest.raises(SafeWriteError, match="go together"):
        correct_the_note(conn, grant_sha256=grant_sha)


def test_a_malformed_digest_is_refused_rather_than_recorded_verbatim(brain):
    """It would read as provenance and compare against nothing."""
    conn, _note = brain
    with pytest.raises(SafeWriteError, match="64-char hex"):
        correct_the_note(conn, artifact_sha256="not-a-digest")
    with pytest.raises(SafeWriteError, match="64-char hex"):
        correct_the_note(conn, grant_id="7", grant_sha256="short")


def test_the_api_serves_the_write_and_says_whether_the_diff_is_intact(brain, monkeypatch,
                                                                     tmp_path):
    """`diff_intact` travels with the diff."""
    from fastapi.testclient import TestClient

    from core.api import create_app

    conn, _note = brain
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "memwrite-token")
    receipt = correct_the_note(conn)
    audit_mod.ingest(conn)

    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers.update({"Authorization": "Bearer memwrite-token"})

    listing = client.get("/api/v1/memory-writes")
    assert listing.status_code == 200
    assert [r["audit_id"] for r in listing.json()] == [receipt.audit_id]

    detail = client.get(f"/api/v1/memory-writes/{receipt.audit_id}")
    assert detail.status_code == 200
    assert detail.json()["diff_intact"] is True
    assert "+The pilot ran on 5 machines." in detail.json()["diff"]

    assert client.get("/api/v1/memory-writes/nope").status_code == 404


def _intent_only(conn, audit_id: str, intent_ms: int) -> None:
    conn.execute(
        "INSERT INTO memory_writes (audit_id, ns, path, op, intent_ms, committed_ms, "
        "actor, sha256_before, sha256_after, bytes_before, bytes_after, trace_id, "
        "audit_path, diff_path, diff_sha256) "
        "VALUES (?, 'work', 'gmail/a.md', 'create', ?, NULL, 'connector:gmail', "
        "'', '', 0, 0, 't', 'a.jsonl', '', '')",
        (audit_id, intent_ms))
    conn.commit()


def test_an_intent_that_never_committed_is_counted_and_left_open(brain):
    """Stamping a commit time would tidy the table but record a change nothing knows happened."""
    conn, _note = brain
    from core.types import now_ms

    _intent_only(conn, "abandoned-one", now_ms() - writes_mod.ABANDONED_AFTER_MS - 1)

    assert writes_mod.abandoned_intents(conn) == 1
    assert conn.execute("SELECT committed_ms FROM memory_writes WHERE audit_id = ?",
                        ("abandoned-one",)).fetchone()[0] is None, (
        "a commit timestamp was invented for a write nobody knows the outcome of")


def test_a_write_still_in_flight_is_not_called_abandoned(brain):
    """A slow disk reported as a lost write would make the count noise."""
    conn, _note = brain
    from core.types import now_ms

    _intent_only(conn, "just-started", now_ms())

    assert writes_mod.abandoned_intents(conn) == 0


def test_the_ingest_summary_carries_the_count(brain):
    """Reported through the nightly tidy, which already folds this trail."""
    conn, _note = brain
    from core.types import now_ms

    _intent_only(conn, "abandoned-two", now_ms() - writes_mod.ABANDONED_AFTER_MS - 1)

    assert writes_mod.ingest_memory_writes(conn)["abandoned"] == 1


def test_the_abandoned_count_and_its_window_are_in_the_public_exports():
    assert "abandoned_intents" in writes_mod.__all__
    assert "ABANDONED_AFTER_MS" in writes_mod.__all__


def test_an_op_outside_the_vocabulary_is_refused_not_recorded(brain):
    """A closed vocabulary: a line that invents a verb gets the torn-line treatment, not a row."""
    conn, _note = brain
    with pytest.raises(writes_mod.MalformedAuditLine):
        writes_mod._insert_memwrite(conn, {"op": "teleport"}, "audit-teleport",
                                    "audit/memwrite-t.jsonl", intent_ms=1,
                                    committed_ms=None)
    row = conn.execute("SELECT COUNT(*) FROM memory_writes WHERE audit_id = ?",
                       ("audit-teleport",)).fetchone()
    assert row[0] == 0, "an out-of-vocabulary op was recorded as if it meant something"


def test_the_op_vocabulary_has_a_home():
    assert writes_mod.OPS == ("write", "create", "delete", "move", "restore")


def test_a_line_missing_a_required_column_is_malformed_not_counted(brain):
    conn, _note = brain
    audit_dir = audit_mod.memwrite_dir()

    def line(audit_id, phase, **drop):
        record = {"audit_id": audit_id, "phase": phase, "ts_ms": 1000,
                  "ns": "work", "path": "pilots.md",
                  "sha256_before": "a" * 64, "sha256_after": "b" * 64,
                  "bytes_before": 10, "bytes_after": 12,
                  "trace_id": "trace-1", "actor": "test",
                  "diff_path": "x.diff", "diff_sha256": "c" * 64}
        for key in drop:
            record.pop(key)
        return json.dumps(record) + "\n"

    (audit_dir / "memwrite-2026-01-01.jsonl").write_text(
        line("no-diff", "intent", diff_path=0)
        + line("orphan-no-diff", "commit", diff_path=0))

    summary = writes_mod.ingest_memory_writes(conn)

    assert summary["malformed"] == 2
    assert (summary["intents"], summary["commits"], summary["orphan_commits"]) == (0, 0, 0)
    assert writes_mod.memory_writes(conn) == []
