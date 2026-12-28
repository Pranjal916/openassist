"""One turn, one home — the two faces are translators over `core.chat.turn`."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

# The fixture is imported rather than copied: it scripts the model and makes any outbound socket a red test,
# and a second hand-rolled copy of that would be a second place for the containment guard to be got wrong.
from tests.api.test_compat_parity import wired  # noqa: F401  (a pytest fixture, used by name)

REPO = Path(__file__).resolve().parents[2]

def _source(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    assert len(text) > 500, f'{path} is too small to be the module this file is about'
    return text


#: The launcher functions the census looks for, keyed by the module each lives in.
_LAUNCHER_MODULES = {"core.agent.loop.runbus": "launch", "core.agent.loop.relay": "launch_in_the_room"}


def _resolve_relative_import(package: str, level: int, module: str | None) -> str:
    """The absolute dotted name a relative `from` import resolves to."""
    parts = package.split(".") if package else []
    base = ".".join(parts[: len(parts) - level + 1]) if level else package
    return f"{base}.{module}" if module else base


def _launcher_names(tree: ast.AST, package: str = "core.agent.loop") -> tuple[set[str], set[str]]:
    """The names THIS FILE's own imports bind to a launcher MODULE."""
    modules: set[str] = set()
    functions: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in _LAUNCHER_MODULES and alias.asname:
                    modules.add(alias.asname)
        elif isinstance(node, ast.ImportFrom):
            resolved = (
                _resolve_relative_import(package, node.level, node.module)
                if node.level else node.module
            )
            if resolved == "core.agent.loop":
                for alias in node.names:
                    full = f"{resolved}.{alias.name}"
                    if full in _LAUNCHER_MODULES:
                        modules.add(alias.asname or alias.name)
            elif resolved in _LAUNCHER_MODULES:
                wanted = _LAUNCHER_MODULES[resolved]
                for alias in node.names:
                    if alias.name == wanted:
                        functions.add(alias.asname or alias.name)
    return modules, functions


def _calls_the_launcher(tree: ast.AST, package: str = "core.agent.loop") -> bool:
    """Whether `tree` reaches a launcher under ANY name ITS OWN imports resolve to one."""
    modules, functions = _launcher_names(tree, package)
    attrs = set(_LAUNCHER_MODULES.values())
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and node.attr in attrs
                and isinstance(node.value, ast.Name) and node.value.id in modules):
            return True
        if isinstance(node, ast.Name) and node.id in functions:
            return True
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "getattr" and len(node.args) >= 2
                and isinstance(node.args[0], ast.Name) and node.args[0].id in modules
                and isinstance(node.args[1], ast.Constant) and node.args[1].value in attrs):
            return True
    return False


def test_core_chat_is_the_only_place_in_the_product_a_chat_turn_is_launched():
    """The claim behind the file's title, measured over the tree rather than asserted."""
    callers = sorted(
        path.relative_to(REPO).as_posix()
        for path in (REPO / "core").rglob("*.py")
        if _calls_the_launcher(
            ast.parse(path.read_text(encoding="utf-8")),
            package=".".join(path.relative_to(REPO).parent.parts),
        )
    )
    assert callers == ["core/agent/subagents/_shared.py", "core/cell/api.py", "core/chat.py"], (
        f"a run is started from somewhere new: {callers}. There are three homes and they "
        f"are one per concern — the door's, which picks a launcher, the room's, and the "
        f"background kind's. A fourth is a second pipeline in its first hour.")


#: The background home, read as code rather than as text: a launch spelled across lines, or
#: with its kind passed positionally or by a variable, is still exactly one call to count.
SUBAGENTS = REPO / "core" / "agent" / "subagents" / "_shared.py"


def _launch_calls(tree) -> list:
    import ast

    return [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr == "launch" and isinstance(node.func.value, ast.Name)
        and node.func.value.id in ("runbus", "runbus_mod")
    ]


def _passes_the_background_kind(call) -> bool:
    import ast

    return any(k.arg == "kind" and isinstance(k.value, ast.Name) and k.value.id == "KIND"
               for k in call.keywords)


