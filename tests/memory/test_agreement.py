"""The agreement line: what the owner struck of curation's promotions."""

from __future__ import annotations

import os

import pytest

from tests.doubles import fresh_db
from core.memory.app import agreement as agreement_mod
from core.memory.adapters import folder
from core.memory.app import quality as quality_mod
from core.memory.adapters import writes as writes_mod
from core.types import now_ms
from tests.doubles import write_note

DAY_MS = 86_400_000
SRC = "curation, from memory/2026-10-05.md, 2026-10-05"


@pytest.fixture
def brain(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    (tmp_path / "audit").mkdir()
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()


def _append(conn, text, *, actor, source=SRC):
    written = folder.append_line(conn, folder.MEMORY_FILE, text, source, heading="# MEMORY",
                                 actor=actor, trace_id=f"t-{actor}")
    return written


def _strike(conn, line_no, why="", *, actor="owner"):
    return folder.supersede(conn, folder.MEMORY_FILE, line_no, why, actor=actor,
                            trace_id="t-strike")


def _ago(conn, audit_id, days):
    writes_mod.ingest_memory_writes(conn)
    conn.execute("UPDATE memory_writes SET intent_ms = ? WHERE audit_id = ?",
                 (now_ms() - int(days * DAY_MS), audit_id))
    conn.commit()


def _measure(conn, days=7):
    writes_mod.ingest_memory_writes(conn)
    return agreement_mod.compute(conn, days=days)


def test_a_promotion_the_owner_struck_is_counted_with_its_stated_reason(brain):
    _append(brain, "The owner works at Bramblewood.", actor="curation")
    kept = _append(brain, "The owner lives in Rockford.", actor="curation")
    _strike(brain, kept.line_no, "stale: moved in August", actor="owner")
    got = _measure(brain)
    assert got["promoted"] == 2
    assert got["struck"]["total"] == 1 and got["struck"]["stale"] == 1
    assert got["struck"]["wrong"] == got["struck"]["private"] == got["struck"]["unstated"] == 0
    assert "2 promoted, 1 struck by you (stale 1)" in got["line"]
    assert got["line"].startswith("curation agreement ")


def test_the_reason_is_split_wrong_stale_private_and_otherwise_unstated(brain):
    for text, why in (("The owner has a cat.", "wrong, no cat"),
                      ("The owner uses Vim.", "out of date"),
                      ("Sam is on holiday.", "private to Sam"),
                      ("The owner drives a Civic.", "")):
        row = _append(brain, text, actor="curation")
        _strike(brain, row.line_no, why, actor="owner:chat")
    struck = _measure(brain)["struck"]
    assert (struck["wrong"], struck["stale"], struck["private"], struck["unstated"]) == (1, 1, 1, 1)
    assert struck["total"] == 4


def test_the_owner_striking_the_owners_own_line_is_not_a_false_promotion(brain):
    own = _append(brain, "The owner prefers tea.", actor="owner", source="you, chat, 2026-10-05")
    _strike(brain, own.line_no, "wrong", actor="owner")
    got = _measure(brain)
    assert got["struck"]["total"] == 0 and got["promoted"] == 0


def test_a_strike_outside_the_window_is_not_counted(brain):
    row = _append(brain, "The owner has a boat.", actor="curation")
    struck = _strike(brain, row.line_no, "wrong", actor="owner")
    _ago(brain, struck.audit_id, 30)
    assert _measure(brain)["struck"]["total"] == 0
    assert _measure(brain, days=60)["struck"]["total"] == 1


def test_the_curator_striking_its_own_line_is_not_the_owners_disagreement(brain):
    row = _append(brain, "The owner works at Acme.", actor="curation")
    _strike(brain, row.line_no, "superseded by memory/2026-10-06.md", actor="curation")
    assert _measure(brain)["struck"]["total"] == 0


def test_an_owner_edit_or_removal_of_a_promoted_line_counts_as_replaced_or_removed(brain):
    _append(brain, "The owner works at Bramblewood Robotics.", actor="curation")
    _append(brain, "The owner owns a kayak.", actor="curation")
    body = folder.read(folder.MEMORY_FILE)
    after = body.replace("Bramblewood Robotics.", "Bramblewood Labs.").replace(
        f"- The owner owns a kayak. — {SRC}\n", "")
    from core.memory.adapters import safe_write as sw
    sha = sw.read_for_write(folder.MEMORY_FILE)[0]
    folder.write(brain, folder.MEMORY_FILE, after, actor="owner:api", trace_id="t-edit",
                 expected_sha256=sha)
    got = _measure(brain)
    assert got["struck"]["total"] == 2
    assert {item["kind"] for item in got["struck"]["items"]} == {"replaced", "removed"}


def test_an_owner_append_the_curator_had_evidence_for_is_a_miss(brain):
    write_note("memory/2026-10-05.md",
               "# 2026-10-05\n- The NAS is called wrenlow. — you, chat, 2026-10-05\n"
               "- The owner dislikes cilantro. — you, chat, 2026-10-05")
    _append(brain, "The owner enjoys hiking.", actor="curation")      # the pass that read the day
    _append(brain, "The owner dislikes cilantro", actor="owner:approved",
            source="you, chat, 2026-10-06")
    got = _measure(brain)
    assert got["misses"]["total"] == 1
    assert "1 of your own additions the curator had evidence for" in got["line"]


def test_an_owner_append_with_no_evidence_is_not_a_miss(brain):
    write_note("memory/2026-10-05.md", "# 2026-10-05\n- Nothing durable here. — you, chat, 2026-10-05")
    _append(brain, "The owner enjoys hiking.", actor="curation")
    _append(brain, "The owner plays cello", actor="owner", source="you, chat, 2026-10-06")
    assert _measure(brain)["misses"]["total"] == 0


def test_an_owner_append_of_a_day_no_pass_read_is_not_a_miss(brain):
    write_note("memory/2026-09-01.md", "# 2026-09-01\n- The owner plays cello. — you, chat, 2026-09-01")
    _append(brain, "The owner enjoys hiking.", actor="curation")      # read 2026-10-05 only
    _append(brain, "The owner plays cello", actor="owner", source="you, chat, 2026-10-06")
    assert _measure(brain)["misses"]["total"] == 0


def test_an_owner_append_of_what_the_curator_promoted_is_a_duplicate_not_a_miss(brain):
    write_note("memory/2026-10-05.md", "# 2026-10-05\n- The owner enjoys hiking. — you, chat, 2026-10-05")
    _append(brain, "The owner enjoys hiking.", actor="curation")
    _append(brain, "The owner enjoys hiking a lot", actor="owner", source="you, chat, 2026-10-06")
    assert _measure(brain)["misses"]["total"] == 0


def test_an_append_outside_the_window_is_not_a_miss(brain):
    write_note("memory/2026-10-05.md", "# 2026-10-05\n- The owner plays cello. — you, chat, 2026-10-05")
    _append(brain, "The owner enjoys hiking.", actor="curation")
    old = _append(brain, "The owner plays cello", actor="owner", source="you, chat, 2026-10-06")
    _ago(brain, old.audit_id, 30)
    assert _measure(brain)["misses"]["total"] == 0


def test_an_empty_window_still_says_so_in_one_line(brain):
    got = _measure(brain)
    assert got["promoted"] == 0 and got["struck"]["total"] == 0 and got["misses"]["total"] == 0
    assert got["line"].endswith("0 promoted, 0 struck by you, 0 of your own additions the curator had evidence for")


def test_the_window_comes_from_config_and_a_missing_key_names_itself(brain, monkeypatch, tmp_path):
    assert quality_mod.agreement_days() >= 1
    overlay = tmp_path / "overlay.json"
    overlay.write_text('{"memory": {"quality": {"agreement_days": 0}}}')
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(overlay))
    with pytest.raises(quality_mod.QualityConfigError, match="agreement_days"):
        quality_mod.agreement_days()
    shipped = tmp_path / "routing.json"
    shipped.write_text('{"memory": {}}')
    overlay.write_text("{}")
    monkeypatch.setenv("OPENASSIST_ROUTING_PATH", str(shipped))
    with pytest.raises(quality_mod.QualityConfigError, match="agreement_evidence_cover"):
        quality_mod.evidence_cover()


