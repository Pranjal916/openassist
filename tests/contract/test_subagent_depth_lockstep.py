"""The nesting ceiling is one policy key read by both sides of the door."""

from __future__ import annotations

import json
import re
from pathlib import Path

from core.agent.subagents.tasks import MAX_DEPTH

ROOT = Path(__file__).resolve().parent.parent.parent
KEY = "max_subagent_depth"
GO_POLICY = ROOT / "gateway" / "internal" / "policy"


def test_both_sides_read_the_one_policy_key():
    types_go = (GO_POLICY / "types.go").read_text(encoding="utf-8")
    assert re.search(r'MaxSubagentDepth\s+int\s+`json:"%s"`' % KEY, types_go), (
        f"gateway/internal/policy/types.go no longer decodes `{KEY}` into MaxSubagentDepth "
        f"in the shape this test parses; the gateway's side of the key moved")
    shared = (ROOT / "core" / "agent" / "subagents" / "_shared.py").read_text(encoding="utf-8")
    assert re.search(r'^MAX_DEPTH = rails\.required_positive_int\("%s"\)' % KEY, shared,
                     re.MULTILINE), (
        f"core/agent/subagents/_shared.py no longer sets MAX_DEPTH from the `{KEY}` policy key; "
        f"a second source for the ceiling is two machines disagreeing about a rail")
    shipped = json.loads((ROOT / "config" / "policy.json").read_text(encoding="utf-8"))
    assert MAX_DEPTH == shipped[KEY], (
        f"MAX_DEPTH is {MAX_DEPTH} and the shipped policy says {shipped[KEY]}")


#: Where the depth is read: the policy that loads it, the server's `/turns/child`, and the capability that carries it.
GO_READERS = (GO_POLICY, GO_POLICY.parent / "server", GO_POLICY.parent / "capability")
_A_COPY = re.compile(r"\bconst\s+MaxSubagentDepth\b|\bMaxSubagentDepth\s*=\s*\d")


def test_no_go_source_keeps_its_own_copy_of_the_depth():
    assert all(d.is_dir() for d in GO_READERS), GO_READERS
    offenders = [str(p.relative_to(ROOT)) for d in GO_READERS for p in sorted(d.glob("*.go"))
                 if not p.name.endswith("_test.go") and _A_COPY.search(p.read_text("utf-8"))]
    assert not offenders, (
        f"{offenders} declare a MaxSubagentDepth constant; the depth is the loaded policy's "
        f"`{KEY}` and a literal beside it is the second copy this test exists to refuse")


def test_the_scan_would_catch_a_copy():
    assert _A_COPY.search("const MaxSubagentDepth = 1") and _A_COPY.search("p.MaxSubagentDepth = 2")
    assert not _A_COPY.search("c.Depth >= p.MaxSubagentDepth")
