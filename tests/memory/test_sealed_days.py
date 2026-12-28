"""A sealed area is sealed in the days too (`app/spacescope.py`, `adapters/index.hidden`)."""

from __future__ import annotations

import pytest

from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.app import spacescope
from core.memory.domain import claimid
from core.memory.door import Turn
from core.memory.wiring import door_for
from core.sessions import store as sessions_mod
from core.spaces.adapters.layouts import SqliteLayouts
from core.spaces.ports import Layout
from tests.doubles import write_note
from tests.memory.test_memory import mem  # noqa: F401  (the fixture those tests run on)
from tests.memory.test_space_scope import Seen, chat_in, digest, home  # noqa: F401  (the spaces these tests seal)

SAID = "The nas01 vault hint is the orange kettle"
WORDS = "nas01 vault hint"
#: What each way in says when it HANDS OVER something (the query is echoed in a miss, so a word of it proves nothing): a hit's fence, the claim's own words, a conversation line.
HANDED = {"digest": "kettle", "search": "<note path", "read": "kettle", "conversations": " · conversation "}


def handed(got: dict[str, str]) -> dict[str, str]:
    return {way: text for way, text in got.items() if HANDED[way] in text}


def said_in(conn, space: str | None, text: str = SAID) -> tuple[str, str]:
    """`text` said in a new chat filed under `space`, kept by the model's `memory_write` and sitting in the conversation: `(the run, the session)`."""
    run = chat_in(conn, space)
    session = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?", (run,)).fetchone()[0]
    sessions_mod.append(conn, session, "user", f"{text}, please keep it")
    answer = door_for(conn).memory_write(text, turn=Turn(run=run, id="w1"), posture=Seen())
    assert str(answer).startswith("Kept in"), answer
    return run, session


def day_note() -> str:
    return folder.daily_path(folder.today())


def every_way_in(conn, run: str) -> dict[str, str]:
    """What a chat gets back, by each way it can ask memory about `WORDS`."""
    door, turn = door_for(conn), Turn(run=run, id="c9")
    return {"digest": digest(conn, run, WORDS),
            "search": str(door.memory_search(WORDS, turn=turn, posture=Seen())),
            "read": str(door.memory_read(day_note(), turn=turn, posture=Seen())),
            "conversations": str(door.memory_search("keep it", scope="conversations", turn=turn, posture=Seen()))}


def test_a_fact_said_in_a_sealed_spaces_chat_carries_its_area(home):
    conn, _ = home
    said_in(conn, "homelab")
    assert "in area homelab, assistant, chat" in folder.read(day_note())
    assert index_mod.search_claims(conn, WORDS)[0].area == "homelab", "the index holds the area of the line, from the file"


@pytest.mark.parametrize("elsewhere", ["work", None])
def test_a_fact_said_in_a_sealed_spaces_chat_is_not_returned_by_any_way_into_another_chat(home, elsewhere):
    conn, _ = home
    said_in(conn, "homelab")
    got = every_way_in(conn, chat_in(conn, elsewhere))
    assert not handed(got), handed(got)


def test_the_same_fact_is_found_by_every_way_in_the_space_it_was_said_in(home):
    conn, _ = home
    said_in(conn, "homelab")
    assert set(handed(every_way_in(conn, chat_in(conn, "homelab")))) == set(HANDED)


def test_the_digest_fallback_for_an_empty_head_does_not_carry_it_either(home):
    conn, _ = home
    write_note("MEMORY.md", "# Memory\n")
    said_in(conn, "homelab")
    block = digest(conn, chat_in(conn, "work"), "")
    block_with_words = digest(conn, chat_in(conn, "work"), "nothing alike")
    assert "kettle" not in block and "kettle" not in block_with_words


def test_a_day_note_read_keeps_its_line_numbers_and_leaves_only_the_sealed_line_out(home):
    conn, _ = home
    write_note(day_note(), f"# {folder.today()}\n- The office printer was serviced — you, chat, {folder.today()}\n")
    said_in(conn, "homelab")
    got = str(door_for(conn).memory_read(day_note(), turn=Turn(run=chat_in(conn, "work"), id="c1"), posture=Seen()))
    assert "printer was serviced" in got and "kettle" not in got
    assert len(got.split("\n")) >= 4, "a blank takes the line's place, so `from` and `lines` still mean what they did"


