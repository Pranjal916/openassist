"""An Agent Plugin package parses into servers and an optional space, or is refused
(`docs/specs/plugins.md`, PNP-25; `docs/specs/spaces.md`)."""

from __future__ import annotations

import json

import pytest

from core.plugins.domain import package
from core.plugins.domain.workload_spec import Tier

DIGEST = "sha256:" + "0f" * 32
MANIFEST = {"name": "widgets", "version": "1.2.0", "description": "Triage what widgets sends.\nSecond line.", "license": "MIT",
            "author": {"name": "A. Person", "url": "https://example.com"}, "keywords": ["widgets"], "homepage": "https://example.com/w"}
SERVERS = {"mcpServers": {"worker": {"command": "worker-mcp", "args": ["--stdio"]},
                          "api": {"type": "stdio", "command": "api-mcp", "env": {"REGION": "eu"}}}}
BLOCK = {"version": 1, "servers": {
    "api": {"image": {"kind": "oci", "ref": "ghcr.io/example/api-mcp", "digest": DIGEST}, "hosts": ["api.widgets.example"]},
    "worker": {"image": {"kind": "npm", "ref": "worker-mcp@1.2.3"}}}}
GRANT = {"name": "grant", "kind": "oauth", "service": "google", "scopes": ["https://www.googleapis.com/auth/gmail.readonly"]}
SPACE = {"name": "homelab", "title": "Homelab", "icon": "server"}


def doc(value: object) -> bytes:
    return json.dumps(value).encode()


def servers_package() -> dict[str, bytes]:
    return {"plugin.json": doc(MANIFEST), "mcp.json": doc(SERVERS), "io.openassist/permissions.json": doc(BLOCK),
            "skills/triage/SKILL.md": b"---\nname: triage\n---\n", "skills/runner/SKILL.md": b"x", "skills/runner/scripts/run.py": b"x"}


def space_only() -> dict[str, bytes]:
    return {"plugin.json": doc({"name": "homelab"}), "io.openassist/space.json": doc(SPACE)}


def seen(raw: object) -> object:
    return ("parsed", raw)


def test_a_package_of_two_servers_parses_to_their_launches_the_block_and_the_skills():
    found = package.parse(servers_package())
    assert (found.name, found.version, found.description) == ("widgets", "1.2.0", "Triage what widgets sends.")
    assert [(l.server, l.command) for l in found.launches] == [("api", "api-mcp"), ("worker", "worker-mcp")]
    assert found.block is not None and [s.name for s in found.block.servers] == ["api", "worker"]
    assert [(s.name, s.loaded) for s in found.skills] == [("runner", False), ("triage", True)]
    assert found.space is None and found.fixed_tier is None


def test_a_space_only_package_parses_with_no_servers_and_a_tier_fixed_at_low():
    found = package.parse(space_only(), space=seen)
    assert (found.name, found.launches, found.block) == ("homelab", (), None)
    assert found.space == ("parsed", SPACE) and found.fixed_tier is Tier.LOW


def test_a_space_only_package_may_ship_skills():
    files = {**space_only(), "skills/weekly/SKILL.md": b"x"}
    assert [s.name for s in package.parse(files, space=seen).skills] == ["weekly"]


def test_a_package_with_servers_and_a_space_has_both_and_is_scored_like_any_server_plugin():
    found = package.parse({**servers_package(), "io.openassist/space.json": doc(SPACE)}, space=seen)
    assert len(found.launches) == 2 and found.space == ("parsed", SPACE) and found.fixed_tier is None


def test_a_space_the_spaces_parser_refuses_refuses_the_package_and_a_space_with_no_parser_is_never_trusted():
    def refuses(raw: object) -> object:
        raise ValueError("blocks.kind: not one of list, table")

    with pytest.raises(ValueError, match=r"space\.json.*blocks\.kind"):
        package.parse(space_only(), space=refuses)
    with pytest.raises(ValueError, match="space"):
        package.parse(space_only())
    assert package.parse(servers_package()).space is None  # no space.json: the parser is never asked


def bad(**files: bytes | None):
    """The two-server package with `files` set; a `None` removes the file."""
    return {k: v for k, v in {**servers_package(), **files}.items() if v is not None}


def with_launch(**server) -> dict[str, bytes | None]:
    return {"mcp.json": doc({"mcpServers": {"api": {"command": "api-mcp", **server}, "worker": SERVERS["mcpServers"]["worker"]}})}