def test_f1_moving_or_retagging_a_curator_line_is_not_a_strike(brain):
    from core.memory.adapters import safe_write as sw

    _append(brain, "The owner keeps bees.", actor="curation")
    for n in range(3):
        _append(brain, f"The owner owns item {n}.", actor="owner", source="you, chat, 2026-10-05")
    body = folder.read(folder.MEMORY_FILE).split("\n")
    moved = [body[0], *body[2:], body[1]]
    retag = "\n".join(moved).replace("2026-10-05.md, 2026-10-05", "2026-10-05.md, 2026-10-06")
    sha = sw.read_for_write(folder.MEMORY_FILE)[0]
    folder.write(brain, folder.MEMORY_FILE, retag, actor="owner:api", trace_id="t-move",
                 expected_sha256=sha)
    assert _measure(brain)["struck"]["total"] == 0


def test_f2_a_snapshot_restore_is_not_an_owner_strike(brain):
    from core.memory.adapters import safe_write as sw

    _append(brain, "The owner keeps bees.", actor="curation")
    sha = sw.read_for_write(folder.MEMORY_FILE)[0]
    folder.write(brain, folder.MEMORY_FILE, "# MEMORY\n", actor="owner:restore snap-1",
                 trace_id="t-restore", expected_sha256=sha)
    assert _measure(brain)["struck"]["total"] == 0


