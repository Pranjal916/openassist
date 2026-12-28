"""The one door a model call goes through when it is not a run's own turn.

Every model call owes an `events` row; a seam rather than per-call-site bookkeeping, because a
convention every call site has to remember is one the next site forgets.

* The trace comes from `core.obs.log.current_trace()`; an explicit `trace_id=` wins.
* The connection is opened here when none is given: the file is WAL and each write is one INSERT.
* Unparented work (no ambient run) hangs off one `overhead-YYYYMMDD` run row per day with
  `source='overhead'`, so no event is orphaned from a `runs` row.
* `overhead=1` marks the control plane's own thinking; `core/views/eval/ledger.py` sums it apart from the
  owner's work (migration 051). Which side a job falls on is decided once, in `PURPOSES`.
* A metering failure never costs the answer: the recording is wrapped, and `unmetered()` counts drops.
"""

from __future__ import annotations

import contextlib
import sqlite3
import time
from contextvars import ContextVar
from datetime import datetime, timezone

# Top-level on purpose: none of these is in the largest import cycle, and `core.inference.model`
# imports this module (not the reverse), so deferring them buys no structure.
from core.cost.metering import event_for
from core.db import migrate as migrate_mod
from core.db.events import SqliteEventSink
from core.obs import log as obslog
from core.types import new_id
from core.util.stopped import OwnerStopped

__all__ = ["metered_chat", "record", "overhead_trace", "says_for", "unmetered",
           "unmetered_cause",
           "PURPOSES", "READER", "THINKING", "streaming", "live_delta", "wire_live_delta", "wire_live_tool", "wire_live_settle", "wire_live_progress", "tool_started", "tool_settled", "tool_progress", "cache_key", "span", "label", "stoppable_trace",
           "ANSWER"]

#: The `streaming()` label for the run's own answer. Not a `PURPOSES` key: the loop's turns are
#: priced by `core/agent/turn.py`, and listing it there would invite `overhead=1` rows for the work itself.
ANSWER = "answer"

#: Every job that thinks, and whether it is our overhead (True) or the owner's work (False).
#:
#: The test is arm A (`core/db/schema/008_bench_runs_and_results.sql`): would a person with a plain
#: Claude plan and no control plane make this call? Judges, critics, titling and compaction exist only
#: because the control plane does (overhead, excluded from value delivered); notes, filing and the
#: briefing are work they would do by hand (value delivered). Decided once per job so two call sites
#: cannot disagree. Entries with no caller stay: old `events` rows still carry the name, and a dropped
#: purpose would silently count them as the owner's work.
#: The purpose the page reader books its call under: the one owner's-work purpose a trace names, for the web path.
READER = "reader"

PURPOSES: dict[str, bool] = {
    # ---- our own thinking (arm A never does this) -------------------------------
    "judge":       True,   # scoring one answer against a rubric -- no caller today
    "critic":      True,   # core/security/critic.py -- one cheap opinion on a pending action
    "compaction":  True,   # core/compaction -- the checkpoint of a conversation
    "presenter":   True,   # narrating a run back to a human -- no caller today
    "recall":      True,   # no caller today -- a turn's search ran on a 7B rewrite of the message until it left the turn path; old rows keep the word
    "sessions":    True,   # core/sessions/store.py -- titling a conversation
    "vocab-audit": True,   # the vocabulary audit -- no caller today
    "cold-user":   True,   # the cold-start journey drive -- no caller today
    "analyst":     True,   # core/jobs/analyst_b.py -- the analyst's model reading our own logs
    "skill-draft": True,   # core/skills/draft.py -- a learned skill's steps written from our own run records, for the owner to accept
    # ---- the owner's work, done on their behalf (arm A does this by hand) ------------------------
    "curate":      False,  # core/memory/app/curate.py -- a day's claims into MEMORY.md
    "extract":     False,  # core/memory/app/extract.py -- a day's conversation into claims
    "categorise":  False,  # the nightly filing pass -- no caller today
    "hygiene":     False,  # the nightly retitle pass -- no caller today
    "briefing":    False,  # the morning briefing's narrator -- no caller today
    "vision":      False,  # transcribing a scanned page he named -- no caller today
    "reader":      False,  # core/agent/pagereader.py -- the page the owner asked a question of, read for them; Claude's own fetch does the same
    "topics":      False,  # core/topics -- the nightly sorting of the owner's conversations into named groups, for the Chats pane
    "ideas":       False,  # core/jobs/goals -- the nightly few suggestions for Today's strip, links inside the app and nothing that acts
}