def test_the_background_home_can_only_start_a_background_run():
    """The teeth behind the third home: `core/agent/subagents/_shared.py` holds ONE launch, and it passes `kind=KIND`."""
    import ast

    from core.agent.subagents import tasks as subagents

    assert subagents.KIND == "subagent"
    calls = _launch_calls(ast.parse(_source(SUBAGENTS)))
    assert len(calls) == 1, (
        f"core/agent/subagents/_shared.py starts runs from {len(calls)} places "
        f"(lines {[c.lineno for c in calls]}); the background home has one "
        f"(`_start_on_this_process`) so its kind is decided once")
    assert _passes_the_background_kind(calls[0]), (
        f"the launch at core/agent/subagents/_shared.py:{calls[0].lineno} does not pass kind=KIND — "
        f"a subagent home that can start another kind can start a chat turn")


def _stripped_of_comments_and_docstrings(source: str) -> str:
    """`source` with every COMMENT and STRING token dropped, tokens then joined back with no separator."""
    import io
    import tokenize

    kept = [tok.string for tok in tokenize.generate_tokens(io.StringIO(source).readline)
            if tok.type not in (tokenize.COMMENT, tokenize.STRING)]
    return "".join(kept)


def test_the_background_home_has_exactly_one_launch_call_by_any_alias():
    """A crude, alias-proof tripwire beside the AST census above."""
    stripped = _stripped_of_comments_and_docstrings(_source(SUBAGENTS))
    count = stripped.count(".launch(")
    assert count == 1, (
        f"core/agent/subagents/_shared.py has {count} occurrences of `.launch(` outside comments and "
        f"docstrings — the AST census above would not see one reached through an import "
        f"alias, so this is the check that still has to catch it")


def test_whether_a_turn_will_be_spoken_is_derived_from_the_door_it_came_in_by(db_conn):
    """The one thing the extraction genuinely unified, driven on the module itself."""
    from core import chat as chat_mod
    from core.sessions import store as sessions_mod

    seen = []

    def capture(_db_path, request, **_kwargs):
        seen.append(request)
        import concurrent.futures

        future: concurrent.futures.Future = concurrent.futures.Future()
        future.set_result(None)
        return future

    original = chat_mod.runbus_mod.launch
    chat_mod.runbus_mod.launch = capture
    try:
        for source in ("talk", "chat", "openai"):
            session = sessions_mod.create(db_conn, title=source)
            chat_mod.turn(db_conn, ":memory:", session, "say something",
                          picked={}, source=source, kind="chat",
                          label=source)
    finally:
        chat_mod.runbus_mod.launch = original

    assert [r.spoken for r in seen] == [True, False, False], 'a spoken turn is one that came in through the talk door'


def _native(client, text="what is two plus two"):
    session = client.post("/api/v1/sessions", json={"title": "native"}).json()
    with client.stream("POST", f"/api/v1/sessions/{session['id']}/chat",
                       json={"content": text, "model": "openassist-auto"}) as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())
    return session["id"], body


def _compat(client, text="what is two plus two"):
    response = client.post("/v1/chat/completions", json={
        "model": "openassist-auto", "stream": False,
        "messages": [{"role": "user", "content": text}]})
    assert response.status_code == 200, response.text
    return response.json()["openassist"]["session"], response.json()


@pytest.mark.parametrize("face", ["native", "compat"])
def test_a_turn_through_either_face_leaves_the_same_bookkeeping(wired, face):  # noqa: F811
    """Four things one turn owes, driven through the real door, on both faces."""
    client, conn = wired
    session_id, _ = _native(client) if face == "native" else _compat(client)

    rows = conn.execute(
        "SELECT role, content, trace_id, status FROM messages WHERE session_id = ? "
        "ORDER BY seq", (session_id,)).fetchall()
    assert [r["role"] for r in rows] == ["user", "assistant"], f'the {face} face did not leave a question and an answer'
    assert rows[0]["content"] == "what is two plus two"
    assert rows[1]["content"], "the answer row is empty — transcript_text exists so it never is"

    trace_id = rows[1]["trace_id"]
    assert trace_id, "the answer row does not name the run that produced it"

    run = conn.execute(
        "SELECT conversation_id, source, status FROM runs WHERE trace_id = ?",
        (trace_id,)).fetchone()
    assert run is not None, f"the {face} face wrote no run row"
    # Written by `launch` BEFORE the work starts, so a process that dies mid-turn leaves something that can be
    # accounted for.
    assert run["conversation_id"] == session_id
    assert run["source"] == ("chat" if face == "native" else "openai")