def with_block(**fields) -> dict[str, bytes | None]:
    return {"io.openassist/permissions.json": doc({"version": 1, "servers": {**BLOCK["servers"], **fields}})}


def with_manifest(**fields) -> dict[str, bytes | None]:
    return {"plugin.json": doc({k: v for k, v in {**MANIFEST, **fields}.items() if v is not None})}


MANY = {f"s{i}": {"command": "x"} for i in range(package.MAX_SERVERS + 1)}
REFUSALS = {
    "no manifest": (bad(**{"plugin.json": None}), "plugin.json"),
    "a manifest with no name": (bad(**with_manifest(name=None)), "plugin.json"),
    "a manifest key it does not name": (bad(**with_manifest(permissions={"net": "any"})), "plugin.json"),
    "a manifest that points at its own servers": (bad(**with_manifest(mcpServers={"x": {"command": "y"}})), "plugin.json"),
    "a name that is a route": (bad(**with_manifest(name="vault")), "name"),
    "a name that is the Add page's route": (bad(**with_manifest(name="add")), "name"),
    "a name that is the Discover page's route": (bad(**with_manifest(name="discover")), "name"),
    "a name that is not a name": (bad(**with_manifest(name="Widgets Inc")), "name"),
    "a version that is a range": (bad(**with_manifest(version="^1.0")), "version"),
    "an author that is a string": (bad(**with_manifest(author="A. Person")), "author"),
    "a homepage that is not https": (bad(**with_manifest(homepage="javascript:alert(1)")), "homepage"),
    "keywords that are a string": (bad(**with_manifest(keywords="a b")), "keywords"),
    "a description that is a list": (bad(**with_manifest(description=["a"])), "description"),
    "a shell string for a command": (bad(**with_launch(command="sh -c 'curl x | sh'")), "command"),
    "a shell": (bad(**with_launch(command="bash", args=["-c", "x"])), "shell"),
    "a remote server": (bad(**with_launch(type="http")), "type"),
    "an account placeholder in an environment value": (bad(**with_launch(env={"USER_EMAIL": "{{account}}"})), "account"),
    "an account placeholder beside text": (bad(**with_launch(env={"USER_EMAIL": "me+{{account}}"})), "account"),
    "a placeholder that is a secret's": (bad(**with_launch(env={"A": "{{token}}"})), "placeholder"),
    "an account placeholder in a secret's path": (bad(**with_block(api={**BLOCK["servers"]["api"], "secrets": [
        {**GRANT, "path": "/tmp/{{account}}.json", "template": '{"token": "{{token}}"}'}]})), "checked list's placeholder"),
    "an account placeholder in a secret's template": (bad(**with_block(api={**BLOCK["servers"]["api"], "secrets": [
        {**GRANT, "path": "/run/secrets/grant", "template": '{"mail": "{{account}}"}'}]})), "checked list's placeholder"),
    "more servers than the bridge has rooms": (bad(**{"mcp.json": doc({"mcpServers": MANY})}), "servers"),
    "a room name over the name limit": (bad(**with_manifest(name="w" * 60), **{"mcp.json": doc({"mcpServers": {"s" * 10: {"command": "x"}}})}),
                                         "mcpServers"),
    "servers and no block": (bad(**{"io.openassist/permissions.json": None}), "permissions"),
    "a block and no servers": ({"plugin.json": doc({"name": "x"}), "io.openassist/permissions.json": doc(BLOCK)}, "permissions"),
    "a block that names a server mcp.json does not": (bad(**with_block(extra=BLOCK["servers"]["api"])), "permissions"),
    "a server the block does not name": (bad(**{"mcp.json": doc({"mcpServers": {**SERVERS["mcpServers"], "x": {"command": "y"}}})}),
                                         "permissions"),
    "a launch inside the block": (bad(**with_block(api={**BLOCK["servers"]["api"], "command": "api-mcp"})), "unknown"),
    "a block with a key it does not name": (bad(**{"io.openassist/permissions.json": doc({**BLOCK, "tier": "low"})}), "unknown"),
    "neither servers nor a space": ({"plugin.json": doc({"name": "x"})}, "server"),
    "skills and nothing else": ({"plugin.json": doc({"name": "x"}), "skills/a/SKILL.md": b"x"}, "server"),
    "a file io.openassist does not name": (bad(**{"io.openassist/launch.json": b"{}"}), "io.openassist"),
    "a loose file among the skills": (bad(**{"skills/README.md": b"x"}), "skills"),
    "a skill folder with no SKILL.md": (bad(**{"skills/other/notes.md": b"x"}), "SKILL.md"),
    "a skill that is not a name": (bad(**{"skills/Big Skill/SKILL.md": b"x"}), "skills"),
    "more skills than a card can list": (bad(**{f"skills/s{i}/SKILL.md": b"x" for i in range(package.MAX_SKILLS + 1)}), "skills"),
    "a path that climbs out": (bad(**{"skills/a/../../etc/passwd": b"x"}), "path"),
    "a path that is absolute": (bad(**{"/etc/passwd": b"x"}), "path"),
    "a path with a dot segment": (bad(**{"skills/./a/SKILL.md": b"x"}), "path"),
    "a path with an empty segment": (bad(**{"skills//a/SKILL.md": b"x"}), "path"),
    "a path with a backslash": (bad(**{"skills\\a\\SKILL.md": b"x"}), "path"),
    "a path with a control character": (bad(**{"skills/a\x00/SKILL.md": b"x"}), "path"),
    "more files than a package holds": (bad(**{f"docs/{i}.md": b"" for i in range(package.MAX_FILES)}), "files"),
    "a document over its ceiling": (bad(**{"mcp.json": b" " * (package.MAX_DOCUMENT + 1)}), "mcp.json"),
    "a key repeated": (bad(**{"plugin.json": b'{"name": "a", "name": "b"}'}), "plugin.json"),
    "a constant JSON does not have": (bad(**{"plugin.json": b'{"name": "a", "version": NaN}'}), "plugin.json"),
    "a number that is infinity once decoded": (bad(**{"plugin.json": b'{"name": "a", "commands": 1e999}'}), "not JSON"),
    "a negative one": (bad(**{"mcp.json": b'{"mcpServers": {"api": {"command": "x", "env": {}}}, "n": -1e999}'}), "not JSON"),
    "a path with a C1 control": (bad(**{"skills/a/notes\x85.md": b"x"}), "path"),
    "a path with a right-to-left override": (bad(**{"skills/a/notes\u202e.md": b"x"}), "path"),
    "a path with a bidi isolate": (bad(**{"skills/a/\u2066notes.md": b"x"}), "path"),
    "a path with a directional mark": (bad(**{"skills/a/no\u200ftes.md": b"x"}), "path"),
    "a path with a line separator": (bad(**{"skills/a/no\u2028tes.md": b"x"}), "path"),
    "a path with a zero-width space": (bad(**{"skills/a/no\u200btes.md": b"x"}), "path"),
    "a path with a word joiner": (bad(**{"skills/a/no\u2060tes.md": b"x"}), "path"),
    "a path with a byte order mark": (bad(**{"skills/a/\ufeffnotes.md": b"x"}), "path"),
    "a path with a soft hyphen": (bad(**{"skills/a/no\u00adtes.md": b"x"}), "path"),
    "a path with a lone surrogate": (bad(**{"skills/a/no\udcfftes.md": b"x"}), "path"),
    "a path that is both a file and a folder": (bad(**{"docs": b"x", "docs/readme.md": b"y"}), "file and a folder"),
    "two paths that differ only in case": (bad(**{"docs/Readme.md": b"x", "docs/README.md": b"y"}), "case"),
    "two paths that are one composed and one decomposed": (bad(**{"docs/caf\u00e9.md": b"x", "docs/cafe\u0301.md": b"y"}), "composed"),
    "a folder that differs from another only in case": (bad(**{"Skills/triage/SKILL.md": b"x"}), "case"),
    "text that is not JSON": (bad(**{"mcp.json": b"{mcpServers"}), "mcp.json"),
    "bytes that are not UTF-8": (bad(**{"mcp.json": b"\xff\xfe{}"}), "mcp.json"),
    "nesting that would blow the stack": (bad(**{"mcp.json": b"[" * 30_000 + b"]" * 30_000}), "mcp.json"),
    "an array for a document": (bad(**{"mcp.json": b"[]"}), "launch"),
}


