"""A background task's report names the pages it read, from its own trace and nothing else."""

from __future__ import annotations

import pytest

from core.agent import toolbox as tools_mod
from core.db.events import SqliteEventSink
from core.agent.subagents import tasks as subagents
from core.agent.subagents import delivery as delivery_mod
from core.agent.subagents import sources as subagentsources
from core.agent.loop.outcome import RunOutcome
from core.sessions import store as sessions_mod
from core.types import Event, now_ms
from tests.doubles import answered_parent, parent_run
from tests.subagents.test_subagents import room  # noqa: F401

PAGE_A = "https://docs.python.org/3.14/whatsnew/3.14.html"
PAGE_B = "https://www.python.org/downloads/release/python-3140/"
HEAD = "\n\nSources:\n\n"


def _task(conn, title: str = "read up on 3.14") -> tuple[str, str, str]:
    """A spawned task under a turn that has answered, so a delivery is never deferred."""
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    child = subagents.create_row(conn, parent, "span-spawn", title=title, task="read")
    answered_parent(conn, conversation, parent)
    return conversation, parent, child


def _read(url: str) -> str:
    """What the fetch tool hands the model for a page it read (`tools._render_fetch`)."""
    return f"Source: {url}\nTitle: a page\n{tools_mod.DATA_BANNER}\nthe page's words"


def _read_redirected(asked: str, landed: str) -> str:
    """What the fetch tool hands the model for a page that redirected before it was read."""
    return (f"Source: {asked}\n(redirected to {landed})\nTitle: a page\n"
            f"{tools_mod.DATA_BANNER}\nthe page's words")


def _call(conn, trace: str, span: str, tool: str, arguments: dict, says: str | None, *,
          status: str = "ok", allowed: int = 1) -> None:
    """One tool call's row, through the sink the loop writes with."""
    SqliteEventSink(conn).emit(Event(
        trace_id=trace, span_id=span, kind="tool_call", tool=tool, status=status,
        allowed=allowed, tool_input=arguments, says="" if says is None else says))


def _fetch(conn, trace: str, span: str, url: str, says: str | None = None, **row) -> None:
    _call(conn, trace, span, "web_fetch", {"url": url}, _read(url) if says is None else says,
          **row)


def _ends(conn, trace: str, status: str = "ok", output: str = "what I found") -> dict:
    with conn:
        conn.execute("UPDATE runs SET status = ?, ended_ts = ?, output = ? WHERE trace_id = ?",
                     (status, now_ms(), output, trace))
    return subagents.deliver_leg(conn, RunOutcome(trace, status, output))


def _report(conn, trace: str) -> str:
    rows = conn.execute("SELECT content FROM messages WHERE trace_id = ? AND kind = ?",
                        (trace, subagents.KIND)).fetchall()
    assert len(rows) == 1, f"{len(rows)} rows for one leg"
    return rows[0]["content"]


def _listed(report: str) -> list[str]:
    assert HEAD in report, f"no Sources section: {report!r}"
    lines = report[report.rindex(HEAD) + len(HEAD):].splitlines()
    return [line[len("- `"):-1] for line in lines if line.startswith("- `")]


def test_each_page_the_task_read_is_listed_once_in_the_order_it_first_read_it(room):
    """Two pages, one of them read twice, and a search between: two sources, first-read order."""
    _db, conn, _script = room
    _c, _p, child = _task(conn)
    _fetch(conn, child, "call-1", PAGE_A)
    _call(conn, child, "call-2", "web_search", {"query": "python 3.14 release"},
          "1. Python 3.14 · https://search-result.example/only-a-result")
    _fetch(conn, child, "call-3", PAGE_B)
    _fetch(conn, child, "call-4", PAGE_A)

    assert _ends(conn, child, output="See https://invented.example/never-read for more.") == {
        "delivered": True}
    report = _report(conn, child)
    assert _listed(report) == [PAGE_A, PAGE_B]
    assert report.endswith(f"Sources:\n\n- `{PAGE_A}`\n- `{PAGE_B}`")


