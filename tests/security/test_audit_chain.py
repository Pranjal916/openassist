"""The decision log that cannot be quietly edited (mark1 loss b)."""

import hashlib
import json
import re
from pathlib import Path

import pytest

from core.security import audit as audit_mod
from core.security import ledger_anchor
from tests.doubles import fresh_db


def _h(line: str) -> str:
    return hashlib.sha256(line.encode()).hexdigest()


def _chained(records: list[dict], *, start: str = audit_mod.CHAIN_GENESIS) -> list[str]:
    """Serialise records exactly as the Go writer would: each carries prev, hashed raw."""
    out: list[str] = []
    prev = start
    for rec in records:
        line = json.dumps({**rec, "prev": prev}, separators=(",", ":"))
        out.append(line)
        prev = _h(line)
    return out


def _rec(span: str, decision: str = "allow") -> dict:
    return {"ts_ms": 1, "trace_id": "t", "span_id": span, "ns": "work",
            "tool": "Read", "decision": decision, "rule": "R", "reason": ""}


@pytest.fixture()
def stores(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    conn = fresh_db(tmp_path / "t.db")
    yield tmp_path / "audit", conn
    conn.close()


def test_an_intact_chain_ingests_clean_and_verifies_clean(stores):
    directory, conn = stores
    lines = _chained([_rec("s1"), _rec("s2"), _rec("s3")])
    (directory / "gateway-20260828.jsonl").write_text("\n".join(lines) + "\n")

    assert audit_mod.ingest(conn)["chain_breaks"] == 0
    assert audit_mod.verify_chain(conn) == []


def test_an_edited_middle_line_is_named_by_file_and_line(stores):
    directory, conn = stores
    lines = _chained([_rec("s1"), _rec("s2"), _rec("s3")])
    doctored = json.loads(lines[1])
    doctored["decision"] = "deny"          # history, quietly rewritten
    lines[1] = json.dumps(doctored, separators=(",", ":"))
    (directory / "gateway-20260828.jsonl").write_text("\n".join(lines) + "\n")

    findings = audit_mod.verify_chain(conn)
    assert findings and "gateway-20260828.jsonl:3" in findings[0], (
        f"the line AFTER the edit no longer names its parent — got {findings}")
    assert audit_mod.ingest(conn)["chain_breaks"] >= 1


def test_a_full_forward_rewrite_disagrees_with_the_anchor(stores):
    """The capable attacker: rewrite line 2 and recompute every hash to the end."""
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    path.write_text("\n".join(_chained([_rec("s1"), _rec("s2"), _rec("s3")])) + "\n")
    assert audit_mod.ingest(conn)["chain_breaks"] == 0     # the anchor is stamped here

    rewritten = _chained([_rec("s1"), _rec("s2", decision="deny"), _rec("s3")])
    path.write_text("\n".join(rewritten) + "\n")
    assert audit_mod.verify_chain(conn) != [], "an internally-consistent rewrite passed"
    assert audit_mod.ingest(conn)["chain_breaks"] >= 1


def test_deleting_a_whole_day_breaks_the_next_days_first_line(stores):
    directory, conn = stores
    day1 = _chained([_rec("s1"), _rec("s2")])
    day2 = _chained([_rec("s3")], start=_h(day1[-1]))
    (directory / "gateway-20260827.jsonl").write_text("\n".join(day1) + "\n")
    (directory / "gateway-20260828.jsonl").write_text("\n".join(day2) + "\n")
    assert audit_mod.verify_chain(conn) == []

    (directory / "gateway-20260827.jsonl").unlink()
    findings = audit_mod.verify_chain(conn)
    assert findings and "gateway-20260828.jsonl:1" in findings[0], (
        "a purged day must break the survivor's first link")


def test_lines_from_before_the_chain_verify_nothing_and_break_nothing(stores):
    """The shipped history: every line written before the chain carries no `prev`."""
    directory, conn = stores
    legacy = json.dumps(_rec("s0"), separators=(",", ":"))
    chained = _chained([_rec("s1")], start=_h(legacy))
    (directory / "gateway-20260828.jsonl").write_text(legacy + "\n" + chained[0] + "\n")

    assert audit_mod.verify_chain(conn) == []
    assert audit_mod.ingest(conn)["chain_breaks"] == 0


def test_ingest_writes_the_anchor_file_the_agent_cannot_reach(stores):
    """The verified head lands in `ledger_anchor`'s own file too, not only in `audit_cursor` — the row the agent's own `/data` mount sits beside."""
    directory, conn = stores
    lines = _chained([_rec("s1"), _rec("s2")])
    path = directory / "gateway-20260828.jsonl"
    path.write_text("\n".join(lines) + "\n")

    audit_mod.ingest(conn)

    anchor = json.loads(ledger_anchor.anchor_path(audit_mod.audit_dir()).read_text(encoding="utf-8"))
    entry = anchor[str(path)]
    assert entry["lines_read"] == 2
    assert entry["head_hash"] == _h(lines[-1])
    assert entry["file"] == str(path)


def test_a_disagreement_between_the_anchor_file_and_the_cursor_is_its_own_break(stores):
    """The file and the row are two copies of the same fact, written in the same fold."""
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    path.write_text("\n".join(_chained([_rec("s1"), _rec("s2")])) + "\n")
    audit_mod.ingest(conn)
    assert audit_mod.verify_chain(conn) == []

    # THE AGENT'S OWN REACH: rewrite only the SQLite side, exactly what a process holding
    # `/data` read-write and nothing else could do to this ledger's external anchor.
    conn.execute("UPDATE audit_cursor SET head_hash = ? WHERE file = ?",
                 ("0" * 64, str(path)))
    conn.commit()

    findings = audit_mod.verify_chain(conn)
    assert any("anchor and cursor disagree" in f for f in findings), findings


def test_the_anchor_file_missing_falls_back_to_the_cursor_alone(stores, monkeypatch):
    """Measured in this lane: `web`'s own `/audit` mount is `:ro` in the split deployment, so `ledger_anchor.write_anchors` can legitimately never land there."""
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    path.write_text("\n".join(_chained([_rec("s1"), _rec("s2")])) + "\n")

    monkeypatch.setattr(ledger_anchor, "write_anchors", lambda directory, anchors: None)
    assert audit_mod.ingest(conn)["chain_breaks"] == 0
    assert not ledger_anchor.anchor_path(audit_mod.audit_dir()).exists()
    assert audit_mod.verify_chain(conn) == []

    rewritten = _chained([_rec("s1"), _rec("s2", decision="deny")])
    path.write_text("\n".join(rewritten) + "\n")
    assert audit_mod.verify_chain(conn) != [], (
        "with no anchor file, the cursor's own anchor must still catch the rewrite")


def test_a_detected_rewrite_stays_reported_after_a_later_fold(stores):
    """534.1: `ingest` used to re-stamp the anchor at the rewritten head on the very fold that caught a break, so `verify_chain` read clean again from the next fold on — the signal fired once and the rewrite was absorbed."""
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    path.write_text("\n".join(_chained([_rec("s1"), _rec("s2"), _rec("s3")])) + "\n")
    assert audit_mod.ingest(conn)["chain_breaks"] == 0        # the anchor is stamped clean here

    rewritten = _chained([_rec("s1"), _rec("s2", decision="deny"), _rec("s3")])
    path.write_text("\n".join(rewritten) + "\n")
    assert audit_mod.ingest(conn)["chain_breaks"] >= 1         # the fold that catches it

    first = audit_mod.verify_chain(conn)
    assert any("a rewrite was detected" in f for f in first), (
        f"the fold that caught the rewrite did not record it durably: {first}")

    # A SECOND, UNEVENTFUL FOLD: nothing about the file changes, and the cursor already
    # agrees with the doctored head — the old bug's own blind spot.
    second_ingest = audit_mod.ingest(conn)
    second = audit_mod.verify_chain(conn)
    assert any("a rewrite was detected" in f for f in second), (
        f"the rewrite stopped being reported one fold later: ingest={second_ingest} "
        f"findings={second}")


def test_a_broken_anchor_does_not_also_report_a_cursor_disagreement(stores):
    """Once a file's anchor carries `broken`, its lines_read/head_hash stay frozen while the SQLite cursor keeps advancing (`_advance`'s behaviour is deliberately unchanged), so `disagreements()` fired on every later call beside the durable `broken` finding and the walk's own per-line one — three messages naming one event, with the middle one reading as a second, unrelated break."""
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    path.write_text("\n".join(_chained([_rec("s1"), _rec("s2"), _rec("s3")])) + "\n")
    assert audit_mod.ingest(conn)["chain_breaks"] == 0

    rewritten = _chained([_rec("s1"), _rec("s2", decision="deny"), _rec("s3")])
    path.write_text("\n".join(rewritten) + "\n")
    audit_mod.ingest(conn)

    findings = audit_mod.verify_chain(conn)
    assert sum("a rewrite was detected" in f for f in findings) == 1, findings
    assert not any("anchor and cursor disagree" in f for f in findings), (
        f"a broken anchor also reported a cursor disagreement: {findings}")


def test_an_unreadable_anchor_is_its_own_finding_not_a_fresh_install(stores):
    """534.2: `read_anchors` used to answer a present-but-corrupt `anchor.json` exactly as it answers a missing one (`{}`), so verification silently fell back to the SQLite cursor — the agent-writable copy — with nothing said about it."""
    directory, conn = stores
    anchor_path = ledger_anchor.anchor_path(directory)
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    anchor_path.write_text("{not json", encoding="utf-8")

    with pytest.raises(ledger_anchor.AnchorUnreadable):
        ledger_anchor.read_anchors(directory)

    findings = audit_mod.verify_chain(conn)
    assert any("present but unreadable" in f and "SQLite cursor" in f for f in findings), findings


@pytest.mark.parametrize("body", ['{"gw.log": "not-a-dict"}', '{"gw.log": 5}', '{"gw.log": null}',
                                  '{"gw.log": [1]}'])
def test_an_anchor_entry_that_is_not_an_object_is_unreadable_and_names_its_key(stores, body):
    """Valid JSON of the wrong shape meets the same bar as invalid JSON."""
    directory, conn = stores
    anchor_path = ledger_anchor.anchor_path(directory)
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    anchor_path.write_text(body, encoding="utf-8")

    with pytest.raises(ledger_anchor.AnchorUnreadable, match="gw.log"):
        ledger_anchor.read_anchors(directory)

    findings = audit_mod.verify_chain(conn)
    assert any("present but unreadable" in f for f in findings), findings


def test_ingest_recovers_an_unreadable_anchor_rather_than_overwriting_it_silently(stores):
    """534.2's other half: `ingest` must not silently replace a corrupt `anchor.json` with a fresh, clean one."""
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    path.write_text("\n".join(_chained([_rec("s1")])) + "\n")

    anchor_path = ledger_anchor.anchor_path(directory)
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    anchor_path.write_text("{not json", encoding="utf-8")

    audit_mod.ingest(conn)

    moved_aside = list(directory.glob("anchor.json.unreadable-*"))
    assert moved_aside, "the corrupt anchor was not kept aside for inspection"
    assert json.loads(anchor_path.read_text(encoding="utf-8")), (
        "ingest must still write a usable anchor.json after recovering from one it could not read")

    findings = audit_mod.verify_chain(conn)
    assert any("was unreadable and was replaced" in f for f in findings), findings

    # STAYS REPORTED, the same durability as a detected rewrite.
    audit_mod.ingest(conn)
    assert any("was unreadable and was replaced" in f for f in audit_mod.verify_chain(conn))


def test_a_detected_break_survives_a_failed_anchor_write(stores, monkeypatch):
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    path.write_text("\n".join(_chained([_rec("s1"), _rec("s2"), _rec("s3")])) + "\n")
    assert audit_mod.ingest(conn)["chain_breaks"] == 0        # the anchor is stamped clean here

    anchor_path = ledger_anchor.anchor_path(directory)
    before_break = anchor_path.read_text(encoding="utf-8")   # the clean, pre-break stamp

    rewritten = _chained([_rec("s1"), _rec("s2", decision="deny"), _rec("s3")])
    path.write_text("\n".join(rewritten) + "\n")

    original_write = ledger_anchor.write_anchors
    monkeypatch.setattr(ledger_anchor, "write_anchors", lambda directory, anchors: None)
    first = audit_mod.ingest(conn)          # the fold that catches it; its anchor write fails
    assert first["chain_breaks"] >= 1
    assert anchor_path.read_text(encoding="utf-8") == before_break, (
        "fixture: the patched write_anchors must not have changed the file on disk")

    monkeypatch.setattr(ledger_anchor, "write_anchors", original_write)
    second = audit_mod.ingest(conn)         # a clean fold: nothing new to catch, write restored

    findings = audit_mod.verify_chain(conn)
    assert any("a rewrite was detected" in f for f in findings), (
        f"the break was lost when the anchor write that would have recorded it failed: "
        f"first={first} second={second} findings={findings}")


def test_an_unreadable_anchor_is_copied_aside_never_renamed(stores):
    """553.2: the corrupt `anchor.json` must stay at its own path until `write_anchors` installs the replacement."""
    directory, conn = stores
    anchor_path = ledger_anchor.anchor_path(directory)
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    anchor_path.write_text("{not json", encoding="utf-8")

    anchors, recovered = ledger_anchor.load_or_recover(directory)
    assert recovered is True
    assert anchor_path.read_text(encoding="utf-8") == "{not json", (
        "the original was moved rather than copied — the next fold has nothing to recover")
    assert list(directory.glob("anchor.json.unreadable-*")), (
        "no copy of the corrupt anchor was kept aside"
    )


def test_an_unreadable_anchor_survives_a_failed_replacement_write(stores, monkeypatch):
    """553.2's regression test: the replacement write fails (the original stays corrupt), then a successful fold still reports 'was unreadable and was replaced' — durable via the SQLite cursor copy even before, and via the file copy once the write finally lands."""
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    path.write_text("\n".join(_chained([_rec("s1")])) + "\n")

    anchor_path = ledger_anchor.anchor_path(directory)
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    anchor_path.write_text("{not json", encoding="utf-8")

    original_write = ledger_anchor.write_anchors
    monkeypatch.setattr(ledger_anchor, "write_anchors", lambda directory, anchors: None)
    audit_mod.ingest(conn)                  # the fold that finds it; the replacement write fails

    assert anchor_path.read_text(encoding="utf-8") == "{not json", (
        "a failed replacement write must leave the corrupt original exactly where it was")
    findings_after_failed_write = audit_mod.verify_chain(conn)
    assert any("was unreadable and was replaced" in f for f in findings_after_failed_write), (
        f"the fact was not durable before the file copy ever got written: "
        f"{findings_after_failed_write}")

    monkeypatch.setattr(ledger_anchor, "write_anchors", original_write)
    audit_mod.ingest(conn)                  # the successful fold

    assert json.loads(anchor_path.read_text(encoding="utf-8")), (
        "a successful fold must still install a usable anchor.json")
    findings = audit_mod.verify_chain(conn)
    assert any("was unreadable and was replaced" in f for f in findings), findings


def test_a_persistent_unreadable_anchor_quarantines_only_once(stores, monkeypatch):
    """Naming the quarantine copy by `now_ms()` meant every ingest over the same corrupt bytes."""
    directory, conn = stores
    anchor_path = ledger_anchor.anchor_path(directory)
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    anchor_path.write_text("{not json", encoding="utf-8")

    monkeypatch.setattr(ledger_anchor, "write_anchors", lambda directory, anchors: None)
    audit_mod.ingest(conn)
    audit_mod.ingest(conn)

    assert anchor_path.read_text(encoding="utf-8") == "{not json", (
        "fixture: the patched write_anchors must not have changed the original")
    quarantined = list(directory.glob("anchor.json.unreadable-*"))
    assert len(quarantined) == 1, (
        f"two ingests over identical corrupt bytes left {len(quarantined)} quarantine "
        f"files instead of reusing one: {quarantined}")


def test_a_cursor_only_rewrite_finding_omits_the_missing_timestamp(stores):
    """When the durable finding comes only from the SQLite cursor copy (the file side never learned of it, e.g. a failed anchor write), `carried_findings` used to synthesize `detected_at` as `None` and print it literally — "on None" — rather than omitting the clause a timestamp-free record has nothing to fill in."""
    cursor_broken = {"some/path.jsonl": {"broken_at": 3, "broken_kind": "anchor-disagreement"}}
    findings = ledger_anchor.carried_findings({}, cursor_broken)
    assert any("a rewrite was detected" in f for f in findings), findings
    assert not any("on None" in f for f in findings), findings


def test_a_cursor_only_replaced_finding_uses_the_row_s_own_timestamp():
    cursor_broken = {ledger_anchor.ANCHOR_BASENAME: {"broken_kind": "replaced_unreadable",
                                                     "updated_at": 123456}}
    findings = ledger_anchor.carried_findings({}, cursor_broken)
    assert any("was unreadable and was replaced on 123456" in f for f in findings), findings


def test_read_anchors_recovers_from_invalid_utf8(stores):
    """553.3: `UnicodeDecodeError` is a `ValueError` and is not a `json.JSONDecodeError`, so the narrower catch let a `0xff` byte in `anchor.json` raise straight out of `read_anchors` rather than being recognised as an unreadable anchor."""
    directory, conn = stores
    anchor_path = ledger_anchor.anchor_path(directory)
    anchor_path.parent.mkdir(parents=True, exist_ok=True)
    anchor_path.write_bytes(b"\xff")

    with pytest.raises(ledger_anchor.AnchorUnreadable):
        ledger_anchor.read_anchors(directory)

    findings = audit_mod.verify_chain(conn)
    assert any("present but unreadable" in f for f in findings), findings


def test_the_two_writers_spell_genesis_identically():
    """One constant on each side of the language boundary."""
    go = Path("gateway/internal/audit/audit.go").read_text(encoding="utf-8")
    m = re.search(r'ChainGenesis = "([^"]+)"', go)
    assert m, "the Go side no longer declares ChainGenesis"
    assert m.group(1) == audit_mod.CHAIN_GENESIS


def test_an_execution_outcome_is_not_read_as_a_verdict(stores):
    """The gateway writes a second row when it runs a call it already allowed."""
    directory, conn = stores
    conn.execute(
        "INSERT INTO events (trace_id, span_id, ts, kind, tool, ns) "
        "VALUES ('t', 's1', 1, 'tool_call', 'Bash', 'work')")
    conn.commit()

    allowed = _rec("s1")
    outcome = {**_rec("s1", decision="executed"), "rule": "broker-dispatch",
               "exit_code": 0, "reason": "the command ran"}
    lines = _chained([allowed, outcome])
    (directory / "gateway-20260828.jsonl").write_text("\n".join(lines) + "\n")

    summary = audit_mod.ingest(conn)
    assert summary["executed"] == 1, (
        "the outcome row was not recognised as one, so it was folded into the verdict")

    row = conn.execute(
        "SELECT allowed, status FROM events WHERE span_id = 's1'").fetchone()
    assert row["allowed"] == 1 and row["status"] == "ok", (
        f"the row reporting that an allowed command RAN left the call marked {dict(row)} — "
        f"an execution is being read as a refusal")


# ----------------------------------- an agent-side cursor jump is a break, never a skip --

def _jumped_cursor(stores, *, lines_read: int, head):
    """Two lines ingested and anchored, two more appended and not yet ingested, then the cursor rewritten the way a process holding `/data` read-write could rewrite it."""
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    every = _chained([_rec("s1"), _rec("s2"), _rec("s3"), _rec("s4")])
    path.write_text("\n".join(every[:2]) + "\n")
    assert audit_mod.ingest(conn)["chain_breaks"] == 0
    path.write_text("\n".join(every) + "\n")
    conn.execute("UPDATE audit_cursor SET lines_read = ?, head_hash = ? WHERE file = ?",
                 (lines_read, head, str(path)))
    conn.commit()
    return path, conn


@pytest.mark.parametrize("head", [None, "0" * 64], ids=["head-nulled", "head-forged"])
def test_a_cursor_jumped_forward_is_a_break_and_the_skipped_lines_are_applied(stores, head):
    """Wall. `UPDATE audit_cursor SET lines_read = 4` left lines 3 and 4 never `_apply`'d and the fold stamped the true head with no note."""
    path, conn = _jumped_cursor(stores, lines_read=4, head=head)

    summary = audit_mod.ingest(conn)

    assert summary["allowed"] == 2, (
        f"measured the lines applied after a cursor jump to line 4: {summary['allowed']} "
        f"of the 2 the jump skipped")
    row = conn.execute("SELECT broken_at, broken_kind FROM audit_cursor WHERE file = ?",
                       (str(path),)).fetchone()
    assert row[1] == "cursor-disagreement" and row[0] == 3, (
        f"measured the break recorded for a cursor that disagrees with the anchor: {tuple(row)}")
    assert summary["chain_breaks"] >= 1


def test_a_nulled_head_with_lines_read_is_a_break_even_with_no_anchor_entry(stores):
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    path.write_text("\n".join(_chained([_rec("s1"), _rec("s2")])) + "\n")
    audit_mod.ingest(conn)
    (directory / "anchor.json").unlink()
    conn.execute("UPDATE audit_cursor SET head_hash = NULL WHERE file = ?", (str(path),))
    conn.commit()

    audit_mod.ingest(conn)

    kind = conn.execute("SELECT broken_kind FROM audit_cursor WHERE file = ?",
                        (str(path),)).fetchone()[0]
    assert kind == "cursor-disagreement", (
        f"measured the break kind for a NULL head beside lines_read=2: {kind}")


def test_a_cursor_that_agrees_with_the_anchor_records_nothing(stores):
    """NEGATIVE CONTROL: an ordinary second fold over appended lines is not a break."""
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    every = _chained([_rec("s1"), _rec("s2"), _rec("s3")])
    path.write_text("\n".join(every[:2]) + "\n")
    audit_mod.ingest(conn)
    path.write_text("\n".join(every) + "\n")

    summary = audit_mod.ingest(conn)

    assert summary["chain_breaks"] == 0 and summary["allowed"] == 1, summary
    assert conn.execute("SELECT broken_kind FROM audit_cursor WHERE file = ?",
                        (str(path),)).fetchone()[0] is None


def test_a_failed_anchor_write_leaves_no_break_and_heals_on_the_next_fold(stores, monkeypatch):
    """One failed best-effort `write_anchors` leaves the cursor ahead of the anchor with the true head."""
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    every = _chained([_rec("s1"), _rec("s2"), _rec("s3")])
    path.write_text("\n".join(every[:2]) + "\n")
    audit_mod.ingest(conn)
    path.write_text("\n".join(every) + "\n")
    real = ledger_anchor.write_anchors
    monkeypatch.setattr(ledger_anchor, "write_anchors", lambda directory, anchors: None)
    audit_mod.ingest(conn)
    monkeypatch.setattr(ledger_anchor, "write_anchors", real)

    summary = audit_mod.ingest(conn)

    assert summary["chain_breaks"] == 0, (
        f"measured breaks on the fold after a failed anchor write: {summary['chain_breaks']}")
    assert audit_mod.verify_chain(conn) == []
    assert conn.execute("SELECT broken_kind FROM audit_cursor WHERE file = ?",
                        (str(path),)).fetchone()[0] is None


def test_a_cursor_behind_the_anchor_with_its_true_head_is_not_a_break(stores):
    """The anchor is ahead, the cursor holds the earlier true head."""
    directory, conn = stores
    path = directory / "gateway-20260828.jsonl"
    every = _chained([_rec("s1"), _rec("s2"), _rec("s3")])
    path.write_text("\n".join(every[:2]) + "\n")
    audit_mod.ingest(conn)
    first = conn.execute("SELECT head_hash FROM audit_cursor").fetchone()[0]
    path.write_text("\n".join(every) + "\n")
    audit_mod.ingest(conn)
    conn.execute("UPDATE audit_cursor SET lines_read = 2, head_hash = ? WHERE file = ?",
                 (first, str(path)))
    conn.commit()

    summary = audit_mod.ingest(conn)

    assert summary["chain_breaks"] == 0, summary
    assert audit_mod.verify_chain(conn) == []


# A Go-written row can hold U+0085 raw, which `str.splitlines()` would cut at: lines are split on "\n" only.
def test_a_row_holding_a_nel_or_a_line_separator_is_one_line(stores):
    directory, conn = stores
    records = [_rec("s1"), {**_rec("s2"), "reason": "a\u0085b\u2028c\u2029d\x0be\x1cf"}, _rec("s3")]
    lines, prev = [], audit_mod.CHAIN_GENESIS
    for rec in records:
        line = json.dumps({**rec, "prev": prev}, separators=(",", ":"), ensure_ascii=False)
        lines.append(line)
        prev = _h(line)
    (directory / "gateway-20260828.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    summary = audit_mod.ingest(conn)
    assert summary["chain_breaks"] == 0 and summary["lines"] == 3, summary
    assert audit_mod.verify_chain(conn) == []


# A fragment torn inside a multi-byte character hashes as one U+FFFD; `gateway/internal/audit`
# pins the same hex (`TestAFragmentTornInsideACharacter...`), so change neither side alone.
EM_DASH_FRAGMENT = b'{"reason":"a \xe2\x80'
EM_DASH_FRAGMENT_HASH = "2db3bfd695fd7ff4ff9dbc32cd6ef2be8339aa56298def05b502e999c1936297"


def test_the_fragment_hash_the_gateway_pins_is_the_one_the_verifier_computes():
    decoded = EM_DASH_FRAGMENT.decode("utf-8", errors="replace")
    assert audit_mod._line_hash(decoded) == EM_DASH_FRAGMENT_HASH


def test_a_row_chained_to_a_fragment_torn_inside_a_character_verifies(stores):
    directory, conn = stores
    first = _chained([_rec("s1")])[0]
    row = json.dumps({**_rec("s2"), "prev": EM_DASH_FRAGMENT_HASH}, separators=(",", ":"))
    (directory / "gateway-20260828.jsonl").write_bytes(
        first.encode() + b"\n" + EM_DASH_FRAGMENT + b"\n" + row.encode() + b"\n")

    assert audit_mod.ingest(conn)["chain_breaks"] == 0
    assert audit_mod.verify_chain(conn) == []

