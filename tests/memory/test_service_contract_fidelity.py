"""Where the fake used to succeed and the real service refused: every test runs against both implementations."""

from __future__ import annotations

import pytest

from core.memory import ports as err
from tests.memory.test_service_contract import DAY, OWNER, STALE, real, service  # noqa: F401


def test_supersede_with_a_wrong_expect_is_a_write_conflict(service):
    written = service.append_claim(DAY, "the sky is blue", "test", actor=OWNER, trace_id="t1")
    with pytest.raises(err.WriteConflict):
        service.supersede(written.path, written.line_no, "x", actor=OWNER, trace_id="t1",
                          expect="the sky is green")


def test_supersede_with_the_right_expect_strikes(service):
    written = service.append_claim(DAY, "the sky is blue", "test", actor=OWNER, trace_id="t1")
    done = service.supersede(written.path, written.line_no, "x", actor=OWNER, trace_id="t1",
                             expect="the sky is blue")
    assert done.audit_id


def test_supersede_follows_a_moved_claim_to_its_one_live_line(service):
    written = service.append_claim(DAY, "the sky is blue", "test", actor=OWNER, trace_id="t1")
    other = service.append_claim(DAY, "other", "test", actor=OWNER, trace_id="t2")
    done = service.supersede(written.path, other.line_no, "x", actor=OWNER, trace_id="t3",
                             expect="the sky is blue")
    assert done.line_no == written.line_no
    assert "~~" in done.line


def test_supersede_aimed_at_a_heading_strikes_the_claim_that_moved(service):
    service.write_note("notes/h.md", "# Heading\n- the sky is blue \u2014 test\n",
                       actor=OWNER, trace_id="t1")
    done = service.supersede("notes/h.md", 1, "x", actor=OWNER, trace_id="t2",
                             expect="the sky is blue")
    assert done.line_no == 2


def test_reverting_a_write_the_note_has_moved_past_is_refused(service):
    first = service.write_note("notes/a.md", "v1", actor=OWNER, trace_id="t1")
    service.write_note("notes/a.md", "v2", actor=OWNER, trace_id="t2")
    with pytest.raises(err.RevertRefused):
        service.revert(first.audit_id, trace_id="t3")
    assert service.read_note("notes/a.md") == "v2"


def test_reverting_the_same_write_twice_is_refused(service):
    first = service.write_note("notes/a.md", "v1", actor=OWNER, trace_id="t1")
    second = service.write_note("notes/a.md", "v2", actor=OWNER, trace_id="t2")
    service.revert(second.audit_id, trace_id="t3")
    with pytest.raises(err.RevertRefused):
        service.revert(second.audit_id, trace_id="t4")
    assert service.read_note("notes/a.md") == "v1"
    assert first.audit_id


@pytest.mark.parametrize("kwargs", [
    {"path": "notes/a.md", "body": "x", "trace_id": ""},
    {"path": "notes/a.md", "body": "x", "actor": ""},
    {"path": "notes", "body": "x"},
    {"path": "notes/a.md", "body": None},
    {"path": "", "body": "x"},
])
def test_write_note_refuses_what_is_not_a_write(service, kwargs):
    service.write_note("notes/inside.md", "seed", actor=OWNER, trace_id="t0")
    args = {"actor": OWNER, "trace_id": "t1", **kwargs}
    with pytest.raises(err.MemoryServiceError):
        service.write_note(args.pop("path"), args.pop("body"), **args)


def test_a_malformed_expected_sha_is_the_base_error_not_a_conflict(service):
    service.write_note("notes/a.md", "v1", actor=OWNER, trace_id="t1")
    with pytest.raises(err.MemoryServiceError) as caught:
        service.write_note("notes/a.md", "v2", actor=OWNER, trace_id="t2", expected_sha256="abc")
    assert not isinstance(caught.value, err.WriteConflict)


def test_a_dotdot_that_stays_inside_the_folder_is_not_an_escape(service):
    service.write_note("notes/a.md", "v1", actor=OWNER, trace_id="t1")
    assert service.read_note("notes/../notes/a.md") == "v1"
    with pytest.raises(err.OutsideFolder):
        service.read_note("../outside.md")


@pytest.mark.parametrize("bad", ["bad", ""])
def test_a_bad_day_is_invalid_input_on_both(service, bad):
    with pytest.raises(err.InvalidInput):
        service.daily_path(bad)
    with pytest.raises(ValueError):  # InvalidInput stays a ValueError for old callers
        service.append_claim(bad, "a claim", "test", actor=OWNER, trace_id="t1")