def test_an_open_spaces_facts_are_tagged_too_and_are_hidden_the_day_the_owner_seals_it(home):
    conn, connect = home
    SqliteLayouts(connect).keep("homelab", Layout(sealed=False))
    said_in(conn, "homelab")
    assert "search" in handed(every_way_in(conn, chat_in(conn, "work"))), "open: every chat finds it"
    SqliteLayouts(connect).keep("homelab", Layout(sealed=True))
    assert not handed(every_way_in(conn, chat_in(conn, "work"))), "sealed later: the line that was already written is shut with the area"


def test_a_chat_in_no_space_tags_nothing(home):
    conn, _ = home
    said_in(conn, None)
    assert "in area" not in folder.read(day_note())
    assert "search" in handed(every_way_in(conn, chat_in(conn, "work")))


def test_a_fact_curation_filed_to_a_sealed_area_hides_the_day_line_it_was_built_on(home):
    conn, _ = home
    said_in(conn, None, "The homelab backup passphrase hint is the green kettle")
    parent = claimid.claim_id(day_note(), "The homelab backup passphrase hint is the green kettle", 0)
    write_note("memory/areas/homelab.md", f"## Claims\n- The backup passphrase hint is a kettle — built on {parent}, curation, from {day_note()}, {folder.today()}")
    index_mod.reindex(conn)
    ask = "backup passphrase hint kettle"
    here, there = chat_in(conn, "homelab"), chat_in(conn, "work")
    assert "<note path" in str(door_for(conn).memory_search(ask, turn=Turn(run=here, id="c1"), posture=Seen()))
    assert "<note path" not in str(door_for(conn).memory_search(ask, turn=Turn(run=there, id="c2"), posture=Seen()))
    for found in (digest(conn, there, ask), door_for(conn).memory_read(day_note(), turn=Turn(run=there, id="c3"), posture=Seen())):
        assert "kettle" not in str(found)


def test_an_area_no_space_owns_can_be_sealed_and_is_shut_to_every_chat_until_it_is_opened(home):
    conn, _ = home
    write_note("memory/areas/health.md", "## Claims\n- The owner takes 10 mg of vitamin in the morning — you, chat, 2026-03-01")
    index_mod.reindex(conn)
    ask, chats = "vitamin morning", [chat_in(conn, "homelab"), chat_in(conn, "work"), chat_in(conn, None)]
    assert all("<note path" in str(door_for(conn).memory_search(ask, turn=Turn(run=run, id="c1"), posture=Seen())) for run in chats), "open until sealed"
    spacescope.seal_area(conn, "health", True)
    for run in chats:
        assert "<note path" not in str(door_for(conn).memory_search(ask, turn=Turn(run=run, id="c2"), posture=Seen()))
        assert str(door_for(conn).memory_read("memory/areas/health.md", turn=Turn(run=run, id="c3"), posture=Seen())).startswith("Refused")
    assert "vitamin" in index_mod.search_claims(conn, ask)[0].text, "the owner's own pages and curation still read it"
    spacescope.seal_area(conn, "health", False)
    assert all("<note path" in str(door_for(conn).memory_search(ask, turn=Turn(run=run, id="c4"), posture=Seen())) for run in chats)


def test_a_sealed_area_with_no_space_is_listed_with_the_seals_and_a_space_s_own_is_not_double_counted(home):
    conn, _ = home
    spacescope.seal_area(conn, "health", True)
    assert spacescope.sealed_areas(conn) == frozenset({"health", "homelab"})
    spacescope.seal_area(conn, "health", False)
    assert spacescope.sealed_areas(conn) == frozenset({"homelab"})


def test_a_database_that_cannot_say_which_areas_are_sealed_reads_no_day_line_either(home, monkeypatch):
    conn, _ = home
    said_in(conn, "homelab")
    run = chat_in(conn, "work")

    def broken(_conn, _trace):
        raise spacescope.ScopeUnreadable("the manifest of the space homelab does not name its memory area")

    monkeypatch.setattr(spacescope, "sealed_from", broken)
    got = every_way_in(conn, run)
    assert "kettle" not in " ".join(got.values()) and got["digest"] == ""


