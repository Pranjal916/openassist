"""The gateway's tool schemas, against the schemas the loop actually advertises."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from core.agent.specs import RECALL_SPEC, TOOL_SPECS
from core.tools.mcp import SEARCH_SPEC
from core.memory.adapters.looptools import SPECS as MEMORY_SPECS

ROOT = Path(__file__).resolve().parent.parent.parent
TABLE = ROOT / "gateway" / "internal" / "effects" / "table.go"
POLICY = json.loads((ROOT / "config" / "policy.json").read_text(encoding="utf-8"))

#: Tools a lane can name that the machine's `allow` list deliberately refuses, each with its reason.
#: Empty is a state, not a gap: an entry is a decision somebody made.
REFUSED_WITH_REASON: dict[str, str] = {}

#: Arguments the loop computes, not the model: the gateway is sent them so the card and the
#: fingerprint cover the exact action, so the table accounts for them.
COMPUTED_ARGUMENTS: dict[str, frozenset[str]] = {
    # `fetch_source` is sent the exact url of each download the loop derived from the source the model named (`core.agent.fetchsource`).
    "fetch_source": frozenset({"url"}),
}

#: ARGUMENTS A SCHEMA NO LONGER ADVERTISES AND A MODEL STILL SENDS: the table accounts for them so the call is not held for a card over an argument that has no
#: effect, and the tool's handler reads them (`discovery.queries_of`). `tool_search` took `query` before it took `queries`; an earlier conversation's calls carry it.
STILL_ACCEPTED: dict[str, frozenset[str]] = {
    "tool_search": frozenset({"query"}),
}

#: Arguments the loop keeps and never sends the gateway (`web_fetch`'s `prompt`, held by
#: `tests/agent/test_page_reader.py`). An argument that starts travelling belongs in the table.
LOOP_KEPT_ARGUMENTS: dict[str, frozenset[str]] = {
    "web_fetch": frozenset({"prompt"}),
    # The source (`pypi:pytest`) becomes the urls above; the gateway is asked about each url and never sent the source string.
    "fetch_source": frozenset({"source"}),
}

#: The start of one entry in the Go table: its quoted tool name, then an open brace.
_ENTRY_HEAD = re.compile(r'^\t"(?P<tool>[A-Za-z0-9_]+)":\s*\{', re.MULTILINE)
#: An entry that is an alias (`"bash": shellSpec,`): one definition serving several spellings.
_ENTRY_ALIAS = re.compile(r'^\t"(?P<tool>[A-Za-z0-9_]+)":\s*(?P<spec>[A-Za-z][A-Za-z0-9_]*),',
                          re.MULTILINE)
#: Every quoted string inside one entry, which is every argument name it accounts for plus
#: the occasional prose. The prose is excluded by shape where it matters.
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _advertised() -> dict[str, set[str]]:
    """Every tool the local lane offers a model, and the arguments its schema declares."""
    out: dict[str, set[str]] = {}
    for spec in [*TOOL_SPECS, *MEMORY_SPECS, RECALL_SPEC, SEARCH_SPEC]:
        function = spec["function"]
        properties = (function.get("parameters") or {}).get("properties") or {}
        out[str(function["name"])] = set(properties) - LOOP_KEPT_ARGUMENTS.get(str(function["name"]), frozenset())
    return out


def _accounted_for() -> dict[str, set[str]]:
    """Every tool the gateway's table knows, and every argument name it mentions."""
    body = TABLE.read_text(encoding="utf-8")
    start = body.index("var builtins = map[string]spec{")
    table = body[start:]

    out: dict[str, set[str]] = {}
    for match in _ENTRY_ALIAS.finditer(table):
        # An alias: the arguments are its variable's, brace-matched at its declaration.
        out[match.group("tool")] = _arguments_of_var(body, match.group("spec"))
    for match in _ENTRY_HEAD.finditer(table):
        # Brace-matched: a non-greedy regex stops at another entry's `},`.
        depth, i = 1, match.end()
        while i < len(table) and depth:
            if table[i] == "{":
                depth += 1
            elif table[i] == "}":
                depth -= 1
            i += 1
        out[match.group("tool")] = set(_QUOTED.findall(table[match.end():i - 1]))
    return out


def _arguments_of_var(body: str, name: str) -> set[str]:
    """Every quoted string inside `var <name> = spec{…}`."""
    head = re.search(r"^var %s = spec\{" % re.escape(name), body, re.MULTILINE)
    assert head, f"the table names {name} and no such spec variable is declared in it"
    depth, i = 1, head.end()
    while i < len(body) and depth:
        if body[i] == "{":
            depth += 1
        elif body[i] == "}":
            depth -= 1
        i += 1
    return set(_QUOTED.findall(body[head.end():i - 1]))


def _aliased() -> set[str]:
    """The tools whose entry is a shared spec variable rather than a literal of their own."""
    body = TABLE.read_text(encoding="utf-8")
    start = body.index("var builtins = map[string]spec{")
    return {m.group("tool") for m in _ENTRY_ALIAS.finditer(body[start:])}


#: Read once: it is a property of the file, and every parametrised case would otherwise
#: re-read and re-scan the same source.
_ALIASED = _aliased()


