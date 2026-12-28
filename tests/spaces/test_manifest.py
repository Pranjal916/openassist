"""The `io.openassist/space.json` manifest (`docs/specs/spaces.md`): a space is data, parsed closed."""

from __future__ import annotations

import copy
import json

import pytest

from core.spaces.domain import manifest
from core.spaces.domain.manifest import Kind, parse

HOMELAB = {
    "name": "homelab", "title": "Homelab", "icon": "server",
    "plugins": ["checked:proxmox", "registry:io.github.grafana/mcp-grafana"],
    "memory": {"area": "homelab"},
    "watch": [{"id": "hosts", "plugin": "proxmox", "tool": "list_nodes", "args": {}, "every": "15m"}],
    "blocks": [{"id": "hosts", "kind": "table", "from": "hosts", "columns": ["node", "status", "cpu", "mem"], "today": True}],
    "asks": ["Did every backup finish?"],
}
DROP = object()
MINIMAL = {"name": "notes", "title": "Notes", "icon": "book", "memory": {"area": "notes"}}


def edited(base: dict, path: str, value) -> dict:
    """`base` with the dotted `path` set to `value`; a `DROP` removes it. A numeric part indexes a list."""
    out = copy.deepcopy(base)
    *walk, last = [int(part) if part.isdigit() else part for part in path.split(".")]
    node = out
    for part in walk:
        node = node[part]
    key = last
    if value is DROP:
        del node[key]
    else:
        node[key] = value
    return out


def test_the_homelab_example_of_the_lld_parses_to_what_it_says():
    space = parse(HOMELAB)
    assert (space.name, space.title, space.icon, space.area) == ("homelab", "Homelab", "server", "homelab")
    assert space.plugins == ("checked:proxmox", "registry:io.github.grafana/mcp-grafana")
    (rule,) = space.watch
    assert (rule.id, rule.plugin, rule.tool, dict(rule.args), rule.every, rule.every_s) == ("hosts", "proxmox", "list_nodes", {}, "15m", 900)
    (block,) = space.blocks
    assert (block.kind, block.reads, block.columns, block.today) == (Kind.TABLE, "hosts", ("node", "status", "cpu", "mem"), True)
    assert space.asks == ("Did every backup finish?",)


def test_a_space_that_names_only_itself_is_a_space_with_nothing_to_draw():
    space = parse(MINIMAL)
    assert (space.plugins, space.watch, space.blocks, space.asks) == ((), (), (), ())


def test_a_space_written_back_parses_to_an_equal_space():
    space = parse(HOMELAB)
    assert parse(json.loads(json.dumps(space.to_dict()))) == space
    assert parse(parse(MINIMAL).to_dict()) == parse(MINIMAL)


def test_the_block_kit_is_four_kinds_and_each_one_parses():
    assert {kind.value for kind in Kind} == {"list", "table", "stats", "status"}
    for kind in Kind:
        assert parse(edited(HOMELAB, "blocks.0.kind", kind.value)).blocks[0].kind is kind


@pytest.mark.parametrize("path", ["", "blocks.0", "watch.0", "memory"])
def test_an_unnamed_key_is_refused_at_every_level(path):
    bad = edited(HOMELAB, f"{path}.layout" if path else "layout", "free")
    with pytest.raises(ValueError, match=r"unknown \['layout'\]"):
        parse(bad)


@pytest.mark.parametrize("path", ["name", "title", "icon", "memory", "blocks.0.id", "blocks.0.kind", "blocks.0.from", "blocks.0.columns",
                                  "watch.0.id", "watch.0.plugin", "watch.0.tool", "watch.0.args", "watch.0.every", "memory.area"])
def test_a_missing_required_field_is_refused_and_named(path):
    with pytest.raises(ValueError, match=r"missing \["):
        parse(edited(HOMELAB, path, DROP))