def test_curation_files_a_claim_built_on_a_tagged_day_line_to_its_area_whatever_the_model_says(home):
    """A model may file the line under the head or a person, which are everyone's: a line that carries an area goes to that area's note, so the seal goes with the fact."""
    from tests.memory.test_curate import Scripted
    from tests.doubles import scripted_asker
    from core.memory.app import curate as curate_mod

    conn, _ = home
    day = folder.today()
    write_note(day_note(), f"# {day}\n- The nas01 vault hint is the orange kettle — [own] in area homelab, you, chat, {day}\n")
    index_mod.reindex(conn)
    model = Scripted({"promote": [{"from": "D1", "claim": "The nas01 vault hint is the orange kettle.", "quote": "The nas01 vault hint is the orange kettle"}], "supersede": []})
    done = curate_mod.curate(conn, trace_id="cur1", day=day, asker=scripted_asker(model))
    assert "kettle" in folder.read("memory/areas/homelab.md"), done.decisions
    assert "kettle" not in folder.read(folder.MEMORY_FILE), "never the head"
    assert [d["decision"] for d in done.decisions] == ["area-file"]


def test_a_claim_the_model_files_under_another_area_still_goes_to_the_area_the_line_names(home):
    from tests.memory.test_curate import Scripted
    from tests.doubles import scripted_asker
    from core.memory.app import curate as curate_mod

    conn, _ = home
    day = folder.today()
    write_note(day_note(), f"# {day}\n- The nas01 vault hint is the orange kettle — [own] in area homelab, you, chat, {day}\n")
    index_mod.reindex(conn)
    model = Scripted({"promote": [{"from": "D1", "claim": "The nas01 vault hint is the orange kettle.", "area": "work",
                                   "quote": "The nas01 vault hint is the orange kettle"}], "supersede": []})
    curate_mod.curate(conn, trace_id="cur2", day=day, asker=scripted_asker(model))
    assert "kettle" in folder.read("memory/areas/homelab.md") and "kettle" not in folder.read("memory/areas/work.md")


def test_a_line_the_owner_sealed_the_area_of_after_its_space_was_removed_is_still_curated_into_that_area_never_the_head(home):
    """A space's removal takes its area off the list a claim may be filed under (`areas.slugs`)."""
    from core.spaces.adapters.store import SqliteSpaces
    from tests.memory.test_curate import Scripted
    from tests.doubles import scripted_asker
    from core.memory.app import curate as curate_mod

    conn, connect = home
    day = folder.today()
    write_note(day_note(), f"# {day}\n- The nas01 vault hint is the orange kettle — [own] in area homelab, you, chat, {day}\n")
    assert SqliteSpaces(connect).remove("homelab")
    spacescope.seal_area(conn, "homelab", True)
    index_mod.reindex(conn)
    model = Scripted({"promote": [{"from": "D1", "claim": "The nas01 vault hint is the orange kettle.", "quote": "The nas01 vault hint is the orange kettle"}], "supersede": []})
    done = curate_mod.curate(conn, trace_id="cur3", day=day, asker=scripted_asker(model))
    assert "kettle" not in folder.read(folder.MEMORY_FILE), "never the head"
    assert "kettle" in folder.read("memory/areas/homelab.md"), done.decisions
    assert [d["decision"] for d in done.decisions] == ["area-file"]
    assert not handed(every_way_in(conn, chat_in(conn, "work")))


def test_a_removed_spaces_conversations_are_shut_with_its_area_once_the_owner_seals_the_area(home):
    """Removing a space sets its chats' `space` to NULL and drops its layout."""
    from core.spaces.adapters.store import SqliteSpaces

    conn, connect = home
    SqliteLayouts(connect).keep("homelab", Layout(sealed=False))                 # a sealed space's area stays sealed on removal (`SqliteSpaces.remove`), so this one was left open
    in_homelab, session = said_in(conn, "homelab")
    assert SqliteSpaces(connect).remove("homelab")
    assert conn.execute("SELECT space FROM sessions WHERE id = ?", (session,)).fetchone()[0] is None, "control: the removal forgets the chat's space"
    assert "conversations" in handed(every_way_in(conn, chat_in(conn, "work"))), "control: an area nobody sealed is open, and so are its turns"
    spacescope.seal_area(conn, "homelab", True)
    for elsewhere in ("work", None):
        assert not handed(every_way_in(conn, chat_in(conn, elsewhere))), elsewhere


