"""`core.views.reads` pinned: the read side of the event store, queries only, never a writer."""

from tests.doubles import fresh_db


def test_a_run_reports_how_much_of_its_context_the_brain_was(tmp_path, monkeypatch):
    """A representative question."""
    import json

    from core.views.reads import runs as reads_mod

    conn = fresh_db(tmp_path / "t.db")
    conn.execute(
        "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier, memory_used)"
        " VALUES ('t1', 'q', 'claude', 1, 'ok', 'work', 'cheap', ?)",
        (json.dumps([
            {"path": "a.md", "line_no": 3, "claim": "the fact of the matter",
             "bytes": 3000, "reason": "hit", "score": -1.2},
            # An item with no `bytes` at all — a pinned row carried from before the field existed, which
            # must not be sized by a guess.
            {"path": "gone.md", "line_no": 1, "claim": "a claim from a since-deleted file",
             "reason": "pinned"},
        ]),))
    conn.commit()

    run = reads_mod.run_tree(conn, "t1")

    sizes = [n["bytes"] for n in run["memory_notes"]]
    assert sizes == [3000, None], "an item with no bytes must not be sized by a guess"
    assert run["memory_bytes"] == 3000
    assert [n["note_id"] for n in run["memory_notes"]] == [None, None], 'a claim line is not a notes-table row'
    assert run["memory_notes"][0]["title"] == "the fact of the matter"
    assert run["memory_notes"][0]["reason"] == "hit"


def test_a_run_that_read_nothing_sizeable_reports_no_number(tmp_path):
    import json

    from core.views.reads import runs as reads_mod

    conn = fresh_db(tmp_path / "t.db")
    conn.execute(
        "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier, memory_used)"
        " VALUES ('t1', 'q', 'claude', 1, 'ok', 'work', 'cheap', ?)",
        (json.dumps([{"path": "gone.md", "line_no": 1, "claim": "a claim", "reason": "pinned"}]),))
    conn.commit()

    assert reads_mod.run_tree(conn, "t1")["memory_bytes"] is None


def test_a_memory_item_with_no_claim_titles_itself_by_path(tmp_path):
    """`MEMORY.md`'s own head item carries no claim text (it is a byte cut, not a claim line)."""
    import json

    from core.views.reads import runs as reads_mod

    conn = fresh_db(tmp_path / "t.db")
    conn.execute(
        "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier, memory_used)"
        " VALUES ('t1', 'q', 'claude', 1, 'ok', 'work', 'cheap', ?)",
        (json.dumps([{"path": "MEMORY.md", "line_no": 0, "claim": "", "bytes": 40,
                     "reason": "head"}]),))
    conn.commit()

    assert reads_mod.run_tree(conn, "t1")["memory_notes"][0]["title"] == "MEMORY.md"


def test_a_long_claim_titles_itself_cut(tmp_path):
    import json

    from core.views.reads import runs as reads_mod
    from core.views.reads.runs import _MEMORY_TITLE_CUT

    conn = fresh_db(tmp_path / "t.db")
    long_claim = "x" * (_MEMORY_TITLE_CUT + 40)
    conn.execute(
        "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier, memory_used)"
        " VALUES ('t1', 'q', 'claude', 1, 'ok', 'work', 'cheap', ?)",
        (json.dumps([{"path": "a.md", "line_no": 1, "claim": long_claim, "bytes": 10,
                     "reason": "hit"}]),))
    conn.commit()

    title = reads_mod.run_tree(conn, "t1")["memory_notes"][0]["title"]
    assert len(title) == _MEMORY_TITLE_CUT and title.endswith("…")


def _memwrite(conn, *, audit_id: str, ns: str, actor: str, intent_ms: int,
              committed_ms: int | None) -> None:
    """One `memory_writes` row, written at the table rather than through `safe_write`."""
    conn.execute(
        "INSERT INTO memory_writes (audit_id, ns, path, created_note, sha256_before, "
        "sha256_after, bytes_before, bytes_after, trace_id, actor, diff_path, diff_sha256, "
        "audit_path, intent_ms, committed_ms) "
        "VALUES (?, ?, 'note.md', 0, 'before', 'after', 10, 20, 'tr', ?, 'd.diff', 'ds', "
        "'a.jsonl', ?, ?)",
        (audit_id, ns, actor, intent_ms, committed_ms))