@pytest.mark.parametrize(("path", "value", "field"), [
    ("name", "Home Lab", "name"), ("name", "", "name"), ("name", "a" * 65, "name"), ("name", 7, "name"),
    ("title", "", "title"), ("title", "x" * 41, "title"), ("title", " padded", "title"), ("title", "two\nlines", "title"),
    ("title", "bidi ‮", "title"), ("icon", "../server.svg", "icon"), ("icon", "<svg>", "icon"),
    ("memory.area", "Home Lab", "memory.area"), ("memory.area", "../notes", "memory.area"),
    ("plugins", "checked:proxmox", "plugins"), ("plugins", ["https://example.test/p.tgz"], "plugins"),
    ("plugins", ["checked:a", "checked:a"], "plugins"), ("plugins", ["registry:no-slash"], "plugins"),
    ("asks", "Did every backup finish?", "asks"), ("asks", [""], "asks"), ("asks", ["x" * 141], "asks"), ("asks", ["a\u0000b"], "asks"),
    ("blocks.0.kind", "chart", "blocks.kind"), ("blocks.0.kind", ["table"], "blocks.kind"), ("blocks.0.kind", None, "blocks.kind"),
    ("blocks.0.from", "nothing", "blocks.from"), ("blocks.0.columns", [], "blocks.columns"), ("blocks.0.columns", "node", "blocks.columns"),
    ("blocks.0.columns", ["a", "a"], "blocks.columns"), ("blocks.0.columns", ["with space"], "blocks.columns"),
    ("blocks.0.columns", [f"c{n}" for n in range(13)], "blocks.columns"), ("blocks.0.today", "yes", "blocks.today"),
    ("blocks.0.today", 1, "blocks.today"),
    ("watch.0.tool", "list nodes", "watch.tool"), ("watch.0.plugin", "Proxmox", "watch.plugin"), ("watch.0.args", [], "watch.args"),
    ("watch.0.every", "30s", "watch.every"), ("watch.0.every", "0m", "watch.every"), ("watch.0.every", "4m", "watch.every"),
    ("watch.0.every", "25h", "watch.every"), ("watch.0.every", "15", "watch.every"), ("watch.0.every", 15, "watch.every"),
])
def test_a_field_off_its_form_is_refused_and_named(path, value, field):
    with pytest.raises(ValueError, match=f"^{field}: "):
        parse(edited(HOMELAB, path, value))


def test_a_body_that_is_not_an_object_is_refused():
    for raw in (None, [], "homelab", 7):
        with pytest.raises(ValueError, match="space: not an object"):
            parse(raw)


def test_the_limits_of_every_list_hold_at_their_edge_and_refuse_one_past():
    watch = [{"id": f"w{n}", "plugin": "p", "tool": "t", "args": {}, "every": "5m"} for n in range(manifest.MAX_WATCH)]
    blocks = [{"id": f"b{n}", "kind": "list", "from": "w0", "columns": ["a"]} for n in range(manifest.MAX_BLOCKS)]
    full = {**MINIMAL, "watch": watch, "blocks": blocks, "asks": ["?"] * manifest.MAX_ASKS,
            "plugins": [f"checked:p{n}" for n in range(manifest.MAX_PLUGINS)]}
    assert len(parse(full).watch) == manifest.MAX_WATCH
    for key, extra in (("watch", {**watch[0], "id": "extra"}), ("blocks", {**blocks[0], "id": "extra"}), ("asks", "?"),
                       ("plugins", "checked:extra")):
        with pytest.raises(ValueError, match=f"^{key}: at most"):
            parse({**full, key: [*full[key], extra]})


def test_a_full_manifest_stays_under_the_ceiling_the_store_relies_on():
    big = {"k": "x" * (manifest.MAX_ARGS_BYTES - 20)}
    watch = [{"id": f"w{n}", "plugin": "p" * 64, "tool": "t" * 128, "args": big, "every": "5m"} for n in range(manifest.MAX_WATCH)]
    blocks = [{"id": f"b{n}", "kind": "stats", "from": "w0", "columns": [f"{'c' * 60}{k:03d}" for k in range(12)]}
              for n in range(manifest.MAX_BLOCKS)]
    full = {"name": "n" * 64, "title": "t" * 40, "icon": "i" * 32, "memory": {"area": "a" * 32}, "watch": watch, "blocks": blocks,
            "asks": ["a" * 140] * manifest.MAX_ASKS,
            "plugins": [f"registry:{'r' * 100}.{n:02d}/{'m' * 60}" for n in range(manifest.MAX_PLUGINS)]}
    assert len(json.dumps(parse(full).to_dict())) < 64 * 1024