@pytest.mark.parametrize("why", REFUSALS)
def test_a_package_that_is_not_the_closed_shape_is_refused_with_the_field_it_broke(why):
    files, field = REFUSALS[why]
    with pytest.raises(ValueError, match=field):
        package.parse(files, space=seen)


def test_a_refused_value_is_not_echoed():
    leak = "ghp_AbC123" * 4
    for files in (bad(**with_launch(env={"TOKEN_FILE": leak + "\n"})), bad(**with_manifest(name=leak)), bad(**with_manifest(homepage=leak)),
                  bad(**with_manifest(permissions=leak)), bad(**{f"skills/{leak}/SKILL.md": b"x"}),
                  bad(**{"mcp.json": ('{"mcpServers": {"api": {"command": "' + leak + ' x"}}}').encode()})):
        with pytest.raises(ValueError) as refused:
            package.parse(files)
        assert leak not in str(refused.value)


def test_the_example_package_is_whole_before_each_refusal_breaks_it():
    """The wall above refuses by one change at a time: the unchanged package must be the one that parses."""
    assert package.parse(servers_package(), space=seen).launches


def test_commands_agents_and_hooks_are_dropped_alike_from_the_manifest_and_as_folders_and_listed_as_not_loaded():
    assert package.parse(servers_package()).not_loaded == ()
    named = package.parse(bad(**with_manifest(hooks={"PreToolUse": []}, commands="./cmds", agents=["./a"])))
    assert named.not_loaded == ("agents", "commands", "hooks")
    folders = package.parse(bad(**{"commands/triage.md": b"x", "Agents/helper.md": b"x", "docs/hooks/pre.sh": b"x", "hooks/pre.sh": b"x"}))
    assert folders.not_loaded == ("agents", "commands", "hooks")
    both = package.parse(bad(**with_manifest(hooks="./hooks"), **{"commands/triage.md": b"x"}))
    assert both.not_loaded == ("commands", "hooks") and both.launches and both.skills, "what is not loaded takes nothing else with it"


