"""The persona over HTTP: what the assistant is called, what it calls the owner, `PERSONA.md`, what a turn is given from it, and its byte budget.

The four fields of the Persona tab are two settings (`assistant.name`, `assistant.owner`) and the two sections
of `PERSONA.md` (`core.agent.context.personaform`). A save writes the note first, as the ordinary note write: audited
and revertible, a 409 if it moved since the tab read it; then the settings. The preview builds what the next
conversation opens with from fields that have not been saved, by the same functions a turn calls.
"""

from __future__ import annotations

import contextlib

from fastapi import Body, HTTPException, Request

from core.api.v1._base import _conn, _writable, guarded, router
from core.api.v1.notes import _diverged_body
from core.agent.context import context as context_mod
from core.agent.context import persona as persona_mod
from core.agent.context import personaform as form
from core.memory import ports as memory_errors
from core.memory import ports as memory_types
from core.memory.factory import service as memory_service
from core.settings import store as settings_mod
from core.types import new_id

#: The longest name or form of address the tab takes: both sit in the identity sentence of every turn.
NAME_MAX = 60


def _bad(detail: str) -> HTTPException:
    return HTTPException(400, {"error": "bad_value", "detail": detail})


def _fields(body: dict) -> tuple[str, str, str, str]:
    """`(name, you, tone, rules)` of a request, each a string; the name may not be empty."""
    got = []
    for key in ("name", "you", "tone", "rules"):
        value = body.get(key, "")
        if not isinstance(value, str):
            raise _bad(f"{key} must be text")
        got.append(value.strip())
    name, you, tone, rules = got
    if not name:
        raise _bad("the assistant needs a name")
    if max(len(name), len(you)) > NAME_MAX:
        raise _bad(f"a name is at most {NAME_MAX} characters")
    return name, you, tone, rules


def _current_note() -> str:
    """`PERSONA.md` as it stands; "" when there is none yet."""
    try:
        return memory_service().read_note(memory_types.PERSONA_FILE)
    except (FileNotFoundError, memory_errors.MemoryServiceError):
        return ""


def _view(request: Request) -> dict:
    sha, _block, _body = memory_service().read_for_write(memory_types.PERSONA_FILE)
    sha = None if sha == memory_types.NEW_FILE else sha
    with contextlib.closing(_conn(request)) as c:
        assembled = context_mod.first_turn_prefix(c)
        name = str(settings_mod.get(c, "assistant.name") or "")
        you = str(settings_mod.get(c, "assistant.owner") or "")
    shown = persona_mod.persona_view()
    tone, rules = form.parse_note(shown["text"])
    return {**shown, "sha256": sha, "assembled": assembled, "name": name, "you": you, "tone": tone,
            "rules": rules, "tokens": form.tokens(shown["text"])}


@router.get("/memory/persona")
def memory_persona(request: Request) -> dict:
    """`{name, you, tone, rules, text, tokens, sha256, assembled, bytes_used, bytes_budget, cut}`; a null `sha256` is
    no file (a save names `NEW_FILE`). `assembled` comes from the functions a turn calls; `cut` means a turn
    gets only the head; `tokens` is the persona's size in tokens, which rides with every turn."""
    return _view(request)


@guarded.put("/memory/persona")
def memory_persona_save(request: Request, body: dict = Body(...)) -> dict:
    """`{name, you, tone, rules, expect_sha256}`: compile the tone and the instructions into `PERSONA.md` and
    save the name and the form of address. The note is written first, against `expect_sha256` (what the tab
    last read; `NEW_FILE` for no file); a note that moved since is a 409 `changed` and nothing is written.
    Answers what `GET` does."""
    name, you, tone, rules = _fields(body)
    expect = str(body.get("expect_sha256") or memory_types.NEW_FILE)
    note = form.compile_note(tone, rules)
    if note != _current_note():
        with contextlib.closing(_writable(request)) as c:
            try:
                memory_service(c).write_note(
                    memory_types.PERSONA_FILE, note, actor="owner:api", trace_id=new_id(),
                    expected_sha256=expect)
            except memory_errors.WriteConflict as exc:
                raise HTTPException(409, _diverged_body(exc)) from None
            except memory_errors.MemoryServiceError as exc:
                raise _bad(str(exc)) from None
    with contextlib.closing(_writable(request)) as c:
        try:
            # A blank form of address is no override: the default applies again ("the user", and the prompt says to speak to them as "you").
            settings_mod.set_values(c, {"assistant.name": name, **({"assistant.owner": you} if you else {})})
            if not you:
                settings_mod.clear(c, "assistant.owner")
        except settings_mod.BadValue as exc:
            c.rollback()
            raise _bad(str(exc)) from None
        c.commit()
    return _view(request)


@router.post("/memory/persona/preview")
def memory_persona_preview(request: Request, body: dict = Body(...)) -> dict:
    """`{name, you, tone, rules}` as they stand in the tab, not saved: `{assembled, tokens, bytes_used, bytes_budget,
    cut}`, the start of the next conversation exactly as a turn would read it with these fields."""
    name, you, tone, rules = _fields({**body, "name": body.get("name") or "Assistant"})
    note = form.compile_note(tone, rules)
    cap = persona_mod.persona_bytes()
    shown, cut = memory_types.cut_on_line(note, cap, memory_types.PERSONA_FILE)
    with contextlib.closing(_conn(request)) as c:
        assembled = context_mod.first_turn_prefix(
            c, name=name, owner=you or persona_mod.owner_name(None), note=shown)
    return {"assembled": assembled, "tokens": form.tokens(note), "bytes_used": len(note.encode("utf-8")),
            "bytes_budget": cap, "cut": cut}