def test_a_sealed_space_that_is_removed_leaves_its_area_sealed_to_every_chat_without_the_owner_sealing_it_again(home):
    """The seal lived in the space's layout, which goes with the space: it is copied into `area_seals` in the removal's own transaction, so nothing is open between the two."""
    from core.spaces.adapters.store import SqliteSpaces

    conn, connect = home
    in_homelab, session = said_in(conn, "homelab")
    assert spacescope.closed_to(conn, chat_in(conn, "work")) == {"homelab"}, "control: sealed while the space stands"
    assert SqliteSpaces(connect).remove("homelab")
    assert "homelab" in spacescope.sealed_slugs(conn)
    for elsewhere in ("work", None):
        run = chat_in(conn, elsewhere)
        assert "homelab" in spacescope.closed_to(conn, run), elsewhere
        assert not handed(every_way_in(conn, run)), elsewhere
    spacescope.seal_area(conn, "homelab", False)
    assert "search" in handed(every_way_in(conn, chat_in(conn, "work"))), "the owner opens it on the Memory tab as any area no space owns"


def test_an_open_space_that_is_removed_leaves_its_area_open_as_it_was(home):
    from core.spaces.adapters.store import SqliteSpaces

    conn, connect = home
    SqliteLayouts(connect).keep("homelab", Layout(sealed=False))
    said_in(conn, "homelab")
    assert SqliteSpaces(connect).remove("homelab")
    assert spacescope.sealed_slugs(conn) == frozenset()
    assert "search" in handed(every_way_in(conn, chat_in(conn, "work")))


def test_a_removed_spaces_conversations_come_back_when_the_owner_opens_the_area_again(home):
    from core.spaces.adapters.store import SqliteSpaces

    conn, connect = home
    said_in(conn, "homelab")
    SqliteSpaces(connect).remove("homelab")
    spacescope.seal_area(conn, "homelab", True)
    assert "conversations" not in handed(every_way_in(conn, chat_in(conn, "work")))
    spacescope.seal_area(conn, "homelab", False)
    assert "conversations" in handed(every_way_in(conn, chat_in(conn, "work")))


def test_a_space_installed_again_under_the_name_of_a_removed_one_reads_the_chats_its_area_held(home):
    """The new space owns the area, so its own chats read the old chats of that area; another space's still cannot."""
    from core.spaces.adapters.store import SqliteSpaces
    from core.spaces.domain.manifest import parse

    conn, connect = home
    said_in(conn, "homelab")
    SqliteSpaces(connect).remove("homelab")
    SqliteSpaces(connect).save(parse(HOMELAB_AGAIN), "checked:lab")
    SqliteLayouts(connect).keep("lab", Layout(sealed=True))
    assert "conversations" in handed(every_way_in(conn, chat_in(conn, "lab")))
    assert "conversations" not in handed(every_way_in(conn, chat_in(conn, "work")))


def test_the_owners_remember_in_a_chat_of_a_space_is_tagged_with_the_spaces_area(home):
    from core import chat as chat_mod

    conn, _ = home
    session = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?", (chat_in(conn, "homelab"),)).fetchone()[0]
    said = chat_mod._do_what_was_asked(conn, "remember: the nas01 vault hint is the green teapot", trace_id="t-rem", session_id=session)
    assert "kept it" in said or "kept" in said
    [claim] = [c for c in folder.claims(day_note()) if "teapot" in c.text]
    assert claim.source.startswith("[own] in area homelab, you, chat ") and session[:8] in claim.source
    assert "<note path" not in str(door_for(conn).memory_search("nas01 vault teapot", turn=Turn(run=chat_in(conn, "work"), id="c1"), posture=Seen()))