def test_the_parser_is_reading_a_real_table():
    """Anti-vacuity floor. Every assertion below iterates a parsed map, and an empty map iterates zero times."""
    table = _accounted_for()
    assert len(table) >= 15, (
        f"parsed {len(table)} entries out of {TABLE.name}; it has had more than twenty for "
        f"as long as it has existed, so the parser has stopped matching")
    assert _advertised(), "the loop advertises no tools at all"


@pytest.mark.parametrize("tool", sorted(_advertised()))
def test_every_argument_the_loop_advertises_is_accounted_for(tool):
    table = _accounted_for()
    assert tool in table, (
        f"the loop advertises {tool} to a model and {TABLE.name} has no entry for it. That "
        f"used to SKIP, on the reasoning that an unknown tool is Unknown and therefore held "
        f"— which is true and is not the same as fine: a tool this machine ships, offers in "
        f"every prompt and then stops for a human on every single call is a feature that "
        f"does not work, and it looks exactly like a rail. "
        f"Write the entry, or take the tool out of the lane's specs.")

    missing = _advertised()[tool] - table[tool]
    assert not missing, (
        f"the loop offers {tool} with {sorted(missing)}, and {TABLE.name} does not account "
        f"for {'it' if len(missing) == 1 else 'them'}. An argument the schema does not name "
        f"produces no effect, so no rule reads it — which is the search-for-familiar-keys "
        f"failure the effect table was built to end, one level up.")


@pytest.mark.parametrize("tool", sorted(_advertised()))
def test_no_argument_in_the_table_has_been_renamed_out_from_under_it(tool):
    """The other direction, and it is the quiet one."""
    table = _accounted_for()
    if tool in _ALIASED:
        pytest.skip(f"{tool} shares one spec with its other spellings; the table is their union")
    argument_shaped = {name for name in table[tool]
                       if re.fullmatch(r"[a-z][a-z0-9_]*", name) and " " not in name}
    stale = argument_shaped - _advertised()[tool] - COMPUTED_ARGUMENTS.get(tool, frozenset()) - STILL_ACCEPTED.get(tool, frozenset())
    assert not stale, (
        f"{TABLE.name} accounts for {sorted(stale)} on {tool}, and its schema has no such "
        f"argument. Either the tool renamed one — in which case the effect that name was "
        f"deriving is no longer derived for anything — or the table gained a name nobody "
        f"can send.")


def test_the_computed_arguments_are_accounted_for_by_the_table_and_advertised_by_no_schema():
    """The exemption above is narrow and checked from both sides."""
    table, advertised = _accounted_for(), _advertised()
    for tool, names in COMPUTED_ARGUMENTS.items():
        assert names <= table[tool], f"{tool}: {sorted(names - table[tool])} are not in {TABLE.name}"
        assert not names & advertised[tool], f"{tool} advertises {sorted(names & advertised[tool])}"


def test_the_still_accepted_arguments_are_accounted_for_by_the_table_and_advertised_by_no_schema():
    """The same two-sided check as the computed arguments: a name listed here is in the table (or the call is held) and in no schema (or it is not retired)."""
    table, advertised = _accounted_for(), _advertised()
    for tool, names in STILL_ACCEPTED.items():
        assert names <= table[tool], f"{tool}: {sorted(names - table[tool])} are not in {TABLE.name}"
        assert not names & advertised[tool], f"{tool} advertises {sorted(names & advertised[tool])}"


@pytest.mark.parametrize("tool", sorted(_advertised()))
def test_every_tool_the_owned_lane_advertises_is_on_the_machines_allow_list(tool):
    """The third direction."""
    allow = set(POLICY.get("allow", ()))
    if tool in REFUSED_WITH_REASON:
        assert tool not in allow, (
            f"{tool} is listed as deliberately refused and is also in `allow`. One of the "
            f"two is stale, and the reason beside it now describes nothing.")
        return
    assert tool in allow, (
        f"the loop advertises {tool} to a model and config/policy.json's `allow` list does "
        f"not admit it, so every call is refused at `tool-not-allowed`. Add it to `allow`, "
        f"or record it in REFUSED_WITH_REASON.")


# ---------------------------------------------- a send reads the same on the card and the trace ----

from core.inference.toolsummary import summarise

FIXTURE = (Path(__file__).resolve().parents[2] / "gateway" / "testdata"
           / "send-rendering.json")

def _cases() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]

def test_the_fixture_is_not_empty():
    """A shared fixture that has quietly become an empty list passes both suites forever."""
    cases = _cases()
    assert len(cases) >= 6, f"only {len(cases)} cases in {FIXTURE.name}"
    assert any("to " in c["want"] for c in cases), "no send-shaped case is being pinned"
    assert any(not c["want"].startswith("to ") for c in cases), "every case is send-shaped, so nothing pins that an ordinary call is left alone"

def test_the_trace_renders_a_send_the_way_the_approval_card_does():
    for case in _cases():
        got = summarise(case["tool"], case["input"])
        assert got == case["want"], (
            f"{case['name']}\n  got:  {got!r}\n  want: {case['want']!r}\n\n"
            f"This expectation is shared with the gateway's digest package. If the new "
            f"rendering is the right one, change {FIXTURE.name} — which makes the Go suite "
            f"go red until it is changed too, and that is the point of the file.")