def test_f3_an_append_made_before_the_curator_read_the_day_is_not_a_miss(brain):
    write_note("memory/2026-10-05.md",
               "# 2026-10-05\n- The owner dislikes cilantro. — you, chat, 2026-10-05")
    early = _append(brain, "The owner dislikes cilantro", actor="owner",
                    source="you, chat, 2026-10-04")
    late = _append(brain, "The owner enjoys hiking.", actor="curation")
    _ago(brain, early.audit_id, 2)
    _ago(brain, late.audit_id, 1)
    assert _measure(brain)["misses"]["total"] == 0


def test_f4_a_short_append_does_not_match_a_longer_line_that_contains_it(brain):
    write_note("memory/2026-10-05.md",
               "# 2026-10-05\n- Sam, the owner's sister, lives in Rockford. — you, chat, 2026-10-05")
    _append(brain, "The owner enjoys hiking.", actor="curation")
    _append(brain, "Lives in Rockford", actor="owner", source="you, chat, 2026-10-06")
    assert _measure(brain)["misses"]["total"] == 0


def test_a_reason_word_inside_a_longer_word_does_not_count(brain):
    row = _append(brain, "The owner has a dog.", actor="curation")
    _strike(brain, row.line_no, "told me household", actor="owner")
    assert _measure(brain)["struck"]["unstated"] == 1


def test_an_unreadable_diff_is_counted_and_said(brain):
    row = _append(brain, "The owner has a dog.", actor="curation")
    writes_mod.ingest_memory_writes(brain)
    path = brain.execute("SELECT diff_path FROM memory_writes WHERE audit_id = ?",
                         (row.audit_id,)).fetchone()[0]
    import os
    os.remove(path)
    got = _measure(brain)
    assert got["unreadable"] == 1 and "(1 writes unreadable)" in got["line"]


def _diff_path(conn, audit_id):
    writes_mod.ingest_memory_writes(conn)
    return conn.execute("SELECT diff_path FROM memory_writes WHERE audit_id = ?",
                        (audit_id,)).fetchone()[0]


def _alter(path):
    """Change the retained diff's bytes without changing what it says, so only its hash differs."""
    with open(path, "a", encoding="utf-8", newline="") as handle:
        handle.write("\n")


def test_a_diff_that_fails_its_hash_check_is_counted_and_said_once(brain):
    row = _append(brain, "The owner has a dog.", actor="curation")
    _alter(_diff_path(brain, row.audit_id))
    got = _measure(brain)
    assert got["altered"] == 1 and got["unreadable"] == 0
    assert got["promoted"] == 1, "an altered diff is still the best evidence, not dropped"
    assert got["line"].count("(1 diffs altered)") == 1 and "unreadable" not in got["line"]


def test_an_unreadable_and_an_altered_diff_are_each_counted_once(brain):
    gone = _append(brain, "The owner has a dog.", actor="curation")
    changed = _append(brain, "The owner has a cat.", actor="curation")
    os.remove(_diff_path(brain, gone.audit_id))
    _alter(_diff_path(brain, changed.audit_id))
    got = _measure(brain)
    assert got["unreadable"] == 1 and got["altered"] == 1
    assert "(1 writes unreadable) (1 diffs altered)" in got["line"]


def test_unattended_promotions_the_owner_struck_are_counted_apart(brain):
    _append(brain, "The owner works at Bramblewood.", actor="curation:unattended")
    gone = _append(brain, "The owner lives in Rockford.", actor="curation:unattended")
    _append(brain, "The owner has a cat.", actor="curation")
    _strike(brain, gone.line_no, "wrong", actor="owner")
    got = _measure(brain)
    assert got["unattended"] == {"promoted": 2, "struck": 1}
    assert got["promoted"] == 3 and got["struck"]["total"] == 1
    assert "(2 unattended, 1 struck)" in got["line"]