def test_a_torn_write_is_not_counted_as_a_changed_note_by_either_screen(tmp_path, monkeypatch):
    """The automation card and the brain card must count the same thing."""
    import json


    from core.views import reads as reads_mod
    from core.types import MEMORY_NS as ns
    from core.types import now_ms

    job = "curate-probe"
    now = now_ms()

    # A schedule of our own, so the pin does not depend on which jobs `config/schedule.json`
    # happens to carry today: renaming a real job must not silently empty this test.
    schedule = tmp_path / "schedule.json"
    schedule.write_text(json.dumps({"jobs": [
        {"name": job, "task": "curate", "every": "day", "at": "03:00", "tz": "UTC", "box": "console",
         "ns": ns, "enabled": True}]}), encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_SCHEDULE_PATH", str(schedule))

    db = tmp_path / "t.db"
    conn = fresh_db(db)
    _memwrite(conn, audit_id="landed", ns=ns, actor=f"job:{job}",
              intent_ms=now - 1000, committed_ms=now - 900)
    # The crash window: the intent is on record and the note on disk never moved.
    _memwrite(conn, audit_id="torn", ns=ns, actor=f"job:{job}",
              intent_ms=now - 500, committed_ms=None)
    conn.commit()

    card = next(j for j in reads_mod.schedule_dict(conn)["jobs"] if j["name"] == job)
    conn.close()

    assert card["writes_7d"] == 1, 'the write that did land must still be counted'


def test_the_week_ahead_is_computed_by_the_daemons_own_clock(monkeypatch):
    """The strip that fills the automations room's seven empty columns."""
    from dataclasses import replace

    from core.views.reads import schedule as reads_mod
    from core.jobs.scheduler.schedule import load_jobs, next_after
    from core.types import now_ms

    upcoming = reads_mod._upcoming(days=7)
    assert upcoming, "nothing is scheduled to fire in a week, on a schedule with daily jobs"

    horizon = now_ms() + 7 * 86_400_000
    assert all(now_ms() <= row["at_ms"] <= horizon for row in upcoming), (
        "an occurrence landed outside the window the strip claims to cover")
    assert upcoming == sorted(upcoming, key=lambda r: r["at_ms"]), "not in time order"

    jobs = {job.name: job for job in load_jobs()}
    named = {row["job"] for row in upcoming}
    assert all(jobs[name].enabled for name in named)

    # DISABLED JOBS ARE ABSENT, not greyed: "it would fire on Tuesday if it were on" is a sentence about a
    # hypothetical schedule, and the job card already reports `next_ms` as None for exactly this reason.
    victim = sorted(named)[0]
    monkeypatch.setattr(reads_mod, "running_jobs",
                        lambda: [replace(job, enabled=False) if job.name == victim else job
                                 for job in load_jobs()])
    without = reads_mod._upcoming(days=7)
    assert victim not in {row["job"] for row in without}, 'a job that is switched off still appears on the week ahead'
    assert without, "turning one job off emptied the whole strip"

    # And each first occurrence is the daemon's own answer, not a re-derivation.
    for name in named:
        first = min(r["at_ms"] for r in upcoming if r["job"] == name)
        assert first == next_after(jobs[name], now_ms())


def test_one_job_cannot_make_the_week_strip_unbounded():
    """A bound rather than a fit."""
    from core.views.reads import schedule as reads_mod

    upcoming = reads_mod._upcoming(days=365)
    counts: dict[str, int] = {}
    for row in upcoming:
        counts[row["job"]] = counts.get(row["job"], 0) + 1
    assert counts and max(counts.values()) <= reads_mod._UPCOMING_PER_JOB


def test_a_reopened_local_call_still_carries_the_local_marker(tmp_path):
    """`steps_of` re-derives `span_frame`'s shape from the stored rows, and `local` is part of that shape."""
    from core.views.reads import trace as trace_mod

    conn = fresh_db(tmp_path / "t.db")
    conn.execute(
        "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier, memory_used)"
        " VALUES ('t1', 'q', 'provider:ollama-local', 1, 'ok', 'work', 'cheap', NULL)")
    conn.execute(
        "INSERT INTO events (trace_id, span_id, ts, kind, provider, model, tool, allowed, "
        "latency_ms, tokens_in, tokens_out, input_summary, on_machine) "
        "VALUES ('t1', 's1', 2, 'model_call', 'ollama-local', 'qwen3:8b', NULL, 1, "
        "12, 10, 3, NULL, 1)")
    conn.execute(
        "INSERT INTO events (trace_id, span_id, ts, kind, provider, model, tool, allowed, "
        "latency_ms, tokens_in, tokens_out, input_summary) "
        "VALUES ('t1', 's2', 3, 'model_call', 'anthropic', 'opus', NULL, 1, "
        "12, 10, 3, NULL)")
    conn.commit()

    steps = trace_mod.steps_of(conn, "t1")["steps"]
    calls = [s for s in steps if s.get("kind") == "model_call"]
    assert calls[0].get("local") is True, (
        "a stored call answered on this machine must read back the same `local` marker "
        "the live frame carried")
    assert "local" not in calls[1], 'a cloud call is marked by the ABSENCE of the key'


def test_parked_runs_list_as_waiting_and_errors_stay_failed(tmp_path):
    """A run parked on a spec or an approval is `waiting` in the list and the counts."""
    from core.views.reads import runs as reads_mod
    from core.runs.states import run_state_counts

    conn = fresh_db(tmp_path / "t.db")
    for trace, status in (("t-appr", "needs_approval"), ("t-spec", "needs_spec"),
                          ("t-err", "error:rate_limited"), ("t-ok", "ok")):
        conn.execute(
            "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier)"
            " VALUES (?, 'q', 'claude', 1, ?, 'work', 'cheap')", (trace, status))
    conn.commit()

    def traces(state):
        return {r["trace_id"] for r in reads_mod.list_runs(conn, state=state)}

    assert traces("waiting") == {"t-appr", "t-spec"}, f"list_runs(state='waiting') returned {sorted(traces('waiting'))}"
    assert traces("failed") == {"t-err"}, f"list_runs(state='failed') returned {sorted(traces('failed'))}"
    counts = run_state_counts(conn)
    assert (counts["waiting"], counts["failed"], counts["ok"]) == (2, 1, 1), f"counts were {counts}"


def test_a_cancelled_run_is_its_own_state_not_a_failure(tmp_path):
    from core.views.reads import runs as reads_mod
    from core.runs.states import run_state_counts

    conn = fresh_db(tmp_path / "t.db")
    for trace, status in (("t-stop", "cancelled"), ("t-err", "error")):
        conn.execute(
            "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier)"
            " VALUES (?, 'q', 'claude', 1, ?, 'work', 'cheap')", (trace, status))
    conn.commit()
    ids = lambda state: {r["trace_id"] for r in reads_mod.list_runs(conn, state=state)}  # noqa: E731
    assert ids("failed") == {"t-err"} and ids("cancelled") == {"t-stop"}
    counts = run_state_counts(conn)
    assert (counts["cancelled"], counts["failed"]) == (1, 1)


def test_the_schedule_payload_carries_each_jobs_box_kind(tmp_path, monkeypatch):
    import json

    from core.views.reads import schedule as reads_mod

    schedule = tmp_path / "schedule.json"
    schedule.write_text(json.dumps({"jobs": [
        {"name": "curate", "task": "c", "tz": "UTC", "box": "job"},
        {"name": "mail", "task": "m", "tz": "UTC", "box": "console"}]}), encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_SCHEDULE_PATH", str(schedule))
    conn = fresh_db(tmp_path / "t.db")
    boxes = {j["name"]: j["box"] for j in reads_mod.schedule_dict(conn)["jobs"]}
    conn.close()
    assert boxes == {"curate": "job", "mail": "console"}


def test_the_schedule_read_carries_the_page_size_its_history_was_cut_at(tmp_path):
    from core.views.reads import schedule as reads_mod

    conn = fresh_db(tmp_path / "s.db")
    assert reads_mod.schedule_dict(conn, limit=7)["history_limit"] == 7
    assert reads_mod.schedule_dict(conn)["history_limit"] == 30
    conn.close()


def test_a_refused_run_in_the_list_carries_the_facts_of_its_refusal_and_no_other_run_does(tmp_path):
    """Today's card for a task that was refused links to the plugin whose tools filled the window."""
    from core.agent.loop import replay as replay_mod
    from core.views.reads import runs as reads_mod
    from core.runs import refusal as refusal_mod

    conn = fresh_db(tmp_path / "t.db")
    for trace, status, job in (("task-leg:a", "refused", "write_the_line"), ("task-leg:b", "refused", "write_the_line"), ("task-leg:c", "ok", "write_the_line")):
        conn.execute("INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier, job) VALUES (?, 'q', 'claude', 1, ?, 'work', 'cheap', ?)",
                     (trace, status, job))
    conn.commit()
    facts = {"reason": "tools_fill_window", "plugin": "github", "model": "qwen2.5:7b-instruct", "window": 16384, "tools": 17367}
    replay_mod.checkpoint(conn, "task-leg:a", refusal_mod.KIND, facts)
    replay_mod.checkpoint(conn, "task-leg:c", refusal_mod.KIND, facts)       # a run that was not refused never reads one, whatever was written

    listed = {r["trace_id"]: r for r in reads_mod.list_runs(conn, job="write_the_line")}

    assert listed["task-leg:a"]["refusal"] == facts
    assert "refusal" not in listed["task-leg:b"] and "refusal" not in listed["task-leg:c"]