#: The thinking budget per purpose, decided once per job like `PURPOSES`.
#:
#: `None` means "the model decides, deliberately": measured on `categorise` and `hygiene`, thinking
#: changed the answers for the better, so they stay `None` until the nightly eval's planted arm is run
#: both ways. A purpose missing here is a bug (`test_metered.py`). Only `False` changes what a provider
#: is sent (the row's `think_control`), and the owner's setting for the role comes first (`core.inference.model.effort_for`).
THINKING: dict[str, bool | None] = {
    # Fixed-format extraction: the answer has a shape, and reasoning about it is spend.
    "judge":        False,
    "critic":       False,
    "recall":       False,
    "sessions":     False,
    "presenter":    False,
    "curate":       False,
    "extract":      False,
    "briefing":     False,
    "analyst":      False,
    "reader":       False,   # an answer from a page has a shape; reasoning about it is latency the 2 s read cannot spare
    "topics":       False,   # a list of ids under names has a shape, and nobody waits on it
    "ideas":        False,   # three links with a line each has a shape, and nobody waits on it
    "skill-draft":  False,   # four sections in one JSON object has a shape, and nobody waits on it
    "vision":       False,
    # ---- reasoning genuinely earns its keep, or the question is open --------------------
    "vocab-audit":  True,   # judging a whole vocabulary against a corpus; already asked for it
    "cold-user":    True,   # driving a journey as a person would
    "compaction":   True,   # deciding what a conversation was ABOUT is the one summarising
                            # job where the reasoning is the work
    # Open until measured both ways (see above).
    "categorise":   None,
    "hygiene":      None,
}

#: The same jobs in the owner's language, for the surface that shows them while they run. A purpose
#: with no entry falls back to its own name: ugly and honest, never silent.
PURPOSE_WORDS: dict[str, str] = {
    "recall":     "looking through your notes",
    "critic":     "checking this before it runs",
    "compaction": "summarising the earlier turns",
    "judge":      "scoring the answer",
    "presenter":  "writing this up",
    "sessions":   "naming this conversation",
    "curate":     "curating what it learned",
    "extract":    "reading yesterday's conversation for what it learned",
    "categorise": "filing your notes",
    "hygiene":    "tidying your notes",
    "briefing":   "composing your briefing",
    "vocab-audit": "auditing your vocabulary",
    "cold-user":  "walking a cold-start journey",
    "vision":     "reading a scanned page",
    "analyst":    "reading the day's logs",
    "reader":     "reading the page",
    "topics":     "sorting your conversations into topics",
    "ideas":      "looking for something worth your time",
    "skill-draft": "writing down the steps of a task you repeat",
}

#: Rows dropped because the ledger write failed, in this process. Process-local: the serving
#: instance reports its own through `/health` (`unmetered`, `unmetered_cause`).
_DROPPED = 0

#: The exception class of the last drop, e.g. `"OperationalError"`; never cleared, so "what broke,
#: once" stays answerable.
_DROPPED_CAUSE: str | None = None


def unmetered() -> int:
    """How many model calls this process could not record. Zero is the only good answer."""
    return _DROPPED


def unmetered_cause() -> str | None:
    """The exception class of the last dropped row, or `None` if nothing has dropped yet.

    The class, not `str(exc)`: the message can carry a path or a query.
    """
    return _DROPPED_CAUSE


