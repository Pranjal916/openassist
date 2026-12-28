"""The Obsidian plugin the checked list ships: the adopted `@bitbonsai/mcpvault`."""

from __future__ import annotations

import json
from pathlib import Path

from core.plugins.adapters import checked
from core.plugins.domain import entryspec, origin
from core.plugins.domain.settings import Posture
from core.plugins.domain.workload_spec import Direction, FsMode, Tier
from core.spaces.adapters import templates
from tests.plugins.labfile import EXAMPLE
from tests.plugins.shipped_store import CLOSURE, tools_of

VECTOR = "mcpvault-0.18.3-read-only"
READS = ("read_note", "list_directory", "search_notes", "read_multiple_notes", "get_notes_info", "get_frontmatter", "get_vault_stats", "list_all_tags",
         "wiki_link", "get_note_outline", "read_note_lines")
#: What the server changes in a vault: none of it is on the list, and the launch says why (`--read-only`).
WRITES = ("write_note", "patch_note", "delete_note", "move_note", "move_file", "update_frontmatter", "manage_tags")


def listed():
    return checked.load(lab=EXAMPLE)["obsidian"]


def test_obsidian_is_the_adopted_server_at_one_exact_version_and_reaches_nothing():
    (server,) = listed().entry.block.servers
    assert (server.image.kind.value, server.image.ref) == ("npm", "@bitbonsai/mcpvault@0.18.3")
    assert (server.hosts, server.secrets, server.services, server.lan) == ((), (), (), ())
    assert listed().entry.tier is Tier.LOW


def test_it_is_started_read_only_over_the_one_folder_and_the_list_names_no_tool_that_writes():
    entry = listed().entry
    (launch,) = entry.launch
    assert launch.command == "node" and launch.args[-2:] == ("--read-only", "/vault"), "the flag is what makes the seven writing tools absent"
    (server,) = entry.block.servers
    assert [(f.path, f.mode, f.many) for f in server.capabilities.files] == [("/vault", FsMode.RO, False)], "one folder, the owner's, read-only"
    names = [tool.name for tool in server.tools]
    assert sorted(names) == sorted(READS) and not set(names) & set(WRITES)
    assert all(tool.direction is Direction.READ for tool in server.tools)


def test_the_tool_list_the_entry_is_held_to_is_the_servers_read_only_list_and_every_read_of_it_runs_at_allow():
    assert sorted(t["name"] for t in tools_of(VECTOR)) == sorted(READS)
    listed_ = listed()
    _, shown = entryspec.propose(listed_.entry, listed_.source_digest, tools_of(VECTOR), CLOSURE, listed_.entry.tier, origin.of("checked:obsidian"))
    assert {e.name: e.default for e in shown} == {name: Posture.ALLOW for name in READS}


def test_no_block_of_a_shipped_template_says_a_plugin_the_checked_list_holds_is_not_on_it():
    held = {name.lower() for name in checked.load(lab=EXAMPLE)}
    stale = [f"{t.id}/{b.id}: {b.waits.says}" for t in templates.load().values() for b in t.space.blocks
             if b.waits and b.waits.on.lower() in held and "not on the checked list" in b.waits.says]
    assert stale == []


def test_every_obsidian_rule_of_a_shipped_template_is_a_read_the_entry_seals():
    reads = {t.name for t in listed().entry.block.servers[0].tools if t.direction is Direction.READ}
    found = [f"{t.id}/{w.id}: {w.tool}" for t in templates.load().values() for w in t.space.watch if w.plugin == "obsidian" and w.tool not in reads]
    assert found == []


def test_the_obsidian_rules_of_the_two_templates_read_the_vault_and_their_blocks_name_what_the_tools_send():
    by_id = {t.id: t.space for t in templates.load().values()}
    rules = {(name, w.id): (w.tool, dict(w.args)) for name, space in by_id.items() for w in space.watch if w.plugin == "obsidian"}
    assert rules[("documents", "vault")][0] == "get_vault_stats"
    assert rules[("personal", "journal")] == ("list_directory", {"path": "Journal"})
    blocks = {(name, b.id): b for name, space in by_id.items() for b in space.blocks}
    assert (blocks[("documents", "obsidian-vault")].kind.value, blocks[("documents", "obsidian-vault")].columns) == ("stats", ("notes", "folders", "size"))
    for key in (("personal", "journal"),):
        assert blocks[key].reads == key[1] and blocks[key].waits is None and blocks[key].columns == ("files",)


def test_the_vector_file_says_it_is_a_recorded_copy_of_a_live_run_the_journey_compares_to_a_live_list():
    said = json.loads((Path(__file__).parent / "tool_lists" / f"{VECTOR}.json").read_text(encoding="utf-8"))["from"]
    assert "0.18.3" in said and "--read-only" in said and "recorded" in said and "journey compares this copy to a live tools/list" in said
    assert "Not a live" not in said, "it cannot say it is read from a live run and is not one"


def test_no_shipped_template_picks_a_checked_entry_the_list_does_not_hold():
    held = {f"checked:{name}" for name in checked.load(lab=EXAMPLE)}
    gone = [f"{t.id}: {p.source}" for t in templates.load().values() for p in t.picks if p.source.startswith("checked:") and p.source not in held]
    gone += [f"{t.id}: {source}" for t in templates.load().values() for source in t.space.plugins if source.startswith("checked:") and source not in held]
    assert gone == []