def test_a_redirect_is_cited_by_where_it_landed_not_where_it_was_asked(room):
    """`tools._render_fetch` writes the requested url on the `Source:` line and, only on a redirect."""
    _db, conn, _script = room
    _c, _p, child = _task(conn)
    asked = "https://example.org/old-path"
    landed = "https://example.org/new-path"
    _fetch(conn, child, "call-1", asked, _read_redirected(asked, landed))
    _fetch(conn, child, "call-2", PAGE_A)
    _ends(conn, child)
    assert _listed(_report(conn, child)) == [landed, PAGE_A]


@pytest.mark.parametrize("says, row", [
    ("Fetch failed: HTTP 404 from docs.python.org; nothing useful was read.", {}),
    ("That page did not answer within 20s. Nothing was read.", {}),
    ("Denied by policy [host-denied]: no", {"status": "denied", "allowed": 0}),
    ("", {"status": "needs_approval", "allowed": 0}),
    ("Tool web_fetch failed: TimeoutError: timed out", {}),
], ids=["http-error", "timed-out", "refused", "only-paused", "raised"])
def test_a_fetch_that_read_no_page_is_not_a_source(room, says, row):
    _db, conn, _script = room
    _c, _p, child = _task(conn)
    _fetch(conn, child, "call-bad", PAGE_A, says, **row)
    _fetch(conn, child, "call-good", PAGE_B)
    _ends(conn, child)
    assert _listed(_report(conn, child)) == [PAGE_B]


def test_a_paused_fetch_the_owner_allowed_is_one_source(room):
    """A call held on a card is written twice under one span — the pause, then the resumed read."""
    _db, conn, _script = room
    _c, _p, child = _task(conn)
    _fetch(conn, child, "call-held", PAGE_A, "", status="needs_approval", allowed=0)
    _fetch(conn, child, "call-held", PAGE_A)
    _ends(conn, child)
    assert _listed(_report(conn, child)) == [PAGE_A]


def test_two_distinct_fetches_sharing_a_reminted_span_are_both_listed(room):
    """A local server numbers its calls per reply."""
    _db, conn, _script = room
    _c, _p, child = _task(conn)
    _fetch(conn, child, "call_0", PAGE_A)
    _fetch(conn, child, "call_0", PAGE_B)
    _ends(conn, child)
    assert _listed(_report(conn, child)) == [PAGE_A, PAGE_B]


def test_a_task_that_read_no_page_has_no_sources_section(room):
    _db, conn, _script = room
    _c, _p, child = _task(conn)
    _call(conn, child, "call-1", "web_search", {"query": "x"}, "1. x · https://a.example/")
    _ends(conn, child, output="I only searched.")
    report = _report(conn, child)
    assert "Sources:" not in report
    assert report == "Background · read up on 3.14 · ok\n\nI only searched."


def test_past_the_cap_the_rest_are_counted_not_listed(room):
    _db, conn, _script = room
    _c, _p, child = _task(conn)
    urls = [f"https://example.org/page-{n}" for n in range(subagentsources.SOURCES_CAP + 3)]
    for n, url in enumerate(urls):
        _fetch(conn, child, f"call-{n}", url)
    _ends(conn, child)
    report = _report(conn, child)
    assert _listed(report) == urls[:subagentsources.SOURCES_CAP]
    assert report.endswith("\n- and 3 more in the trace")


def test_the_sources_survive_a_report_cut_at_its_cap(room):
    """The body is cut at `REPORT_CAP_TOKENS`; the list goes after the cut."""
    _db, conn, _script = room
    _c, _p, child = _task(conn)
    _fetch(conn, child, "call-1", PAGE_A)
    _ends(conn, child, output="word " * 3000)
    report = _report(conn, child)
    assert "(cut; full report in the trace)" + HEAD in report
    assert _listed(report) == [PAGE_A]


@pytest.mark.parametrize("status", ["cancelled", "error", "budget_exceeded"])
def test_a_task_that_ended_early_still_names_what_it_read(room, status):
    _db, conn, _script = room
    _c, _p, child = _task(conn)
    _fetch(conn, child, "call-1", PAGE_A)
    _ends(conn, child, status=status, output="stopped part way")
    report = _report(conn, child)
    assert report.startswith(f"Background · read up on 3.14 · {status}")
    assert _listed(report) == [PAGE_A]