def overhead_trace(now_ms: int | None = None) -> str:
    """The trace unparented overhead hangs off: one per UTC day, so a job lands in the same trace however it was launched."""
    stamp = datetime.fromtimestamp(
        (now_ms if now_ms is not None else int(time.time() * 1000)) / 1000, tz=timezone.utc)
    return f"overhead-{stamp:%Y%m%d}"


def _ensure_overhead_run(conn: sqlite3.Connection, trace_id: str) -> None:
    """The day's overhead run row. Idempotent: `INSERT OR IGNORE`, so the first call creates it and none rewrites it."""
    conn.execute(
        "INSERT OR IGNORE INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "source) VALUES (?, ?, 'work', 'cheap', 'overhead', ?, 'ok', 'overhead')",
        (trace_id,
         "the control plane's own thinking — the judge, the critic, compaction and the rest, "
         "metered so it can be seen and reduced rather than hidden",
         int(time.time() * 1000)),
    )


#: Where a parented span is also handed to whoever is watching its run live. `None` until
#: `core/agent/loop/runbus.py` wires itself in at import: importing the bus from here would pull this
#: module into the largest import cycle.
_LIVE_PUBLISHER = None


def wire_live_publisher(fn) -> None:
    """Called once by the live bus. `fn(trace_id, event, purpose)` must never raise into a run.

    The purpose travels beside the event because `Event` is a frozen dataclass shared with the
    adapter seam; without it a pinned-local summary would look like the first step of the answer.
    """
    global _LIVE_PUBLISHER
    _LIVE_PUBLISHER = fn


def says_for(purpose: str | None) -> str | None:
    """What a step was doing, in the owner's words, or None when there is nothing to say.

    One function for both the live span frame and the stored run tree, so the two cannot disagree.
    """
    if not purpose:
        return None
    return PURPOSE_WORDS.get(purpose, purpose)


#: Where a tool call that has just begun is told to whoever is watching its run. Wired by the live bus like `_LIVE_PUBLISHER`, for the same import cycle.
_LIVE_TOOL = None


def wire_live_tool(fn) -> None:
    """Called once by the live bus. `fn(trace_id, span_id, tool, summary)` must never raise into a run."""
    global _LIVE_TOOL
    _LIVE_TOOL = fn


#: Where a call that was said to have begun and will not run is told, the same way.
_LIVE_SETTLE = None


def wire_live_settle(fn) -> None:
    """Called once by the live bus. `fn(trace_id, span_id)` must never raise into a run."""
    global _LIVE_SETTLE
    _LIVE_SETTLE = fn


def tool_settled(trace_id: str, span_id: str) -> None:
    """A call that `tool_started` announced will not run (the gate held or refused it): its start is taken back, since no span lands until the owner or the critic has been through it."""
    if _LIVE_SETTLE is None:
        return
    try:
        _LIVE_SETTLE(trace_id, span_id)
    except Exception:                       # a dead tab must never fail a run
        pass


def tool_started(trace_id: str, span_id: str, tool: str, summary: str = "") -> None:
    """A tool call began. A stored span is written when its call ENDS, so this is the only way a page learns a tool is under way; a call nobody is
    watching, and a watcher that fails, are no one's concern. `summary` is the call's redacted one line (`toolsummary.summarise`)."""
    if _LIVE_TOOL is None:
        return
    try:
        _LIVE_TOOL(trace_id, span_id, tool, summary)
    except Exception:                       # a dead tab must never fail a run
        pass


#: Where a running call's live tail is told, the same way.
_LIVE_PROGRESS = None


def wire_live_progress(fn) -> None:
    """Called once by the live bus. `fn(trace_id, span_id, tail, lines, nbytes)` must never raise into a run."""
    global _LIVE_PROGRESS
    _LIVE_PROGRESS = fn


