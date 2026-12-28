"""The documents plugin the checked list ships: Microsoft's `markitdown-mcp` (MIT), which turns a PDF, Word."""

from __future__ import annotations

from core.plugins.adapters import checked
from core.plugins.domain import entryspec, origin
from core.plugins.domain.settings import Posture
from core.plugins.domain.workload_spec import Direction, FsMode, Tier
from tests.plugins.labfile import EXAMPLE
from tests.plugins.shipped_store import CLOSURE, tools_of

VECTOR = "markitdown-mcp-0.0.1a8"


def listed():
    return checked.load(lab=EXAMPLE)["documents"]


def test_documents_is_the_adopted_server_at_one_exact_version_and_reaches_nothing():
    (server,) = listed().entry.block.servers
    assert (server.image.kind.value, server.image.ref, tuple(server.image.extra)) == ("pypi", "markitdown-mcp==0.0.1a8", ())
    assert (server.hosts, server.secrets, server.services, server.lan) == ((), (), (), ()), "no network at all: a hostile file has nowhere to send"
    assert listed().entry.tier is Tier.LOW
    assert listed().entry.digest == "sha256:f525ad3dfd3a2637b2ccb3c516d66f3a5d958a7316c31601106f1e9308a51b5b", (
        "a pre-release has no plain version: the entry is checked at the wheel's sha256, which the lock pins too")


def test_it_reads_the_owners_folders_read_only_and_its_one_tool_reads():
    (server,) = listed().entry.block.servers
    assert [(f.path, f.mode, f.many) for f in server.capabilities.files] == [("/mnt", FsMode.RO, True)]
    assert server.capabilities.memory.value == "none"
    assert [(t.name, t.direction) for t in server.tools] == [("convert_to_markdown", Direction.READ)]
    (launch,) = listed().entry.launch
    assert (launch.command, launch.args) == ("python", ("-m", "markitdown_mcp")), "stdio: the server's --http mode would bind a port"
    assert dict(launch.env) == {"MARKITDOWN_ENABLE_PLUGINS": "false"}, "third-party converters stay out"


def test_the_tool_list_it_is_held_to_is_the_servers_and_its_read_runs_at_allow():
    assert [t["name"] for t in tools_of(VECTOR)] == ["convert_to_markdown"]
    one = listed()
    _, shown = entryspec.propose(one.entry, one.source_digest, tools_of(VECTOR), CLOSURE, one.entry.tier, origin.of("checked:documents"))
    assert {e.name: e.default for e in shown} == {"convert_to_markdown": Posture.ALLOW}
