"""One model seam: no code in the loop, subagent, inference, agent, config, api, security or memory
lanes asks the dial for a model chain except `core/inference/resolve.py` (and the dial itself).
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LANE = ("core/agent/loop", "core/agent/subagents", "core/inference", "core/agent", "core/config", "core/api", "core/security",
        "core/memory")
SEAM = "core/inference/resolve.py"
ASKS = ("model_chain", "model_role")

#: Files still allowed to ask the dial directly; it only shrinks (a stale entry fails
#: `test_the_allowlist_has_no_stale_entries`). Everything else goes through `client_for`.
ALLOWED: frozenset[str] = frozenset()


def asking_calls(source: str) -> list[int]:
    """Line numbers where this source reaches `model_chain` / `model_role`."""
    lines = []
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Attribute) and n.attr in ASKS:
            lines.append(n.lineno)
        elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
              and n.func.id == "getattr" and len(n.args) >= 2
              and isinstance(n.args[1], ast.Constant) and n.args[1].value in ASKS):
            lines.append(n.lineno)
    return sorted(lines)


def _offenders() -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for lane in LANE:
        for path in sorted((ROOT / lane).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if rel == SEAM:
                continue
            lines = asking_calls(path.read_text(encoding="utf-8"))
            if lines:
                found[rel] = lines
    return found


def test_no_lane_code_asks_the_dial_for_a_chain_outside_the_seam():
    unexpected = {f: ls for f, ls in _offenders().items() if f not in ALLOWED}
    assert not unexpected, (
        f"these files reach .model_chain or .model_role in {', '.join(LANE)} instead of "
        f"{SEAM}'s resolve(): {unexpected}")


def test_the_allowlist_has_no_stale_entries():
    stale = sorted(ALLOWED - set(_offenders()))
    assert not stale, f"allowlisted files that no longer make the call: {stale}"


def test_the_checker_flags_a_call_and_ignores_prose():
    """Negative control: the walk sees a real call, and a docstring or comment is not one."""
    assert asking_calls("def f(d):\n    return d.model_chain('chat')\n") == [2]
    assert asking_calls("x = dial.current().model_role('chat')\n") == [1]
    assert asking_calls("f = getattr(d, 'model_chain')\nf('chat')\n") == [1]
    assert asking_calls("mc = dial.model_chain\n") == [1]
    assert asking_calls('"""Dial.model_chain(role)"""\n# d.model_chain("x")\n') == []