def tool_progress(trace_id: str, span_id: str, tail: list[str], lines: int, nbytes: int) -> None:
    """A running call's last lines, already cleaned and redacted (`core.agent.livetail`), with how many lines and bytes it has printed. The page
    only: the model and the record never see it."""
    if _LIVE_PROGRESS is None:
        return
    try:
        _LIVE_PROGRESS(trace_id, span_id, tail, lines, nbytes)
    except Exception:                       # a dead tab must never fail a run
        pass


# The same door, one token at a time: a span says a call happened, this says what it is saying
# while it does. A ContextVar, not an argument: the deepest caller (`ProviderClient.chat`) is frames
# below anything that knows the run, and an argument would widen the `ModelClient` Protocol and
# every fake. A client that never reads the label behaves as before.
_LIVE_DELTA = None

#: What the stream being produced right now is, in the reader's terms. Empty means nobody
#: labelled it (eval, a scheduled job, a test), and `live_delta()` streams nothing.
_STREAM_LABEL: ContextVar[str] = ContextVar("openassist_stream_label", default="")
#: The loop's "has the owner stopped this run?", set by `streaming(..., stopped=)` for the call inside the block and asked between pieces of its stream.
_STREAM_STOP: ContextVar = ContextVar("openassist_stream_stop", default=None)
#: A call's own watch on its stream, set by `streaming(..., watch=)`: `watch(channel, text)` is handed every piece and ends the stream by answering True. It makes the call stream
#: even where nothing else watches, because a stream that is not read cannot be stopped.
_STREAM_WATCH: ContextVar = ContextVar("openassist_stream_watch", default=None)
#: What of a call's words the screen is shown, set by `streaming(..., shown=)`: a factory called once per call, whose `(channel, text) -> bool` holds a piece back
#: from the screen by answering False. The watch and the stop still read every piece, and the call's result is untouched.
_STREAM_SHOWN: ContextVar = ContextVar("openassist_stream_shown", default=None)
#: The conversation a call belongs to, set by `streaming(..., cache_key=)`: what a provider that takes a `prompt_cache_key` is sent, so a
#: conversation's calls land on the machine that holds its prefix. Empty for every call outside the loop's own answers.
_CACHE_KEY: ContextVar[str] = ContextVar("openassist_cache_key", default="")
#: The span the loop minted for the model call about to be made, set by `streaming(..., span=)`. It goes to hostd as `X-OA-Span`
#: (`core/inference/sdk.call`) and is the id of the call's own event, so the forward record names the span the trace shows. Empty for
#: every call that is not the loop's own answer; the SDK path then mints one, so no call goes out unnamed.
_SPAN: ContextVar[str] = ContextVar("openassist_model_span", default="")
#: The key a call that is not the loop's answer may be cut by (`core/inference/cut`), set by `streaming(..., cut_as=)`: the in-turn summary's own deadline cuts it there.
_CUT_AS: ContextVar[str] = ContextVar("openassist_cut_as", default="")
#: How often a stream asks it, at most.
STOP_EVERY_S = 0.4


def wire_live_delta(fn) -> None:
    """Called once by the live bus. `fn(trace_id, label, channel, block, text)` must never raise."""
    global _LIVE_DELTA
    _LIVE_DELTA = fn


