"""A tool cannot reach a screen as a bare identifier."""

from __future__ import annotations

import json
from pathlib import Path


from core.tools import catalog as mod


ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "config" / "policy.json"


def _policy_document() -> dict:
    return json.loads(POLICY.read_text(encoding="utf-8"))


def _names_in_policy() -> set[str]:
    """Every tool name the shipped policy grants, denies or classifies."""
    # THE GLOBAL LISTS SINCE ADR-031. This walked every namespace block's `allow` and
    # `deny`; those keys moved to the top level, and the namespaces carry no tool names at
    # all now. Same question, one place to ask it.
    doc = _policy_document()
    return (set(doc.get("network_tools") or ()) | set(doc.get("irreversible_tools") or ())
            | set(doc.get("allow") or ()) | set(doc.get("deny") or ()))


def test_every_tool_the_rails_name_has_a_line_for_a_person():
    """The pin. A permissions surface draws `allow` verbatim, so `allow` is the checklist."""
    missing = sorted(_names_in_policy() - set(mod.WORDS))
    assert not missing, (
        f"{missing} appear in config/policy.json and have no line in core/tools/catalog.py, "
        f"so a permissions surface would render them as bare identifiers. Add one short sentence "
        f"each, in the reader's words.")


def test_every_tool_the_local_loop_declares_has_one_too():
    from core.agent import toolbox as tools_mod

    declared = {spec["function"]["name"] for spec in tools_mod.TOOL_SPECS}
    missing = sorted(declared - set(mod.WORDS))
    assert not missing, f"{missing} are local-loop tools with no line for a person"


def test_the_memory_layer_and_the_gateway_agree_with_the_rails():
    """The fourth place a name lives, held to the other three."""
    from core.memory.adapters import looptools as memory_tools

    allow = set(_policy_document().get("allow") or ())
    ungranted = sorted(set(memory_tools.NAMES) - allow)
    assert not ungranted, f"{ungranted} are memory tools the shipped rails never grant"
    unsaid = sorted(set(memory_tools.NAMES) - set(mod.WORDS))
    assert not unsaid, f"{unsaid} are memory tools with no line for a person"


def test_the_catalog_carries_nothing_that_is_not_a_real_tool():
    """The other direction, because a vocabulary rots in both."""
    from core.agent import toolbox as tools_mod
    from core.security import rails as policy_mod

    real = _names_in_policy()
    real |= {spec["function"]["name"] for spec in tools_mod.TOOL_SPECS}
    # THE SHELL'S OTHER SPELLINGS: real names the boundary classifies (the gateway's
    # `shell.ToolNames`, mirrored by `rails.SHELL_TOOLS`) that nothing else declares.
    real |= set(policy_mod.SHELL_TOOLS)
    stale = sorted(set(mod.WORDS) - real)
    assert not stale, (
        f"{stale} have a line in the catalog and are declared nowhere — either the tool went "
        f"away and its sentence stayed, or the name is misspelt.")


def test_the_disclosure_vocabulary_covers_every_tool_word():
    """`DID` is `WORDS` in the past tense."""
    assert set(mod.DID) == set(mod.WORDS), (
        f"DID and WORDS have drifted: only in WORDS {sorted(set(mod.WORDS) - set(mod.DID))}, "
        f"only in DID {sorted(set(mod.DID) - set(mod.WORDS))} — add the missing past-tense "
        f"line so the disclosure never prints a bare tool name")


# ------------------------------------------------------------------ over the wire ----


def test_bash_says_it_cannot_see_the_slot_the_owners_folders_are_given_at():
    """A model ran `wc -l` on a /mnt file and met the bash-no-folders refusal. Its spec names where the folders the owner
    picks are mounted (every checked plugin's `many` slot), which its shell never holds."""
    from core.agent.specs import TOOL_SPECS

    said = next(s["function"]["description"] for s in TOOL_SPECS if s["function"]["name"] == "bash")
    slots = {f["path"] for entry in (ROOT / "config/plugins/checked").glob("*.json")
             for server in json.loads(entry.read_text(encoding="utf-8")).get("block", {}).get("servers", {}).values()
             for f in server.get("capabilities", {}).get("files", []) if f.get("many")}
    assert slots and all(f"cannot see the user's folders ({slot}" in said for slot in slots), (slots, said)