def test_a_fact_curation_extracts_from_a_sealed_spaces_conversation_carries_the_area(home):
    from tests.memory.test_curate import Scripted, _say
    from tests.doubles import scripted_asker
    from core.memory.app import extract as extract_mod

    conn, _ = home
    day = "2026-09-23"
    _say(conn, day, "s1homelab", "user", "CODEWORD-KEEL is the nas01 vault engine model")
    from core.sessions import rail as rail_mod

    assert rail_mod.set_space(conn, "s1homelab", "homelab")
    model = Scripted({"claims": [{"claim": "the nas01 vault engine model is CODEWORD-KEEL", "quote": "CODEWORD-KEEL is the nas01 vault engine model", "message": "M1"}]})
    done = extract_mod.extract(conn, day=day, trace_id="e1", asker=scripted_asker(model))
    assert done.extracted
    [claim] = folder.claims(folder.daily_path(day))
    assert claim.source.startswith("[own] in area homelab, extracted from conversation s1homela"), claim.source


def test_the_backfill_tags_the_lines_already_written_from_a_chat_of_a_space_and_nothing_else(home):
    """Lines written before the tag existed: a line whose source names its conversation."""
    from core.memory.adapters import access
    from core.memory.adapters import areatag

    conn, _ = home
    day = folder.today()
    in_homelab = chat_in(conn, "homelab")
    session = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?", (in_homelab,)).fetchone()[0]
    elsewhere = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?", (chat_in(conn, "work"),)).fetchone()[0]
    named, logged, other, lost = ("The vault hint names its chat", "The vault hint was logged by a run", "The printer hint names a chat of work", "The vault hint has no trail")
    write_note(day_note(), f"# {day}\n- {named} — [own] you, chat {session[:8]}, {day}\n- {logged} — [tainted-derived] assistant, chat, {day}\n"
                           f"- {other} — [own] you, chat {elsewhere[:8]}, {day}\n- {lost} — [own] you, chat, {day}\n")
    index_mod.reindex(conn)
    access.record(conn, run=in_homelab, turn="w1", kind="write", tool="memory_write", posture=None, path=day_note(), line=3, claim_id=claimid.claim_id(day_note(), logged, 0))

    assert areatag.backfill(conn) == 3
    text = folder.read(day_note())
    assert f"- {named} — [own] in area homelab, you, chat {session[:8]}, {day}" in text
    assert f"- {logged} — [tainted-derived] in area homelab, assistant, chat, {day}" in text
    assert f"- {other} — [own] in area work, you, chat {elsewhere[:8]}" in text, "a chat of another space names that space's area"
    assert f"- {lost} — [own] you, chat, {day}" in text, "no trail, no tag"
    area = {c.text: c.area for c in index_mod.search_claims(conn, "vault hint", limit=9)}
    assert (area[named], area[logged], area[lost]) == ("homelab", "homelab", "")
    assert areatag.backfill(conn) == 0
    found = str(door_for(conn).memory_search("vault hint", limit=9, turn=Turn(run=chat_in(conn, "work"), id="c1"), posture=Seen()))
    assert "no trail" in found and "names its chat" not in found and "logged by a run" not in found


def test_the_backfill_tags_a_sealed_chats_old_lines_after_the_agent_moved_its_row_out(home):
    """The console's record says where the owner filed the chat; the row the agent moved to no space does not decide."""
    from core.memory.adapters import access
    from core.memory.adapters import areatag

    conn, _ = home
    day = folder.today()
    run = chat_in(conn, "homelab")
    session = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?", (run,)).fetchone()[0]
    conn.execute("UPDATE sessions SET space = NULL WHERE id = ?", (session,))
    conn.commit()
    named, logged = "The vault hint names its moved chat", "The vault hint was logged by the moved chat"
    write_note(day_note(), f"# {day}\n- {named} — [own] you, chat {session[:8]}, {day}\n- {logged} — [tainted-derived] assistant, chat, {day}\n")
    index_mod.reindex(conn)
    access.record(conn, run=run, turn="w1", kind="write", tool="memory_write", posture=None, path=day_note(), line=3, claim_id=claimid.claim_id(day_note(), logged, 0))

    assert areatag.backfill(conn) == 2
    text = folder.read(day_note())
    assert f"- {named} — [own] in area homelab, you, chat {session[:8]}, {day}" in text
    assert f"- {logged} — [tainted-derived] in area homelab, assistant, chat, {day}" in text