@contextlib.contextmanager
def streaming(label: str, *, stopped=None, cache_key: str = "", span: str = "", watch=None, shown=None, cut_as: str = ""):
    """Label the model call inside this block, so its tokens can reach whoever is waiting.

    `metered_chat` labels every call with its purpose; the agent loop labels its turns `ANSWER`.

    `stopped` is the loop's "has the owner stopped this run?", asked between pieces so Stop works
    mid-answer. `watch(channel, text) -> bool` is asked of every piece; True ends the stream like a
    stop (compaction uses it to end a looping summary), and a watched call always streams.
    `shown` makes, once per call, a `(channel, text) -> bool` that keeps a piece off the screen only
    (a write the loop will set aside, `core.runs.markup`). `cache_key` is the conversation id for
    providers that route by it. `span` is the id minted before the call for its own event; a nested
    block that names none resets it, so a call never carries its caller's span. `cut_as` registers
    the call to be cut under that key (`cut.cut(cut_as)`).
    """
    token, halt, key, named, watching = _STREAM_LABEL.set(label), _STREAM_STOP.set(stopped), _CACHE_KEY.set(cache_key), _SPAN.set(span), _STREAM_WATCH.set(watch)
    screened, cutting = _STREAM_SHOWN.set(shown), _CUT_AS.set(cut_as)
    try:
        yield
    finally:
        _CUT_AS.reset(cutting)
        _STREAM_SHOWN.reset(screened)
        _STREAM_WATCH.reset(watching)
        _SPAN.reset(named)
        _CACHE_KEY.reset(key)
        _STREAM_STOP.reset(halt)
        _STREAM_LABEL.reset(token)


def stoppable_trace() -> str:
    """The run whose Stop may cut the call being made: the loop's own answer, which `streaming(..., stopped=)` was given a stop to ask for, and never a critic's or a summariser's
    call, since one that was cut and returned empty would be written down as a summary. `""` for every other call, and for a loop answer outside any run. A call made under
    `streaming(..., cut_as=)` is cut by that key instead: its caller knows a cut call's words are no answer."""
    if cut_as := _CUT_AS.get():
        return cut_as
    return (obslog.current_trace() or "").strip() if _STREAM_STOP.get() is not None else ""


def label() -> str:
    """What the call being made is (`streaming`'s label): `ANSWER` for the loop's own answer, a metering purpose for a side call, `""` outside any block."""
    return _STREAM_LABEL.get()


def cache_key() -> str:
    """The conversation id of the call being made, or `""` outside the loop's own answers."""
    return _CACHE_KEY.get()


def span() -> str:
    """The span the loop minted for the call being made, or `""` outside the loop's own answers."""
    return _SPAN.get()


def live_delta():
    """The `on_delta` a model client should feed, or `None` when nothing is watching.

    `None` outside a labelled block or without an ambient trace, so eval, the scheduler and every
    fake client make the same unstreamed request as before. The callback takes `(channel, text)`
    (reasoning and answer are separate streams); each call gets its own `block` id so a reader can
    tell one turn's words from the next.
    """
    label, watch = _STREAM_LABEL.get(), _STREAM_WATCH.get()
    trace = (obslog.current_trace() or "").strip()
    live = bool(label and trace and _LIVE_DELTA is not None)
    if not live and watch is None:
        return None
    block = f"{trace[:8]}-{_next_block()}" if live else ""

    stopped = _STREAM_STOP.get()
    asked = [0.0]
    screen = _shown_for_this_call() if live else None

    def emit(channel: str, text: str) -> None:
        if not text:
            return
        if live and (screen is None or screen(channel, text)):
            try:
                _LIVE_DELTA(trace, label, channel, block, text)
            except Exception:                   # a dead tab must never fail a run
                pass
        if watch is not None:
            try:
                ended = bool(watch(channel, text))
            except Exception:                   # noqa: BLE001 -- a watch that fails watches nothing: the wire's own limit still ends the call
                ended = False
            if ended:
                raise OwnerStopped
        # After the piece is handed on, so what was written before the stop is shown. Asked at most every
        # STOP_EVERY_S (it reads the run row); an unanswerable question is "no", and the next step asks again.
        if stopped is not None and time.monotonic() - asked[0] >= STOP_EVERY_S:
            asked[0] = time.monotonic()
            try:
                halted = bool(stopped())
            except Exception:                   # noqa: BLE001
                halted = False
            if halted:
                raise OwnerStopped

    return emit


