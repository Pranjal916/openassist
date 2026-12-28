"""A note a turn's search found only loosely is named, never handed over (`core.memory.app.hint`),
so it is no private read of the chat until the model opens it.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from core.db import migrate as migrations
from core.security import capability as capability_mod
from core.security import gateway_client
from core.security import turn as turn_mod
from core.agent.loop import run as run_mod
from core.memory.adapters import index as index_mod
from core.memory.app import retrieval
from core.memory.door import Turn
from core.memory.wiring import door_for
from tests.agent.test_irreversible_hold_fails_closed import (  # noqa: F401  (the fixtures)
    STANDING, real_gateway, real_gateway_binary)
from tests.doubles import write_note

RESEARCH = ("Research task. Use 3 subagents in parallel, one each for Python, Node.js and Go: each should search the web for the latest stable release "
            "and its date. Give me one table.")
MEETUP = "Python meetup at the Hartley library on Thursday evenings"
ACCOUNT = "Example Bank checking account number ends 4421 and pays the mortgage"
PERSON = "Theo lives at 12 Elm Street in Hartley since March"
FILLER = ["Bought oat milk and coffee beans", "The dentist moved the cleaning to Monday", "Walked the dog along the river trail",
          "Watered the tomatoes on the balcony", "Booked the car for its annual service"]


@dataclass(frozen=True)
class Seen:
    memory: bool = False
    internet: bool = False


@pytest.fixture
def notes(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "m.db"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = migrations.connect(tmp_path / "m.db")
    migrations.migrate(conn)
    write_note("MEMORY.md", "# Memory\n\n- The owner prefers short answers — [own] you, chat, 2026-01-01")
    lines = [MEETUP, ACCOUNT, PERSON, *FILLER]
    write_note("memory/2026-02-01.md", "# 2026-02-01\n" + "".join(f"- {line} — [own] you, chat, 2026-02-01\n" for line in lines))
    index_mod.reindex(conn)
    yield conn
    conn.close()


def _digest(conn, words: str, near: dict[str, float] | None = None):
    door = door_for(conn)
    if near is not None:
        claims = index_mod.newest_claims(conn, limit=50)

        def nearest(**_kw):
            scored = [(hit, next((c for text, c in near.items() if text in hit.text), 0.56)) for hit in claims]
            return sorted(scored, key=lambda pair: -pair[1])
        door._semantic = lambda _words, _wait_s=None: retrieval.Semantic(nearest)      # type: ignore[method-assign]
    return door.digest(Turn(run="", words=words, depth=8), Seen())


def _pushed(conn, words: str, near: dict[str, float] | None = None) -> list[dict]:
    """The hit items a turn on `words` is handed, with the meaning arm answering `near` (a claim's words to its cosine, every other claim at 0.56) where nomic would."""
    return [u for u in _digest(conn, words, near).used if u.get("reason") == "hit"]


@pytest.mark.parametrize("question,near,claim", [(RESEARCH, {MEETUP: 0.72}, MEETUP), ("service the tests", None, FILLER[-1])],
                         ids=["research-question", "one-common-word"])
def test_a_loose_note_is_named_not_handed_over_and_tells_the_sentinel_nothing(notes, question, near, claim):
    """The meaning arm, or one word in common, found a note the question is not about."""
    digest = _digest(notes, question, near)
    assert digest.hinted == ("memory/2026-02-01.md",), "control: the loose note is named for the model to open"
    assert claim not in digest.block and claim not in digest.suffix, "a loose note's line was handed to the model"
    assert "memory_read" in digest.hits and "`memory/2026-02-01.md`" in digest.hits
    assert run_mod._hits(list(digest.used)) == 0, "a turn handed no line of a note told the sentinel of a recall"


@pytest.mark.parametrize("question,claim", [("What is my Example Bank account number?", ACCOUNT), ("Where does Theo live now?", PERSON)])
def test_a_question_about_an_account_or_a_person_still_tells(notes, question, claim):
    hits = _pushed(notes, question)
    assert claim in [h["claim"] for h in hits]
    assert run_mod._hits(hits) >= 1 and not next(h for h in hits if h["claim"] == claim).get("loose"), \
        f"{question!r} recalled {claim!r} and told the sentinel nothing"


def test_a_person_the_meaning_arm_found_too_tells_on_the_name_alone(notes):
    hits = _pushed(notes, "What is Theo's new address?", near={PERSON: 0.74})
    assert [h["claim"] for h in hits if not h.get("loose")] == [PERSON]
    assert run_mod._hits(hits) == 1


def test_a_name_that_carries_a_private_value_is_counted_not_named(notes):
    """A person note's path and title are the person's name, and a title can hold an ID, a long number or an address (`privatemarks` classes `n`, `i`, `d`, `e`)."""
    write_note("memory/people/theo-marsh.md", "# Theo Marsh\n\n- Plays bass in a jazz trio — [own] you, chat, 2026-02-02\n", title="Theo Marsh")
    write_note("memory/plans/wedding.md", "- Venue shortlist has three barns — [own] you, chat, 2026-02-02\n", title="Theo Marsh wedding")
    write_note("memory/plans/policy.md", "- Renewal falls in June — [own] you, chat, 2026-02-02\n", title="Policy ZX-4471-2209")
    write_note("memory/plans/landlord.md", "- Rent goes up in May — [own] you, chat, 2026-02-02\n", title="Mail from rentals@harbourlets.example")
    write_note("memory/plans/railway.md", "- Lay the ballast in October — [own] you, chat, 2026-02-02\n", title="Railway plan")
    index_mod.reindex(notes)
    near = {"jazz trio": 0.72, "three barns": 0.71, "Renewal falls": 0.70, "Rent goes up": 0.69}
    digest = _digest(notes, RESEARCH, near)
    assert digest.hinted == (), f"a note whose name is private was named: {digest.hinted}"
    for word in ("theo", "marsh", "zx-4471", "4471", "harbourlets", "rentals"):
        assert word not in digest.hits.lower(), f"the hint shows {word!r}"
    assert "4 notes whose name is private" in digest.hits and "memory_search" in digest.hits
    assert run_mod._hits(list(digest.used)) == 0
    shown = _digest(notes, RESEARCH, {"ballast": 0.72})
    assert shown.hinted == ("memory/plans/railway.md",) and "(Railway plan)" in shown.hits, "control: a plain title is named"


#: A research question, and day lines the assistant wrote in an earlier research chat, which share only its generic words.
SOURCES_ASK = "Research the three frameworks: for each, give all its sources, one line per source, and a short verdict."
RESTATED = ["Listed three sources for each option, one line each with all the links", "Each line names all three sources and the line it came from"]


@pytest.mark.parametrize("source,strong", [("[tainted-derived] assistant, chat", False), ("[tainted-derived] in area home, assistant, chat", False),
                                           ("[own] assistant, chat", True), ("[tainted-derived] you, chat", True)],
                         ids=["assistant-derived", "assistant-derived-in-an-area", "assistant-own", "owner-derived"])
def test_a_line_the_assistant_wrote_is_no_strong_hit_on_generic_words(notes, source, strong):
    """Both lines matched four common words ("each", "three", "line", "sources") and the meaning arm agreed, so they were handed over and the chat took the private posture."""
    write_note("memory/2026-03-04.md", "# 2026-03-04\n" + "".join(f"- {line} — {source}, 2026-03-04\n" for line in RESTATED))
    index_mod.reindex(notes)
    digest = _digest(notes, SOURCES_ASK, {RESTATED[0]: 0.74, RESTATED[1]: 0.73})
    handed = [u["claim"] for u in digest.used if u.get("reason") == "hit"]
    if strong:
        assert set(RESTATED) <= set(handed) and run_mod._hits(list(digest.used)) >= 1, "control: the owner's line on the same words is a strong hit"
        return
    assert not handed and run_mod._hits(list(digest.used)) == 0, f"an assistant-written line was a strong hit on generic words: {handed}"
    assert digest.hinted == ("memory/2026-03-04.md",), "the loose lines' note is named for the model to open"


def test_a_line_the_assistant_wrote_is_a_strong_hit_on_a_rare_word(notes):
    """A name or a term the common list lacks is a recall, whoever wrote the line: a question about a person still gets the assistant's note of them."""
    line = "Theo said the Hartley flat has a north facing balcony"
    write_note("memory/2026-03-04.md", f"# 2026-03-04\n- {line} — [tainted-derived] assistant, chat, 2026-03-04\n")
    index_mod.reindex(notes)
    hits = _pushed(notes, "Which way does Theo's balcony face?", near={line: 0.74})
    assert line in [h["claim"] for h in hits if not h.get("loose")] and run_mod._hits(hits) >= 1


@pytest.mark.slow
@pytest.mark.parametrize("question,near,opened,asks", [(RESEARCH, {MEETUP: 0.72}, False, False), (RESEARCH, {MEETUP: 0.72}, True, True),
                                                       ("What is my Example Bank account number?", None, False, True)],
                         ids=["research-question", "research-question-then-memory-read", "account-question"])
def test_a_tasks_web_search_asks_only_after_the_chat_read_a_note(
        real_gateway, notes, monkeypatch, question, near, opened, asks):  # noqa: F811
    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", real_gateway)
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", STANDING)
    cap = turn_mod.begin_turn("t-1", owner_text=question, session_id="chat-1")
    with capability_mod.use(cap):
        digest = _digest(notes, question, near)
        told = run_mod._hits(list(digest.used))
        assert not told or turn_mod.recalled(told), "the sentinel did not take the recall"
        if opened:
            assert digest.hinted, "control: the research question named the note"
            read = gateway_client.authorize(trace_id="t-1", span_id="s-read", ns="memory", tool="memory_read", tool_input={"path": digest.hinted[0]})
            assert read.allowed, f"the model's read of the named note was decided {read}"
    child = turn_mod.child_turn(cap, "t-1-task", "s-spawn")
    assert child, "the task was minted no capability"
    with capability_mod.use(child):
        search = gateway_client.authorize(trace_id="t-1-task", span_id="s-search", ns="memory", tool="web_search", parent_trace_id="t-1",
                                          parent_span_id="s-spawn", tool_input={"query": "Node.js latest LTS release 2026"})
    assert (search.needs_approval, search.allowed) == (asks, not asks), f"after {question!r} (opened {opened}) a task's web search was decided {search}"


#: The research question's turn was handed two assistant-written day-note lines that share only "each", "all",
#: "three", "line" and "sources" with it, and every task it spawned had its first web search carded for that recall.
W5_RECALLED = ("Each of the three Marrowick reports was compared and all of them fit on one line\n"
               "All the Hollin ledger sources were summarised line by line")
W5_QUESTION = ("Research task. Use 3 subagents in parallel: (1) the latest stable Python release and its 3 headline features, (2) the latest Node.js LTS "
               "release and its 3 headline features, (3) the latest stable Rust release and its 3 headline features. Each should search the web and "
               "read at least 2 sources. Wait for all three, then give me one combined comparison table plus a one-line verdict.")
W5_BRIEF = ("Find the latest stable Python release and its 3 headline features. Search the web and read at least 2 sources. "
            "Report the version number, the release date and the three features.")


@pytest.mark.slow
@pytest.mark.parametrize("brief,outside,asks", [(W5_BRIEF, False, False), ("Look up the Marrowick reports online.", False, True), (W5_BRIEF, True, True)],
                         ids=["brief-carries-none-of-it", "brief-carries-a-recalled-word", "a-recalled-line-from-outside"])
def test_a_task_holds_its_chats_recall_only_when_its_brief_carries_it(real_gateway, monkeypatch, brief, outside, asks):  # noqa: F811
    """A task is handed its brief and no history, so a note recalled for its parent's turn reaches it only in the brief's words."""
    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", real_gateway)
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", STANDING)
    cap = turn_mod.begin_turn("t-1", owner_text=W5_QUESTION, session_id="chat-w5")
    with capability_mod.use(cap):
        assert turn_mod.recalled(2, text=W5_RECALLED, outside=outside), "the sentinel did not take the recall"
        spawn = gateway_client.authorize(trace_id="t-1", span_id="s-spawn", ns="memory", tool="spawn",
                                         tool_input={"title": "Python latest stable release", "task": brief})
        assert spawn.allowed, f"control: the spawn was decided {spawn}"
        own = gateway_client.authorize(trace_id="t-1", span_id="s-own", ns="memory", tool="web_search",
                                       tool_input={"query": "latest stable Python release version 2025"})
        assert own.needs_approval, "the turn handed the notes searched words nobody typed with no card"
    child = turn_mod.child_turn(cap, "t-1-task", "s-spawn")
    assert child, "the task was minted no capability"
    with capability_mod.use(child):
        search = gateway_client.authorize(trace_id="t-1-task", span_id="s-search", ns="memory", tool="web_search", parent_trace_id="t-1",
                                          parent_span_id="s-spawn", tool_input={"query": "latest stable Python release version 2025"})
    assert (search.needs_approval, search.allowed) == (asks, not asks), f"a task whose brief is {brief!r} had its web search decided {search}"
