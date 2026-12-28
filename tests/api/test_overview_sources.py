"""`core/api/v1/overview_sources.py`: what the Overview route keeps between refetches, so that a page open while a run is busy does not re-read what has not changed."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from core.api.v1 import overview_sources as sources
from core.api.v1.overview_sources import AuditTail, FailureMemo, PluginHosts
from core.workload.lan import Lan

NOW = 1_800_000_000_000
DAY = 86_400_000
FILE = "gateway-20270115.jsonl"


def _line(span, at, decision="allow", **more):
    return json.dumps({"trace_id": "t", "span_id": span, "decision": decision, "ts_ms": at, **more}) + "\n"


def test_a_line_keeps_the_gateways_reason_how_long_it_took_and_whether_a_ticket_went_out_with_the_reason_cut_short(tmp_path):
    (tmp_path / FILE).write_text(_line("a", NOW - 1, reason="inside the workspace", latency_us=2100, ticket=True, rule="allowed")
                                 + _line("b", NOW - 1, reason="x" * (sources.REASON_CUT + 50)))
    a, b = reversed(AuditTail().lines(tmp_path, NOW - DAY)[0])
    assert (a["reason"], a["latency_us"], a["ticket"]) == ("inside the workspace", 2100, True)
    assert b["reason"] == "x" * sources.REASON_CUT


def test_only_the_words_that_repeat_are_interned_and_a_free_sentence_is_not_pinned_for_the_life_of_the_console(tmp_path):
    sentence = "that host is not on the allowlist, so " + "the call was refused " * 4
    (tmp_path / FILE).write_text(_line("a", NOW - 2, decision="deny", rule="egress-not-allowlisted", host="x.example", reason=sentence)
                                 + _line("b", NOW - 1, decision="deny", rule="egress-not-allowlisted", host="x.example", reason=sentence))
    b, a = AuditTail().lines(tmp_path, NOW - DAY)[0]
    assert a["rule"] is b["rule"] and a["host"] is b["host"] and a["decision"] is b["decision"], "the bounded words are stored once"
    assert a["reason"] == b["reason"] and a["reason"] is not b["reason"], "a reason is a sentence of the gateway's: each line holds its own, freed with the line"
    assert "reason" not in sources._REPEATED


def _parsed(monkeypatch):
    """How many lines the tail has parsed so far."""
    seen = []
    real = json.loads
    monkeypatch.setattr(sources.json, "loads", lambda raw: (seen.append(raw), real(raw))[1])
    return seen


def test_the_newest_lines_come_first_and_only_those_in_the_window(tmp_path):
    (tmp_path / FILE).write_text(_line("old", NOW - 2 * DAY) + _line("a", NOW - 3) + _line("b", NOW - 2) + _line("c", NOW - 1))
    got, partial = AuditTail().lines(tmp_path, NOW - DAY)
    assert [r["span_id"] for r in got] == ["c", "b", "a"] and partial is False


def test_a_line_keeps_only_what_the_page_uses_and_a_line_that_is_no_decision_is_not_kept(tmp_path):
    (tmp_path / FILE).write_text(
        _line("a", NOW - 1, host="x.example", input_digest="never kept", path="/never/kept", rule="web-fetch")
        + _line("note", NOW - 1, decision="something-new") + "not json at all\n" + json.dumps(["not", "an", "object"]) + "\n" + json.dumps({"decision": "allow", "span_id": "no-time"}) + "\n")
    got, _ = AuditTail().lines(tmp_path, NOW - DAY)
    assert got == [{"trace_id": "t", "span_id": "a", "decision": "allow", "ts_ms": NOW - 1, "host": "x.example", "rule": "web-fetch"}]


def test_a_second_read_parses_only_the_bytes_that_arrived_and_a_half_written_line_waits(tmp_path, monkeypatch):
    path = tmp_path / FILE
    path.write_text(_line("a", NOW - 5) + _line("b", NOW - 4))
    tail, parsed = AuditTail(), _parsed(monkeypatch)
    tail.lines(tmp_path, NOW - DAY)
    assert len(parsed) == 2
    tail.lines(tmp_path, NOW - DAY)
    assert len(parsed) == 2, "an unchanged file is not read again"
    with path.open("a") as out:
        out.write(_line("c", NOW - 3))
        out.write(_line("d", NOW - 2)[:20])
    got, _ = tail.lines(tmp_path, NOW - DAY)
    assert [r["span_id"] for r in got] == ["c", "b", "a"] and len(parsed) == 3
    with path.open("a") as out:
        out.write(_line("d", NOW - 2)[20:])
    got, _ = tail.lines(tmp_path, NOW - DAY)
    assert [r["span_id"] for r in got] == ["d", "c", "b", "a"] and len(parsed) == 4


def test_a_file_that_was_replaced_by_a_shorter_one_is_read_afresh(tmp_path):
    path = tmp_path / FILE
    path.write_text(_line("a", NOW - 5) + _line("b", NOW - 4) + _line("c", NOW - 3))
    tail = AuditTail()
    tail.lines(tmp_path, NOW - DAY)
    path.write_text(_line("z", NOW - 1))
    assert [r["span_id"] for r in tail.lines(tmp_path, NOW - DAY)[0]] == ["z"]


def test_a_file_that_was_replaced_by_a_longer_one_is_read_afresh_not_from_the_old_offset(tmp_path):
    """The same name with another inode and more bytes: reading on from the old offset would join the end of one file to the middle of another."""
    path = tmp_path / FILE
    path.write_text(_line("a", NOW - 5) + _line("b", NOW - 4))
    tail = AuditTail()
    tail.lines(tmp_path, NOW - DAY)
    other = tmp_path / "next"
    other.write_text("".join(_line(f"z{n}", NOW - 100 + n) for n in range(6)))
    os.replace(other, path)
    assert [r["span_id"] for r in tail.lines(tmp_path, NOW - DAY)[0]] == ["z5", "z4", "z3", "z2", "z1", "z0"]


def test_a_day_before_the_window_is_not_opened(tmp_path, monkeypatch):
    (tmp_path / "gateway-20270101.jsonl").write_text(_line("long-ago", NOW - 20 * DAY))
    (tmp_path / FILE).write_text(_line("a", NOW - 1))
    opened = []
    real = type(tmp_path).open
    monkeypatch.setattr(type(tmp_path), "open", lambda self, *a, **k: (opened.append(self.name), real(self, *a, **k))[1])
    AuditTail().lines(tmp_path, NOW - DAY)
    assert opened == [FILE]


def test_the_window_runs_back_over_the_two_files_a_local_day_touches(tmp_path):
    (tmp_path / "gateway-20270114.jsonl").write_text(_line("yesterday-early", NOW - DAY - 5) + _line("yesterday-late", NOW - DAY + 5))
    (tmp_path / FILE).write_text(_line("today", NOW - 1))
    got, partial = AuditTail().lines(tmp_path, NOW - DAY)
    assert [r["span_id"] for r in got] == ["today", "yesterday-late"] and partial is False


def test_past_the_cap_the_newest_are_kept_and_the_read_says_it_cut_the_window(tmp_path):
    (tmp_path / FILE).write_text("".join(_line(f"s{n}", NOW - 100 + n) for n in range(10)))
    got, partial = AuditTail(limit=4).lines(tmp_path, NOW - DAY)
    assert [r["span_id"] for r in got] == ["s9", "s8", "s7", "s6"] and partial is True
    # Exactly the cap, with nothing older in the window, is not a cut.
    (tmp_path / FILE).write_text("".join(_line(f"s{n}", NOW - 100 + n) for n in range(4)))
    assert AuditTail(limit=4).lines(tmp_path, NOW - DAY)[1] is False


def test_a_cut_that_took_only_lines_older_than_the_window_is_not_said(tmp_path):
    (tmp_path / FILE).write_text("".join(_line(f"old{n}", NOW - 2 * DAY + n) for n in range(6)) + "".join(_line(f"s{n}", NOW - 10 + n) for n in range(3)))
    got, partial = AuditTail(limit=4).lines(tmp_path, NOW - DAY)
    assert [r["span_id"] for r in got] == ["s2", "s1", "s0"] and partial is False


def test_a_missing_directory_or_an_unreadable_file_is_nothing_not_an_error(tmp_path):
    assert AuditTail().lines(tmp_path / "nowhere", NOW - DAY) == ([], False)
    (tmp_path / FILE).mkdir()
    assert AuditTail().lines(tmp_path, NOW - DAY) == ([], False)


def _store(root, specs):
    return SimpleNamespace(root=root, names=lambda: tuple(specs), spec=lambda name: specs[name], reads=[])


def test_a_plugins_spec_is_unsealed_once_until_its_file_changes(tmp_path):
    lan = (Lan("host-a.home.arpa", "10.123.0.5", 8006, "https", pin="sha256:" + "ab" * 32), Lan("host-b.home.arpa", "10.123.0.9", 22, "ssh"))
    specs = {"gmail": SimpleNamespace(egress=("gmail.googleapis.com",), secret_names=("token",), lan=lan), "files": None}
    for name in specs:
        (tmp_path / name).mkdir()
        (tmp_path / name / "spec.json").write_text("{}")
    asked = []
    store = SimpleNamespace(root=tmp_path, names=lambda: tuple(specs), spec=lambda name: (asked.append(name), specs[name])[1])
    held = PluginHosts()

    first = held.read(store)
    assert first == [{"name": "gmail", "title": "Gmail", "hosts": ["gmail.googleapis.com"], "secrets": ["token"], "lan": [
        {"host": "host-a.home.arpa", "address": "10.123.0.5", "port": 8006, "scheme": "https", "tls": "leaf", "pin": "sha256:" + "ab" * 32},
        {"host": "host-b.home.arpa", "address": "10.123.0.9", "port": 22, "scheme": "ssh", "tls": None, "pin": None}]},
        {"name": "files", "title": "Files", "hosts": [], "secrets": [], "lan": []}]
    held.read(store)
    assert asked == ["gmail", "files"]
    (tmp_path / "gmail" / "spec.json").write_text("{ }")
    specs["gmail"] = SimpleNamespace(egress=("gmail.googleapis.com", "oauth2.googleapis.com"), secret_names=(), lan=())
    assert held.read(store)[0]["hosts"] == ["gmail.googleapis.com", "oauth2.googleapis.com"]
    assert asked == ["gmail", "files", "gmail"]


def test_a_plugin_that_was_removed_is_forgotten_and_one_with_no_file_is_always_read(tmp_path):
    specs = {"gone": SimpleNamespace(egress=("a.example",), secret_names=(), lan=())}
    store = SimpleNamespace(root=tmp_path, names=lambda: tuple(specs), spec=lambda name: specs[name])
    held = PluginHosts()
    assert held.read(store)[0]["hosts"] == ["a.example"]
    specs.clear()
    assert held.read(store) == []
    assert held._seen == {}


def test_a_failed_answer_is_remembered_for_its_time_and_a_good_one_never_is(monkeypatch):
    """The broker can take its whole read timeout to fail, so a dead one costs one wait in the time."""
    clock = [100.0]
    monkeypatch.setattr(sources.time, "monotonic", lambda: clock[0])
    asked = []

    def broker():
        asked.append(clock[0])
        return None if len(asked) == 1 else [f"room-{len(asked)}"]

    held = FailureMemo(5.0)
    assert held.get(broker) is None and held.get(broker) is None and len(asked) == 1, "the failure is held: a dead broker is asked once in the time"
    clock[0] += 5.1
    assert held.get(broker) == ["room-2"] and held.get(broker) == ["room-3"] and len(asked) == 3, "a good answer is asked for again at once"


def test_a_window_of_the_day_is_asked_once_in_its_time_and_again_for_another_day_and_a_failure_is_held_apart(monkeypatch):
    """The page refetches on every frame of a live run and every refetch wants the same day."""
    clock = [100.0]
    monkeypatch.setattr(sources.time, "monotonic", lambda: clock[0])
    asked: list = []

    def made(answer):
        def make():
            asked.append(clock[0])
            return answer(len(asked))
        return make

    held = sources.Window(2.0, 5.0)
    assert held.get("monday", made(lambda n: f"rows-{n}")) == "rows-1" and held.get("monday", made(lambda n: f"rows-{n}")) == "rows-1" and len(asked) == 1
    assert held.get("tuesday", made(lambda n: f"rows-{n}")) == "rows-2", "another window is another question"
    clock[0] += 2.1
    assert held.get("tuesday", made(lambda n: f"rows-{n}")) == "rows-3", "an answer is kept for its time and no longer"
    clock[0] += 2.1
    assert held.get("tuesday", made(lambda n: None)) is None and len(asked) == 4
    clock[0] += 2.1
    assert held.get("tuesday", made(lambda n: f"rows-{n}")) is None and len(asked) == 4, "a failure is not asked again for the failure time"
    clock[0] += 3.0
    assert held.get("tuesday", made(lambda n: f"rows-{n}")) == "rows-5"


HOUR = 3_600_000


def test_a_line_older_than_the_hour_is_kept_as_what_the_days_reads_use_and_the_hours_are_kept_whole(tmp_path):
    """The day's hosts, a silent call's verdict and what the day reached read the host, decision, rule, time."""
    (tmp_path / FILE).write_text(_line("old", NOW - 3 * HOUR, decision="deny", rule="egress-not-allowlisted", host="x.example", tool="web_fetch", reason="not on the list",
                                       latency_us=90, ticket=False)
                                 + json.dumps({"trace_id": "t", "tool_use_id": "used", "decision": "executed", "ts_ms": NOW - 3 * HOUR + 1, "rule": "broker-fetched"}) + "\n"
                                 + _line("went", NOW - 3 * HOUR + 2, decision="allow", rule="web-fetch", host="z.example", reason="inside the workspace", latency_us=7, ticket=True)
                                 + _line("new", NOW - 1, decision="allow", rule="web-fetch", host="y.example", reason="inside", latency_us=5, ticket=True))
    got, _ = AuditTail().lines(tmp_path, NOW - DAY, full_since_ms=NOW - HOUR)
    new, went, used, old = got
    assert dict(new) == {"trace_id": "t", "span_id": "new", "decision": "allow", "rule": "web-fetch", "host": "y.example", "ts_ms": NOW - 1, "reason": "inside", "latency_us": 5, "ticket": True}
    assert dict(old) == {"trace_id": "t", "span_id": "old", "decision": "deny", "rule": "egress-not-allowlisted", "host": "x.example", "ts_ms": NOW - 3 * HOUR, "tool": "web_fetch",
                         "reason": "not on the list", "latency_us": 90, "ticket": False}, "a refusal keeps the reason it gave, and a ticket that did not go out says so"
    assert dict(went) == {"trace_id": "t", "span_id": "went", "decision": "allow", "rule": "web-fetch", "host": "z.example", "ts_ms": NOW - 3 * HOUR + 2, "latency_us": 7, "ticket": True}
    assert (went.get("reason"), went.get("nothing")) == (None, None) and old.get("host", "x") == "x.example"
    assert (used.get("span_id"), used.get("tool_use_id")) == ("used", None) and used["decision"] == "executed" and "reason" not in used and len(used) == 5
    with pytest.raises(KeyError):
        went["reason"]


def test_a_line_slimmed_past_the_hour_joins_a_span_as_it_would_whole_never_reading_a_ticket_that_went_out_as_one_that_did_not(tmp_path):
    """The decision line is stamped when the sentinel ruled and the span by when its call ended, so a call that ran an hour is joined to a line the page has already slimmed."""
    from core.views.reads import overview

    line = {"trace_id": "t", "span_id": "s", "decision": "allow", "rule": "plugin-allow", "host": "h.example", "ts_ms": NOW - 3 * HOUR, "reason": "inside", "latency_us": 40, "ticket": True}
    (tmp_path / FILE).write_text(json.dumps(line) + "\n")
    (slim,), _ = AuditTail().lines(tmp_path, NOW - DAY, full_since_ms=NOW - HOUR)
    assert isinstance(slim, sources.Slim)
    kept = overview._audited([slim], {("t", "s")})[("t", "s", "allow")]
    whole = overview._audited([line], {("t", "s")})[("t", "s", "allow")]
    assert (kept["ticket"], kept["sentinel_us"], kept["rule"], kept["host"], kept["sentinel_at"]) == (True, 40, "plugin-allow", "h.example", NOW - 3 * HOUR)
    assert whole["reason"] == "inside" and kept["reason"] is None, "the sentence is let go and reads as not known, never as a different one"
    assert {key: kept[key] for key in kept if key != "reason"} == {key: whole[key] for key in whole if key != "reason"}


def test_a_day_bigger_than_the_cap_is_never_held_whole_while_it_is_read(tmp_path):
    """Four times the cap in a file: the newest cap are kept and the read says it cut, and what was held at the most while reading was a quarter past the cap, not the file."""
    import tracemalloc

    limit = 5000
    with (tmp_path / FILE).open("w", encoding="utf-8") as out:
        for n in range(4 * limit):
            out.write(_line(f"s{n:06d}" + "x" * 40, NOW - 5 * HOUR + n, host=f"h{n % 9}.example", reason="r" * 100, ticket=True, latency_us=3))
    tracemalloc.start()
    try:
        got, partial = AuditTail(limit=limit).lines(tmp_path, NOW - DAY, full_since_ms=NOW - HOUR)
        held, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert len(got) == limit and partial is True and got[0]["span_id"].startswith(f"s{4 * limit - 1:06d}") and got[-1]["span_id"].startswith(f"s{3 * limit:06d}")
    assert peak < 1.6 * held, f"held {held / 1e6:.2f} MB, peak {peak / 1e6:.2f} MB: the file was held, not the cap"


def test_a_line_that_ages_past_the_hour_between_two_reads_is_slimmed_where_it_lies(tmp_path):
    (tmp_path / FILE).write_text(_line("a", NOW - 10, reason="whole for now", latency_us=1))
    tail = AuditTail()
    (first,) = tail.lines(tmp_path, NOW - DAY, full_since_ms=NOW - HOUR)[0]
    assert first["reason"] == "whole for now"
    (later,) = tail.lines(tmp_path, NOW - DAY, full_since_ms=NOW + HOUR)[0]
    assert later.get("reason") is None and later["span_id"] == "a" and later["ts_ms"] == NOW - 10
    assert tail.lines(tmp_path, NOW - DAY)[0][0].get("reason") is None, "a line slimmed is slim: nothing asks for the sentence back"


def test_with_no_hour_named_every_line_is_whole_as_it_was(tmp_path):
    (tmp_path / FILE).write_text(_line("a", NOW - 3 * HOUR, reason="kept"))
    assert AuditTail().lines(tmp_path, NOW - DAY)[0][0]["reason"] == "kept"


def test_twenty_thousand_lines_of_the_day_are_held_in_under_ten_megabytes_at_every_moment_of_reading_them(tmp_path):
    """The gateway's own lines are what filled the console's memory: the reason (a sentence of up to 240 characters)."""
    import secrets
    import tracemalloc

    decisions = ("allow", "executed", "deny", "need_approval")
    with (tmp_path / FILE).open("w", encoding="utf-8") as out:
        for n in range(sources.AUDIT_LINES):
            out.write(json.dumps({"trace_id": secrets.token_hex(16), "span_id": secrets.token_hex(16), "decision": decisions[n % 4], "rule": "web-fetch", "host": f"host{n % 40}.example.com",
                                  "ts_ms": NOW - 5 * HOUR + n * 10, "tool": "web_fetch", "reason": "a sentence the gateway wrote about why it decided as it did, about a hundred characters long " + str(n),
                                  "latency_us": 90 + n % 7, "ticket": True, "input_digest": "d" * 200}) + "\n")
    tracemalloc.start()
    try:
        got, partial = AuditTail().lines(tmp_path, NOW - DAY, full_since_ms=NOW - HOUR)
        held, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert len(got) == sources.AUDIT_LINES and partial is False
    assert peak < 10_000_000 and held < 10_000_000, f"held {held / 1e6:.1f} MB, peak {peak / 1e6:.1f} MB"


@pytest.mark.parametrize("name", ["AUDIT_LINES", "ROOMS_TTL_S", "WINDOW_TTL_S"])
def test_the_bounds_are_named_constants(name):
    assert getattr(sources, name) > 0