def _shown_for_this_call():
    """The screen's question for the call being made (`streaming(..., shown=)`), or None to show every piece. A factory that fails shows every piece."""
    make = _STREAM_SHOWN.get()
    if make is None:
        return None
    try:
        screen = make()
    except Exception:                           # noqa: BLE001 -- the screen is a nicety; the answer still streams
        return None

    def ask(channel: str, text: str) -> bool:
        try:
            return bool(screen(channel, text))
        except Exception:                       # noqa: BLE001
            return True

    return ask


_BLOCKS = 0


def _next_block() -> str:
    """A block id unique within this process and ordered; a timestamp collides for two calls in one millisecond."""
    global _BLOCKS
    _BLOCKS += 1
    return f"{_BLOCKS:x}"


def record(result, *, purpose: str, ns: str = "work",
           conn: sqlite3.Connection | None = None,
           trace_id: str | None = None, span_id: str | None = None, prefix: int = 0) -> bool:
    """Write one `events` row for a `chat()` that already happened. Never raises. `span_id` is the id the call was sent to hostd under
    (`metered_chat` mints it before the call), so the row and hostd's forward record name one span. `prefix` is the unchanged start of the prompt, for the run
    budget's units on an unbilled call (`core.cost.metering.units_of`). Returns whether the row was written.
    """
    global _DROPPED, _DROPPED_CAUSE
    overhead = PURPOSES.get(purpose, True)
    owned = None
    try:
        trace = (trace_id or obslog.current_trace() or "").strip()
        parented = bool(trace)
        if not parented:
            trace = overhead_trace()

        if conn is None:
            owned = conn = migrate_mod.connect()

        with conn:
            if not parented:
                _ensure_overhead_run(conn, trace)
            event = event_for(result, trace_id=trace, ns=ns, span_id=span_id, prefix=prefix)
            SqliteEventSink(conn).emit(event)
            if overhead:
                # Stamped after the insert rather than added to `Event`, a frozen dataclass every producer shares.
                conn.execute(
                    "UPDATE events SET overhead = 1, purpose = ? WHERE span_id = ?",
                    (purpose, event.span_id))
            else:
                conn.execute(
                    "UPDATE events SET purpose = ? WHERE span_id = ?", (purpose, event.span_id))
        if parented and _LIVE_PUBLISHER is not None:
            # Every parented purpose reaches the waiting turn's live trace, not just compaction. Unparented work
            # has no watcher; a frame for a topic that does not exist yet is held by the ring and replayed.
            _LIVE_PUBLISHER(trace, event, purpose)
        return True
    except Exception as exc:
        # Broad on purpose: a locked database, a missing migration or no data dir is a reason to lose
        # the row, never the answer. Counted and named (`type(exc).__name__`).
        _DROPPED += 1
        _DROPPED_CAUSE = type(exc).__name__
        return False
    finally:
        if owned is not None:
            owned.close()


def metered_chat(client, messages, *, purpose: str, ns: str = "work",
                 conn: sqlite3.Connection | None = None,
                 trace_id: str | None = None,
                 **kwargs):
    """`client.chat(messages, **kwargs)`, with the ledger row that call owes.

    `kwargs` go to the client untouched and model exceptions propagate. The call is labelled with its purpose, which is how the client reads its
    `THINKING` answer below the owner's setting for the role (`core.inference.model.effort_for`).
    """
    if purpose not in PURPOSES:
        # A typo'd purpose would write a row that groups with nothing.
        raise ValueError(f"unknown metering purpose {purpose!r}; add it to core.security.metered.PURPOSES")
    # Labelled with the purpose, so the call streams if a run is watching (`live_delta`). The span is
    # minted before the call so the row names the same span hostd records.
    sent_as = new_id()
    with streaming(purpose, span=sent_as):
        result = client.chat(messages, **kwargs)
    record(result, purpose=purpose, ns=ns, conn=conn, trace_id=trace_id, span_id=sent_as)
    return result
