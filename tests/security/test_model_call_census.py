"""Which direct client `.chat()` calls are allowed to bypass `metered_chat`."""

from __future__ import annotations

import ast
from pathlib import Path


def _chat_calls() -> list[tuple[str, str]]:
    """Every direct `.chat(...)` attribute call under `core/`, as (file, enclosing function)."""
    root = Path(__file__).resolve().parents[2]
    found: list[tuple[str, str]] = []
    for path in sorted((root / "core").rglob("*.py")):
        rel = str(path.relative_to(root))
        found.extend((rel, owner) for _, owner in _call_owners(path.read_text(encoding="utf-8"), "chat"))
    return sorted(found)


def _call_owners(source: str, attr: str) -> list[tuple[ast.Call, str]]:
    """`(call node, dotted enclosing-function name)` for every `.<attr>(...)` attribute call in `source`; module level reads as `<module>`."""
    tree = ast.parse(source)

    found: list[tuple[ast.Call, str]] = []

    def visit(node: ast.AST, stack: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, stack + (child.name,))
            elif isinstance(child, ast.Call):
                func = child.func
                if isinstance(func, ast.Attribute) and func.attr == attr:
                    found.append((child, ".".join(stack) if stack else "<module>"))
                visit(child, stack)
            else:
                visit(child, stack)

    visit(tree, ())
    return found


#: The allowed census, keyed on the enclosing function: a new raw call goes through `metered_chat`
#: or earns a line here saying why it cannot.
ALLOWED = [
    # The seam's own front line: every metered call flows through this one function.
    ("core/security/metered.py", "metered_chat"),
    # The loop's own turn. Priced on its own events row by turn.py itself, which is why the
    # seam's docstring names it as the one caller that does not need the seam.
    ("core/agent/turn.py", "AgentLoop._run_task"),
    # The compaction summariser asks the run's own client with the run's own history (so a provider reads its cache) and files the answer on an events row of its own
    # (`metered.record(..., purpose="compaction")`) with the run's units; the seam's `metered_chat` would put another system prompt in front of the history.
    ("core/compaction/adapters/summariser.py", "ModelSummariser.summarise"),
    # The chain IS the client: its own fallback-member call is provider machinery, not a
    # call site choosing to skip metering.
    ("core/inference/chain.py", "ChainClient.chat"),
    # `openassist providers test`: one deliberate call to prove a key works, priced and printed to the person who
    # asked. It is not a purpose of any run, so it writes no events row; hostd's own ledger holds its spend.
    ("core/inference/probe.py", "probe"),
]


def test_the_census_is_exact():
    """Five direct `.chat()` calls, no more: a new raw call site is unmetered work until it is explained in allowed or converted to `metered_chat`."""
    calls = _chat_calls()
    assert calls == sorted(ALLOWED), (
        "direct .chat() census drifted — the tree has "
        f"{calls}, the census allows {sorted(ALLOWED)}: explain the new site in "
        "ALLOWED or route it through metered_chat")


def test_each_allowed_site_still_names_the_reason():
    """The census reasons must stay true: the loop's turn still prices its own row, the seam's door is still the only call in `metered.py`, and the compaction summariser still files what it asked on a row of its own."""
    root = Path(__file__).resolve().parents[2]
    turn_src = (root / "core" / "agent" / "turn.py").read_text(encoding="utf-8")
    assert "event_for(result, trace_id=ctx.trace_id" in turn_src, (
        "turn.py no longer prices its own turn — its direct .chat() is unmetered")
    assert _chat_calls().count(("core/security/metered.py", "metered_chat")) == 1
    summariser_src = (root / "core" / "compaction" / "adapters" / "summariser.py").read_text(encoding="utf-8")
    assert 'metered.record(result, purpose="compaction"' in summariser_src, (
        "the compaction summariser's allowed call is no longer priced on a row of its own")