def test_the_service_tags_and_seals_areas(home):
    from core.memory.adapters.inprocess import InProcessMemoryService

    conn, _ = home
    service = InProcessMemoryService(conn)
    assert service.area_tagged("you, chat", run=chat_in(conn, "homelab")) == "in area homelab, you, chat"
    assert service.area_tagged("you, chat", run=chat_in(conn, None)) == "you, chat"
    service.seal_area("health", True)
    assert service.sealed_areas() == frozenset({"health", "homelab"})


def test_a_tagged_line_stays_shut_in_a_note_it_was_moved_to_and_the_owners_pin_of_it_is_read_everywhere(home):
    conn, _ = home
    write_note("notes/vault.md", f"- {SAID} — [own] in area homelab, assistant, chat, 2026-11-15\n")
    write_note("MEMORY.md", f"# Memory\n\n## Pinned\n- {PINNED_COLOUR} — [own] pin of 0123456789abcdef, in area homelab, assistant, chat, 2026-11-15\n")
    index_mod.reindex(conn)
    work = Turn(run=chat_in(conn, "work"), id="c1")
    assert "<note path" not in str(door_for(conn).memory_search(WORDS, turn=work, posture=Seen()))
    assert conn.execute("SELECT area FROM claims WHERE kind = 'head' AND text LIKE '%colour of the kettle%'").fetchone()[0] == "", "the head is the owner's"
    assert PINNED_COLOUR in digest(conn, chat_in(conn, None), "anything at all")


PINNED_COLOUR = "The owner prefers the colour of the kettle"
HOMELAB_AGAIN = {"name": "lab", "title": "Lab", "icon": "server", "memory": {"area": "homelab"}}


def test_a_day_note_read_in_another_spelling_of_its_path_leaves_the_sealed_line_out_too(home):
    """A disk that ignores case opens `MEMORY/<day>.md` as `memory/<day>.md`: the lines to blank are found by the note's own spelling, not the model's."""
    conn, _ = home
    said_in(conn, "homelab")
    spelled = f"MEMORY/{folder.today()}.md"
    got = str(door_for(conn).memory_read(spelled, turn=Turn(run=chat_in(conn, "work"), id="c1"), posture=Seen()))
    assert "kettle" not in got
    assert "kettle" in str(door_for(conn).memory_read(day_note(), turn=Turn(run=chat_in(conn, "homelab"), id="c2"), posture=Seen())), "and the space's own chat still reads it"


def test_the_backfill_reads_the_conversations_and_the_access_log_once_however_many_lines_it_looks_at(home):
    from core.memory.adapters import areatag

    conn, _ = home
    day = folder.today()
    write_note(day_note(), f"# {day}\n" + "".join(f"- Untraceable fact number {i} — [own] you, chat, {day}\n" for i in range(40)))
    index_mod.reindex(conn)
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    assert areatag.backfill(conn) == 0
    conn.set_trace_callback(None)
    assert sum("FROM sessions" in sql for sql in seen) <= 1 and sum("memory_access" in sql for sql in seen) <= 1, seen[:6]


def test_the_backfill_never_tags_a_line_the_index_has_moved_off(home):
    """The claim index can be behind the note: a line number whose text is no longer the row's is left alone, or the tag would land on another line and keep that line's own from ever being written."""
    from core.memory.adapters import areatag, store

    conn, _ = home
    day = folder.today()
    session = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?", (chat_in(conn, "homelab"),)).fetchone()[0]
    mine, other = "The vault hint was said in the homelab chat", "The office printer hint has no trail"
    write_note(day_note(), f"# {day}\n- {mine} — [own] you, chat {session[:8]}, {day}\n- {other} — [own] you, chat, {day}\n")
    index_mod.reindex(conn)
    store.resolve(day_note()).write_text(f"# {day}\n- {other} — [own] you, chat, {day}\n- {mine} — [own] you, chat {session[:8]}, {day}\n", encoding="utf-8")
    assert areatag.backfill(conn) == 0
    assert "in area" not in folder.read(day_note())