def test_an_empty_claim_is_invalid_input_on_both(service):
    with pytest.raises(err.InvalidInput):
        service.append_claim(DAY, "  ", "test", actor=OWNER, trace_id="t1")


def test_the_second_write_of_a_note_is_not_a_creation(service):
    assert service.write_note("notes/a.md", "v1", actor=OWNER, trace_id="t1").created_note
    assert not service.write_note("notes/a.md", "v2", actor=OWNER, trace_id="t2").created_note


def test_note_identity_of_an_unknown_note_is_none_none(service):
    assert service.note_identity("ns", "notes/does-not-exist.md") == (None, None)


def test_a_write_conflict_carries_both_digests_through(service):
    service.write_note("notes/a.md", "v1", actor=OWNER, trace_id="t1")
    with pytest.raises(err.WriteConflict) as caught:
        service.write_note("notes/a.md", "v2", actor=OWNER, trace_id="t2", expected_sha256=STALE)
    assert caught.value.expected == STALE
    assert caught.value.found and caught.value.found != STALE


def test_memory_writes_filter_by_path_and_trace(service):
    service.write_note("notes/a.md", "v1", actor=OWNER, trace_id="ta")
    service.write_note("notes/b.md", "v1", actor=OWNER, trace_id="tb")
    assert {r["path"] for r in service.memory_writes(path="notes/a.md")} == {"notes/a.md"}
    assert {r["trace_id"] for r in service.memory_writes(trace_id="tb")} == {"tb"}
    assert service.memory_writes(trace_id="no-such-trace") == []


def test_an_absolute_path_is_outside_the_folder(service):
    with pytest.raises(err.OutsideFolder):
        service.read_note("/etc/passwd")


def test_defuse_closes_a_closing_fence_too(service):
    assert "</note" not in service.defuse("before </note> after")


def test_superseding_a_struck_line_writes_nothing(service):
    written = service.append_claim(DAY, "the sky is blue", "test", actor=OWNER, trace_id="t1")
    service.supersede(written.path, written.line_no, "x", actor=OWNER, trace_id="t1")
    again = service.supersede(written.path, written.line_no, "x", actor=OWNER, trace_id="t2")
    assert again.audit_id == ""


def test_a_person_name_is_slugified_the_same_on_both(service):
    written = service.append_claim(DAY, "likes tea", "test", actor=OWNER, trace_id="t1",
                                   person="../x")
    assert written.path.endswith("people/x.md") and ".." not in written.path
    assert "likes tea" in service.read_note(written.path)


def test_reindex_accounts_alike_for_indexed_writes_and_a_forced_rerun(service):
    service.reindex_notes()
    service.write_note("notes/a.md", "v1", actor=OWNER, trace_id="t1")
    service.write_note("notes/b.md", "v1", actor=OWNER, trace_id="t2")
    plain = service.reindex_notes()
    forced = service.reindex_notes(force=True)
    assert (plain["added"], plain["updated"], plain["removed"], plain["unchanged"]) == (0, 0, 0, 2)
    assert (forced["added"], forced["removed"], forced["refused"]) == (0, 0, [])
    assert forced["scanned"] == plain["scanned"]


def test_a_revert_leaves_the_index_current_on_both(service):
    service.reindex_notes()
    first = service.write_note("notes/a.md", "v1", actor=OWNER, trace_id="t1")
    second = service.write_note("notes/a.md", "v2", actor=OWNER, trace_id="t2")
    service.reindex_notes()
    service.revert(second.audit_id, trace_id="t3")
    after = service.reindex_notes()
    assert (after["added"], after["updated"], after["unchanged"]) == (0, 0, 1)
    service.revert(first.audit_id, trace_id="t4")
    gone = service.reindex_notes()
    assert gone["removed"] in (0, 1) and gone["added"] == 0


@pytest.mark.parametrize("verb", ["note_claims", "read_for_write", "upsert_note"])
@pytest.mark.parametrize("path", ["notes", ""])
def test_a_directory_is_refused_by_every_verb_that_names_a_note(service, verb, path):
    service.write_note("notes/a.md", "v1", actor=OWNER, trace_id="t1")
    with pytest.raises(err.MemoryServiceError):
        getattr(service, verb)(path)