def test_a_task_lost_to_a_restart_still_names_what_it_read(room):
    _db, conn, _script = room
    _c, _p, child = _task(conn, title="gone")
    _fetch(conn, child, "call-1", PAGE_A)
    _ends(conn, child, status="abandoned", output="")
    assert _report(conn, child) == (
        "Background task 'gone' was lost when the assistant restarted."
        f"{HEAD}- `{PAGE_A}`")


def test_a_stuck_tasks_report_keeps_its_stuck_line_and_its_sources(room, monkeypatch):
    """A stuck light leg's report is written a second time with its "stuck:" line."""
    _db, conn, _script = room
    _c, _p, child = _task(conn)
    _fetch(conn, child, "call-1", PAGE_A)
    # `_deliver_now` (core.agent.subagents.delivery) imports this name at its own top level;
    # core.agent.subagents.tasks only re-exports it.
    monkeypatch.setattr(delivery_mod, "_stuck_line_beside_the_report",
                        lambda _conn, _trace: "stuck: ran out of budget")
    _ends(conn, child, status="budget_exceeded", output="partway")
    report = _report(conn, child)
    assert report.startswith("Background · read up on 3.14 · budget_exceeded\n\n"
                             "stuck: ran out of budget\n\n")
    assert _listed(report) == [PAGE_A]


def test_a_parked_leg_is_a_card_bubble_with_no_sources(room):
    """The card bubble is a question, not a report: the pages come with the report its leg ends in."""
    _db, conn, _script = room
    _c, _p, child = _task(conn, title="asks")
    _fetch(conn, child, "call-1", PAGE_A)
    _ends(conn, child, status="needs_approval", output="waiting on a card")
    assert "Sources:" not in _report(conn, child)


def test_a_retry_names_the_pages_it_read_not_the_stuck_tasks(room):
    _db, conn, _script = room
    _c, _p, stuck = _task(conn)
    _fetch(conn, stuck, "call-1", PAGE_A)
    with conn:
        conn.execute("UPDATE runs SET status = 'budget_exceeded', ended_ts = ?, effort = "
                     "'light' WHERE trace_id = ?", (now_ms(), stuck))
    retry = subagents.create_escalation_row(conn, stuck, task="read, again",
                                            route_why="retry")
    _fetch(conn, retry, "call-1", PAGE_B)
    _ends(conn, retry)
    assert _listed(_report(conn, retry)) == [PAGE_B]


def test_each_url_is_shown_literally_whatever_markdown_it_holds():
    """The thread renders a report as markdown (`frontend/src/kernel/ui/Markdown.tsx`), where an `_` pair is italics."""
    wiki = "https://en.wikipedia.org/wiki/Python_(programming_language)"
    tick = "https://example.org/a`b"
    long = "https://example.org/" + "x" * 1000
    section = subagentsources.section([wiki, tick, long])
    assert section.startswith("Sources:\n\n")
    lines = section.splitlines()[2:]
    assert lines[0] == f"- `{wiki}`"
    assert lines[1] == "- `https://example.org/a%60b`"
    assert lines[2].startswith("- `https://example.org/xxx") and lines[2].endswith("…`")
    assert len(lines[2]) <= subagentsources.URL_CAP + len("- ``")


def test_no_pages_is_no_section():
    assert subagentsources.section([]) == ""


def test_a_trace_that_cannot_be_read_still_lets_the_report_out(room, caplog):
    """The report is the leg's guarantee; its sources are what the trace can say."""
    _db, conn, _script = room
    _c, _p, child = _task(conn)
    _fetch(conn, child, "call-1", PAGE_A)
    with conn:
        conn.execute("DROP TABLE tool_outputs")
    assert _ends(conn, child) == {"delivered": True}
    assert "Sources:" not in _report(conn, child)
    assert any("sources" in r.getMessage() and child in r.getMessage() for r in caplog.records)
