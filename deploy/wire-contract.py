#!/usr/bin/env python3
"""Generate `frontend/tests/fixtures/wire/turn-trace.json`: one canonical two-leg turn, seen both ways.

The run (a planted memory claim, model calls, thinking, a paused and approved call, a FAILED call, the answer) goes through the real
`SqliteEventSink` into a migrated scratch database and through the real live path (`frame_for_event` into `runbus.publish`), with
fixed ids and times. Each leg ends on the real `audit.ingest` fold. The fixture holds the bus's ring (`frames`) beside what
`steps_of` reads back (`trace`); the client's reducer must turn the first into the second, and `tests/loop/test_trace.py` holds
this file to a fresh run of the script.

    uv run python deploy/wire-contract.py            write the file
    uv run python deploy/wire-contract.py --check    print it, write nothing
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

# BEFORE `core` IS IMPORTED: anything that resolves the data root must land in a scratch
# directory, never the owner's.
os.environ.setdefault("OPENASSIST_DATA_DIR", tempfile.mkdtemp(prefix="wire-contract-"))

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "frontend" / "tests" / "fixtures" / "wire" / "turn-trace.json"

TRACE = "wire-contract-turn-0001"
T0 = 1_760_000_000_000
MODEL = "stub-large"
PROMPT = "think first, then recall: the bike's name"
FIRST_THOUGHT = "The owner is asking about a bike; the notes will know its name."
SEARCHED = {"query": "bike name"}
FOUND = "1 file(s) match:\n- memory/2026-09-25.md: CODEWORD-B1KENAME is the name of my bike"
SECOND_THOUGHT = "The note names the bike, so I can answer from it."
WEB_QUERY = {"query": "bike name registry"}
#: The stub engine's answer (`gateway/internal/broker/search.go`'s refusal); the step's status, reason and sentence come from the
#: code under test.
REFUSED_BY_THE_ENGINE = ("the search engine refused (HTTP 403); nothing was found, so say so "
                         "rather than guess")
ANSWER = "Your bike is called CODEWORD-B1KENAME."
#: When the owner's tap lands, between the pause and the approved call; pinned so the fixture regenerates byte for byte.
DECIDED_AT = T0 + 1200

# The planted claim, retrieved through the real `retrieval.memory_block`. A NAMED day, not `folder.today()`, so the fixture renders
# the same on any day.
MEMORY_DAY = "2026-09-25"
MEMORY_CLAIM = "CODEWORD-B1KENAME is the name of my bike"
MEMORY_SOURCE = "you, chat"

WHY = ("One canonical two-leg turn, as the live bus carried it (`frames`, runbus's ring after "
       "publishing each event's `frame_for_event`) and as `GET /api/v1/runs/{id}/trace` "
       "reads it back (`trace`). A reducer over `frames` must produce `trace`. Written by "
       "deploy/wire-contract.py; do not edit by hand.")


def _refused_search():
    """The FAILED call: a `web_search` the stub engine refuses, through the real `tools.perform`."""
    from core.runs import record as looprecord
    from core.agent import toolbox as tools_mod
    from core.security import gateway_client

    refused = gateway_client.Run(
        decision=gateway_client.Decision("allow", "approved-by-owner", "the owner tapped"),
        ran=True, status=403, outcome="refused", note=REFUSED_BY_THE_ENGINE)
    real = gateway_client.execute
    gateway_client.execute = lambda **_: refused
    try:
        result = tools_mod.perform("web_search", dict(WEB_QUERY), conn=None, ns="work",
                                   cwd=Path(tempfile.gettempdir()))
    finally:
        gateway_client.execute = real
    # The measured run time, pinned: the fixture is byte-compared.
    return {**looprecord.recorded(result), "ran_ms": 205}


@contextlib.contextmanager
def _clock_at(ms: int):
    """Pin `approval_decide.now_ms` and `frames.now_ms` (each module's own import) to `ms`, and put them back after."""
    from core.agent.loop import frames as frames_mod
    from core.security import approval_decide as approval_decide_mod

    held = (approval_decide_mod.now_ms, frames_mod.now_ms)
    approval_decide_mod.now_ms = frames_mod.now_ms = lambda: ms
    try:
        yield
    finally:
        approval_decide_mod.now_ms, frames_mod.now_ms = held


def _events():
    """The run's events in emit order. `call-recall-1` pauses, is decided, and runs under the SAME span, as `core/agent/loop/resume.py`
    writes it."""
    from core.inference.toolsummary import summarise
    from core.types import Event

    call = dict(provider="custom", model=MODEL, tier="cheap", ns="work")
    summary = summarise("memory_search", SEARCHED)
    return [
        # One recorded wait (migration 077), on both halves.
        Event(trace_id=TRACE, span_id="span-leg-1", kind="model_call", ts=T0 + 700,
              tokens_in=412, tokens_out=31, latency_ms=640,
              timings={"attempts": [{"status": 429, "waited_s": 1.5}]}, **call),
        Event(trace_id=TRACE, span_id="think-leg-1", parent_id="span-leg-1", kind="thinking",
              ts=T0 + 701, allowed=None, latency_ms=None, text=FIRST_THOUGHT, **call),
        Event(trace_id=TRACE, span_id="call-recall-1", parent_id="span-leg-1",
              kind="tool_call", ts=T0 + 760, tool="memory_search", latency_ms=0,
              input_summary=summary, tool_input=dict(SEARCHED), allowed=0,
              status="needs_approval"),
        # `allowed=1` on both calls that ran, failed or not: how it went is `status`.
        Event(trace_id=TRACE, span_id="call-recall-1", parent_id="span-leg-1",
              kind="tool_call", ts=T0 + 1300, tool="memory_search", latency_ms=35,
              input_summary=summary, tool_input=dict(SEARCHED), says=FOUND, allowed=1,
              **call),
        Event(trace_id=TRACE, span_id="call-web-1", parent_id="span-leg-1",
              kind="tool_call", ts=T0 + 1340, tool="web_search", latency_ms=210,
              input_summary=summarise("web_search", WEB_QUERY), tool_input=dict(WEB_QUERY),
              allowed=1, **_refused_search(), **call),
        Event(trace_id=TRACE, span_id="span-leg-2", kind="model_call", ts=T0 + 1400,
              tokens_in=498, tokens_out=24, latency_ms=610, **call),
        Event(trace_id=TRACE, span_id="think-leg-2", parent_id="span-leg-2", kind="thinking",
              ts=T0 + 1401, allowed=None, latency_ms=None, text=SECOND_THOUGHT, **call),
    ]


#: The gateway's ledger lines per leg, only the fields `audit._apply` reads: the recall held, then allowed on the tap, and the
#: search allowed and performed.
HELD_LINES = [
    {"ts_ms": T0 + 760, "trace_id": TRACE, "span_id": "call-recall-1", "ns": "work",
     "tool": "memory_search", "decision": "need_approval",
     "rule": "irreversible-needs-approval", "reason": "reading memory needs your OK"},
]
ALLOWED_LINES = [
    {"ts_ms": T0 + 1265, "trace_id": TRACE, "span_id": "call-recall-1", "ns": "work",
     "tool": "memory_search", "decision": "allow", "rule": "approved-by-owner",
     "reason": "the owner tapped"},
    {"ts_ms": T0 + 1301, "trace_id": TRACE, "span_id": "call-web-1", "ns": "work",
     "tool": "web_search", "decision": "allow", "rule": "allowed", "reason": ""},
    {"ts_ms": T0 + 1340, "trace_id": TRACE, "span_id": "call-web-1", "ns": "work",
     "tool": "web_search", "decision": "executed", "rule": "broker", "reason": ""},
]


@contextlib.contextmanager
def _ledger_in(directory: Path):
    """`OPENASSIST_AUDIT_DIR` pointed at `directory` for one render and put back after: never the owner's ledger."""
    held = os.environ.get("OPENASSIST_AUDIT_DIR")
    directory.mkdir(parents=True, exist_ok=True)
    os.environ["OPENASSIST_AUDIT_DIR"] = str(directory)
    try:
        yield directory
    finally:
        if held is None:
            os.environ.pop("OPENASSIST_AUDIT_DIR", None)
        else:
            os.environ["OPENASSIST_AUDIT_DIR"] = held


def _leg_ends(conn, ledger: Path, lines: list[dict]) -> None:
    """Append one leg's gateway lines, then fold them with `audit.ingest` (not `ingest_quietly`, which adds a critic call)."""
    from core.security.audit import ingest

    with (ledger / "gateway-20251009.jsonl").open("a", encoding="utf-8") as handle:
        for line in lines:
            handle.write(json.dumps(line, sort_keys=True) + "\n")
    ingest(conn)


def _forget(runbus, trace_id: str) -> None:
    """Drop this topic, so a second render in the same process numbers its steps from one again."""
    with runbus._LOCK:
        runbus._TOPICS.pop(trace_id, None)


def _planted_memory(conn) -> list[dict]:
    """Write `MEMORY_CLAIM` into a fixed day's note, index it, and retrieve it as the context stage does."""
    from core.memory.adapters import folder as folder_mod
    from core.memory.adapters import index as index_mod
    from core.memory.app import retrieval as retrieval_mod

    folder_mod.append_claim(conn, MEMORY_DAY, MEMORY_CLAIM, MEMORY_SOURCE,
                            actor="owner", trace_id=TRACE)
    index_mod.reindex(conn)
    _rendered, used = retrieval_mod.memory_block(
        conn, PROMPT, hits=True, limit=retrieval_mod.CLAIMS_LIMIT, head=True)
    return used


def build() -> dict:
    from core.db import migrate as migrate_mod
    from core.db.events import SqliteEventSink
    from core.agent.loop import replay as replay_mod
    from core.agent.loop import runbus
    from core.agent.loop.frames import delta_frame, frame_for_event, resumed_frame, routed_frame
    from core.views.reads.trace import steps_of
    from core.security import approvals as approvals_store
    from core.security import metered as metered_mod
    from core.agent.loop import presenter as presenter_mod
    from core.types import Caps

    events = _events()
    with (tempfile.TemporaryDirectory(prefix="wire-contract-db-") as scratch,
          _ledger_in(Path(scratch) / "audit") as ledger):
        conn = migrate_mod.connect(Path(scratch) / "openassist.db")
        with contextlib.closing(conn):
            migrate_mod.migrate(conn)
            memory_used = _planted_memory(conn)
            sink = SqliteEventSink(conn)
            sink.start_run(TRACE, PROMPT, "work", "cheap", "provider:custom", Caps(), T0,
                           raw_prompt=PROMPT, model=MODEL, source="chat")
            # Stamped as `core/agent/loop/run.py::_stamp_provenance` writes it.
            with conn:
                conn.execute("UPDATE runs SET memory_used = ? WHERE trace_id = ?",
                            (json.dumps(memory_used), TRACE))
            spec = SimpleNamespace(goal=PROMPT)
            route = SimpleNamespace(ns="work", adapter="provider:custom",
                                    model=MODEL, rules_fired=(), caps=Caps(), allowed=True,
                                    reason="", local_only=False)

            # What the bus carries, in a real turn's order: routing, each leg's words, then its spans. `call-recall-1` pauses
            # (events[2]) and is decided before the resumed leg (events[3:]).
            before_pause = [
                ("routed", routed_frame(spec, route, T0, memory=memory_used)),
                ("delta", delta_frame(metered_mod.ANSWER, "thinking", f"{TRACE[:8]}-1",
                                      FIRST_THOUGHT)),
                events[0], events[1], events[2],
            ]
            after_pause = [
                events[3], events[4],
                ("delta", delta_frame(metered_mod.ANSWER, "thinking", f"{TRACE[:8]}-2",
                                      SECOND_THOUGHT)),
                ("delta", delta_frame(metered_mod.ANSWER, "answer", f"{TRACE[:8]}-2", ANSWER)),
                events[5], events[6],
            ]

            def _publish_all(items) -> None:
                for item in items:
                    if isinstance(item, tuple):
                        runbus.publish(TRACE, *item)
                    else:
                        sink.emit(item)
                        runbus.publish(TRACE, *frame_for_event(item))

            _forget(runbus, TRACE)
            try:
                runbus.register(TRACE)
                _publish_all(before_pause)
                # The first leg's fold files the card the owner taps.
                _leg_ends(conn, ledger, HELD_LINES)

                # The decision, through `approvals_store.decide()`, never a raw UPDATE.
                approval_id = conn.execute(
                    "SELECT id FROM approvals WHERE trace_id = ?", (TRACE,)).fetchone()[0]
                with _clock_at(DECIDED_AT):
                    approvals_store.decide(conn, approval_id, "approved", by="you")
                    runbus.publish(TRACE, "resumed",
                                   resumed_frame(TRACE, replay_mod.latest_decision(conn, TRACE)))

                _publish_all(after_pause)
                # The second leg's fold, before the run settles: it must leave the pause row and the refusal as they are.
                _leg_ends(conn, ledger, ALLOWED_LINES)
                sink.finish_run(TRACE, "ok", T0 + 1450, ANSWER)
                runbus.publish(TRACE, "done", {
                    "trace_id": TRACE, "status": "ok", "output": ANSWER,
                    "events": len(events), "report": "",
                    "did": presenter_mod.did_lines(conn, TRACE), "model": MODEL})
                frames = [[name, payload] for name, payload in runbus.backlog_of(TRACE)]
            finally:
                _forget(runbus, TRACE)
            trace = steps_of(conn, TRACE)
    return {"why": WHY, "frames": frames, "trace": trace}


def render() -> str:
    return json.dumps(build(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> int:
    from core.agent.loop import bootstrap as bootstrap_mod

    bootstrap_mod.register_hooks()  # a script outside core.cli registers the hooks itself
    text = render()
    if "--check" in sys.argv:
        print(text, end="")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"  wrote {OUT.relative_to(REPO)} — {len(text.splitlines())} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