def test_a_note_read_in_another_case_of_an_accented_name_blanks_the_sealed_line_too(home):
    """SQLite's `lower()` folds only ASCII, so `people/JOSÉ.md` was not `people/José.md` to it: a disk that ignores case opens the one as the other, and the sealed line showed."""
    conn, _ = home
    write_note("memory/people/José.md", f"- {SAID} — [own] in area homelab, assistant, chat, 2026-11-15\n- Likes tea — [own] you, chat, 2026-11-15\n")
    index_mod.reindex(conn)
    shut = ("memory/areas/homelab.md",)
    assert index_mod.hidden_lines(conn, "memory/people/José.md", shut) == {1}
    assert index_mod.hidden_lines(conn, "memory/people/JOSÉ.md", shut) == {1}
    assert index_mod.hidden_lines(conn, "memory/people/MARIA.md", shut) == frozenset()


def test_a_note_stored_decomposed_is_blanked_when_it_is_asked_for_composed_and_the_other_way_round(home):
    """HFS+ and Finder spell `é` as `e` and a combining accent; a model types the composed one, and APFS opens either as the same file. `casefold` alone does not compose, so the sealed line showed."""
    import unicodedata

    conn, _ = home
    nfd, nfc = (unicodedata.normalize(form, "memory/people/Zoé.md") for form in ("NFD", "NFC"))
    assert nfd != nfc
    write_note(nfd, f"- {SAID} — [own] in area homelab, assistant, chat, 2026-11-15\n- Likes tea — [own] you, chat, 2026-11-15\n")
    index_mod.reindex(conn)
    shut = ("memory/areas/homelab.md",)
    for asked in (nfd, nfc, nfc.replace("Zoé", "ZOÉ"), nfd.replace("Zoe", "ZOE")):
        assert index_mod.hidden_lines(conn, asked, shut) == {1}, asked


def test_an_area_note_named_in_accented_capitals_is_shut_when_its_area_is_sealed(home):
    conn, _ = home
    write_note("memory/areas/JOSÉ.md", "## Claims\n- The zeppelin hangar hint is the plaid kettle — you, chat, 2026-03-01")
    index_mod.reindex(conn)
    assert index_mod.search_claims(conn, "zeppelin hangar"), "control: the owner's own pages read it"
    assert index_mod.search_claims(conn, "zeppelin hangar", exclude_paths=("memory/areas/josé.md",)) == []


def test_an_area_note_stored_decomposed_is_shut_by_the_area_asked_for_composed(home):
    import unicodedata

    conn, _ = home
    write_note(unicodedata.normalize("NFD", "memory/areas/ÉLAN.md"), "## Claims\n- The marmalade dirigible hint is the teal kettle — you, chat, 2026-03-01")
    index_mod.reindex(conn)
    assert index_mod.search_claims(conn, "marmalade dirigible"), "control: the owner's own pages read it"
    for slug in (unicodedata.normalize("NFC", "élan"), unicodedata.normalize("NFD", "élan")):
        assert index_mod.search_claims(conn, "marmalade dirigible", exclude_paths=(f"memory/areas/{slug}.md",)) == [], slug


def test_the_backfill_goes_by_the_newest_write_of_a_line_and_a_no_space_chat_that_wrote_it_last_leaves_it_untagged(home):
    """A line a chat of a space wrote and a chat of no space wrote again afterwards is the second's: tagging it with the first's area would shut a fact the owner said in the open."""
    from core.memory.adapters import access
    from core.memory.adapters import areatag

    conn, _ = home
    day = folder.today()
    spaced, open_chat = chat_in(conn, "homelab"), chat_in(conn, None)
    kept, rewritten = "The vault hint was written in the homelab chat", "The printer hint was written in both chats"
    write_note(day_note(), f"# {day}\n- {kept} — [tainted-derived] assistant, chat, {day}\n- {rewritten} — [tainted-derived] assistant, chat, {day}\n")
    index_mod.reindex(conn)
    for run, text, line in ((spaced, kept, 2), (spaced, rewritten, 3), (open_chat, rewritten, 3)):
        access.record(conn, run=run, turn="w1", kind="write", tool="memory_write", posture=None, path=day_note(), line=line, claim_id=claimid.claim_id(day_note(), text, 0))

    assert areatag.backfill(conn) == 1
    text = folder.read(day_note())
    assert f"- {kept} — [tainted-derived] in area homelab, assistant, chat, {day}" in text
    assert f"- {rewritten} — [tainted-derived] assistant, chat, {day}" in text