def test_two_watch_rules_or_two_blocks_with_one_id_are_refused():
    twice = [HOMELAB["watch"][0], HOMELAB["watch"][0]]
    with pytest.raises(ValueError, match="^watch: two with one id"):
        parse({**HOMELAB, "watch": twice})
    with pytest.raises(ValueError, match="^blocks: two with one id"):
        parse({**HOMELAB, "blocks": [HOMELAB["blocks"][0], HOMELAB["blocks"][0]]})


def test_a_block_may_read_only_a_watch_rule_the_space_has():
    with pytest.raises(ValueError, match="^blocks.from: names no watch rule"):
        parse({**HOMELAB, "watch": []})


def test_watch_arguments_are_plain_shallow_small_json():
    ok = {"path": "/srv", "all": True, "n": 3, "ratio": 0.5, "tags": ["a", None], "deep": {"a": {"b": {"c": 1}}}}
    assert dict(parse(edited(HOMELAB, "watch.0.args", ok)).watch[0].args) == ok
    for args in ({"x": float("nan")}, {"x": float("inf")}, {"x": {1, 2}}, {"x": b"bytes"}, {"a": {"b": {"c": {"d": {"e": {"f": 1}}}}}},
                 {"big": "x" * manifest.MAX_ARGS_BYTES}):
        with pytest.raises(ValueError, match="^watch.args: "):
            parse(edited(HOMELAB, "watch.0.args", args))


HIDDEN = {"a bidirectional override": "\u202e", "a zero-width space": "\u200b", "a line break": "\n", "an escape": "\x1b", "a tab": "\t",
          "a no-break space": "\u00a0", "a line separator": "\u2028"}


@pytest.mark.parametrize("name", list(HIDDEN))
def test_a_watch_argument_that_holds_a_character_that_does_not_print_is_refused_as_a_value_a_key_and_a_nested_one(name):
    """The arguments are the one free-form text on the install card that says what a watch rule reads: what the owner reads must be what is sent."""
    mark = HIDDEN[name]
    for args in ({"path": f"/mnt/ok{mark}dwssap/cte"}, {f"k{mark}": 1}, {"tags": ["fine", f"x{mark}"]}, {"deep": {f"y{mark}": {"z": 1}}}):
        with pytest.raises(ValueError, match=r"^watch\.args: (a string|a key) holds a character that does not print") as refused:
            parse(edited(HOMELAB, "watch.0.args", args))
        assert mark not in str(refused.value)


def test_a_watch_argument_in_any_script_that_prints_is_kept():
    ok = {"path": "/srv/\u4e2d\u6587/\u00e9", "q": "two words", "\u00fcber": ["\u0627\u0644"]}
    assert dict(parse(edited(HOMELAB, "watch.0.args", ok)).watch[0].args) == ok


def test_an_unknown_key_is_written_out_as_escapes_in_the_refusal_so_a_hidden_character_does_not_reach_the_owner_as_one():
    with pytest.raises(ValueError) as refused:
        parse({**HOMELAB, "lay\u202eout": 1})
    assert "\u202e" not in str(refused.value) and "\\u202e" in str(refused.value)


def test_a_refusal_names_the_field_and_never_echoes_the_value():
    secret = "ghp_THIS_MUST_NOT_BE_ECHOED"
    for path in ("name", "title", "icon", "memory.area", "plugins", "asks", "blocks.0.kind", "blocks.0.from", "blocks.0.columns",
                 "watch.0.tool", "watch.0.every", "watch.0.args"):
        bad = secret + "\n"  # a form no field takes, so every one refuses it
        value = {"x": {1: secret}} if path == "watch.0.args" else [bad] if path in {"plugins", "asks", "blocks.0.columns"} else bad
        with pytest.raises(ValueError) as refused:
            parse(edited(HOMELAB, path, value))
        assert secret not in str(refused.value), path