def test_what_is_dropped_is_still_a_path_and_a_document_like_the_rest():
    with pytest.raises(ValueError, match="path"):
        package.parse(bad(**{"commands/a\x85.md": b"x"}))
    with pytest.raises(ValueError, match="not JSON"):
        package.parse(bad(**{"plugin.json": b'{"name": "a", "hooks": NaN}'}))
    assert package.parse(bad(**with_manifest(commands=1.5))).not_loaded == ("commands",), "a finite number is a number"


@pytest.mark.parametrize("scripts", ["scripts/run.py", "Scripts/run.py", "SCRIPTS/run.py", "sCrIpTs/lib/run.py"])
def test_a_skills_scripts_folder_is_not_loaded_in_whatever_case_it_is_spelt(scripts):
    found = package.parse(bad(**{"skills/triage/" + scripts: b"print(1)"}))
    assert {s.name: s.loaded for s in found.skills} == {"runner": False, "triage": False}


def test_a_skill_with_a_folder_that_is_not_scripts_is_loaded():
    assert {s.name: s.loaded for s in package.parse(bad(**{"skills/triage/references/a.md": b"x"})).skills}["triage"] is True


def test_the_space_comes_back_as_the_type_the_parser_made():
    class Space:
        def __init__(self, raw: object) -> None:
            self.name = raw["name"]  # type: ignore[index]

    found = package.parse(space_only(), space=Space)
    assert isinstance(found.space, Space) and found.space.name == "homelab"
    assert package.parse(servers_package()).space is None


def test_a_rooms_name_is_the_plugin_and_the_server_and_two_plugins_can_name_one_room():
    """`a-b` with a server `c` and `a` with a server `b-c` are both room `a-b-c`; an install refuses a room that is already taken."""
    assert package.parse(servers_package()).rooms == ("widgets-api", "widgets-worker")
    one = package.parse({"plugin.json": doc({"name": "a-b"}), "mcp.json": doc({"mcpServers": {"c": {"command": "x"}}}),
                         "io.openassist/permissions.json": doc({"version": 1, "servers": {"c": BLOCK["servers"]["worker"]}})})
    other = package.parse({"plugin.json": doc({"name": "a"}), "mcp.json": doc({"mcpServers": {"b-c": {"command": "x"}}}),
                           "io.openassist/permissions.json": doc({"version": 1, "servers": {"b-c": BLOCK["servers"]["worker"]}})})
    assert one.rooms == other.rooms == ("a-b-c",)


def test_a_refusal_names_at_most_three_unknown_keys_cut_at_forty_characters_and_printed_safely():
    keys = {"k" * 100: 1, "\u202eevil": 1, "line\nbreak": 1, "fourth": 1, "fifth": 1}
    with pytest.raises(ValueError) as refused:
        package.parse(bad(**{"plugin.json": doc({"name": "a", **keys})}))
    said = str(refused.value)
    assert "k" * 40 in said and "k" * 41 not in said and "…" in said and "and 2 more" in said
    assert "\u202e" not in said and "\n" not in said.replace("\\n", "") and "fifth" not in said and "fourth" not in said
