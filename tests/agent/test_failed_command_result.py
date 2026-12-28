"""A failed shell command's result is unmistakable (two install lines exited 127 and the answer said the package and its dependencies were installed)."""

from __future__ import annotations

import pytest

from core.agent import bash as bash_mod
from core.sandbox.runner import client as runner_client
from core.sandbox.runner.protocol import SOCKET_ENV


@pytest.mark.parametrize("command, output", [
    ("mkdir notes && frob --all", "/bin/sh: 1: frob: not found\n"),        # mkdir ran before the missing program
    ("pip install x; frob", "/bin/sh: 1: frob: not found\n"),             # a second line after a separator
    ("frob | tee log", "/bin/sh: 1: frob: not found\n"),                   # tee ran and wrote its file
    ("make install", "make: *** [install] Error 2\n"),                     # a real failure part-way through
])
def test_a_failure_that_may_have_changed_something_never_says_nothing_changed(command, output):
    code = 127 if "not found" in output else 2
    head = bash_mod.exit_header(code, command, output)
    assert head.split("\n")[0] == f"exit {code}"
    assert "FAILED" in head and "nothing was installed or changed" not in head, head


def test_the_runner_lane_puts_the_failure_right_under_the_exit(monkeypatch, tmp_path):
    monkeypatch.setattr(runner_client, "run", lambda command, **_: runner_client.RunnerResult(
        127, "/bin/sh: 1: venv/bin/pip: not found\n", "ok", nonce="n1"))
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")
    result = bash_mod._bash_over_the_socket("venv/bin/pip install pkg", cwd=tmp_path, budget=5.0, trace_id="t", ticket="tk")
    lines = result.text.split("\n")
    assert lines[0] == "exit 127" and "nothing was installed or changed" in lines[1] and "not found" in lines[2], result.text


@pytest.mark.parametrize("command, output", [
    ("source venv/bin/activate && uv pip install --offline --no-index --find-links sources pkg", "/bin/sh: 1: source: not found\n"),
    ("venv/bin/pip install --offline --no-index --find-links sources pkg", "/bin/sh: 1: venv/bin/pip: not found\n"),
    ("frob --all", "bash: line 1: frob: command not found\n"),
])
def test_a_line_whose_first_program_was_not_found_says_nothing_was_installed_or_changed(command, output):
    """A line whose first program was not found says nothing was installed or changed."""
    head = bash_mod.exit_header(127, command, output)
    first, second = head.split("\n")
    assert first == "exit 127"
    assert "FAILED" in second and "nothing was installed or changed" in second, second


@pytest.mark.parametrize("code, status", [(1, "error"), (0, "ok")])
def test_a_shell_rows_outcome_is_its_exit_code_and_the_model_reads_the_same_words(monkeypatch, tmp_path, code, status):
    """A non-zero exit is a failed row with its code, live and reloaded; the model's text and `reason` are untouched."""
    from core.agent.loop import frames
    from core.runs import record as looprecord
    from core.sessions import transcript
    from core.types import Event
    from tests.doubles import fresh_db

    monkeypatch.setattr(runner_client, "run", lambda command, **_: runner_client.RunnerResult(code, "out\n", "ok", nonce="n1"))
    monkeypatch.setenv(SOCKET_ENV, "/fake/socket")
    result = bash_mod._bash_over_the_socket("cat notes.txt", cwd=tmp_path, budget=5.0, trace_id="t", ticket="tk")
    assert result.reason is None and result.text.startswith(f"exit {code}\n")
    row = looprecord.recorded(result)
    assert row["status"] == status and row["reason"] is None
    event = Event(trace_id="t", span_id="c1", kind="tool_call", tool="bash", status=row["status"], says=row["says"])
    assert frames.span_frame(event)["exit"] == code
    conn = fresh_db(tmp_path / "openassist.db")
    from core.db.events import SqliteEventSink
    SqliteEventSink(conn).emit(event)
    [line] = transcript.work_by_trace(conn, ["t"])["t"]
    assert line["exit"] == code and line["status"] == status


def test_a_tool_calls_exit_code_and_run_time_are_recorded_fields_served_live_and_reloaded(monkeypatch, tmp_path):
    """The exit code and the time the tool ran are written with the row (migration 167), never parsed back from the text."""
    import time
    from types import SimpleNamespace

    from core.agent import toolbox as tools_mod
    from core.agent.loop import frames
    from core.db.events import SqliteEventSink
    from core.runs import record as looprecord
    from core.sessions import transcript
    from core.tools import registry
    from core.types import Caps, Event
    from core.views.reads.trace import steps_of
    from tests.doubles import fresh_db

    def slow(arguments, ctx):
        time.sleep(0.05)
        return looprecord.ToolResult("the command's words, with no exit line", exit=2)
    monkeypatch.setattr(registry, "get", lambda name: SimpleNamespace(performed_by=registry.AGENT, run=slow))
    result = tools_mod.perform("bash", {"command": "make"}, conn=None, ns="work", cwd=tmp_path)
    assert result.exit == 2 and result.ran_ms is not None and result.ran_ms >= 50
    row = looprecord.recorded(result)
    assert row["status"] == "error" and row["exit"] == 2 and row["ran_ms"] == result.ran_ms

    event = Event(trace_id="t", span_id="c1", kind="tool_call", tool="bash", allowed=1, **row)
    assert (frames.span_frame(event)["exit"], frames.span_frame(event)["ran_ms"]) == (2, result.ran_ms)
    conn = fresh_db(tmp_path / "openassist.db")
    sink = SqliteEventSink(conn)
    sink.start_run("t", "q", "work", "cheap", "provider:custom", Caps(), 1_000_000, raw_prompt="q", model="stub")
    sink.emit(event)
    assert tuple(conn.execute("SELECT exit_code, ran_ms FROM tool_outputs").fetchone()) == (2, result.ran_ms)
    [line] = transcript.work_by_trace(conn, ["t"])["t"]
    assert (line["exit"], line["ran_ms"]) == (2, result.ran_ms)
    [step] = [s for s in steps_of(conn, "t")["steps"] if s["kind"] == "tool_call"]
    assert (step["exit"], step["ran_ms"]) == (2, result.ran_ms)


def test_how_long_a_call_ran_is_no_part_of_what_it_gave_back():
    """`perform` times every call, so a result compared with the one a tool should give must not differ by its wall time (0 ms or 40 ms)."""
    from core.runs.record import ToolResult

    assert ToolResult("Search: no results.", ran_ms=0) == ToolResult("Search: no results.") == ToolResult("Search: no results.", ran_ms=40)
    assert ToolResult("x", "exception", ran_ms=3) != ToolResult("x")
