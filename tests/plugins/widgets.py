"""One synthetic plugin, `widgets`, for the tests of the plugin store: a spec carrying the plugin fields."""

from __future__ import annotations

import copy
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

from core.plugins.adapters.policystore import PolicyStore
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec

DIGEST = "sha256:" + "0f" * 32
#: How `widgets` starts: one server's `mcp.json`, in the spelling a spec prints it in.
LAUNCH = {"mcpServers": {"widgets": {"type": "stdio", "command": "widgets-mcp", "args": ["--stdio"],
                                     "env": {"WIDGETS_REGION": "eu", "WIDGETS_USER": "{{account}}"}}}}


#: A launch that holds no account, which a room with no grant is not given.
LAUNCH_WITHOUT_ACCOUNT = {"mcpServers": {"widgets": {"type": "stdio", "command": "widgets-mcp", "args": ["--stdio"],
                                                      "env": {"WIDGETS_REGION": "eu"}}}}


def spec_dict(name: str = "widgets", version: str = "1.0") -> dict:
    return {
        "identity": {"name": name, "version": version, "digest": "ab" * 32}, "workload_type": "third-party-mcp",
        "trust": "untrusted", "isolation": "room", "tools": ["get_me", "create_issue"],
        "egress": ["api.widgets.example"], "fs": [], "secret_names": ["widgets-token"], "irreversible": ["create_issue"],
        "deny_url_classes": [], "caveat": "Reads who you are and files issues at widgets.example.",
        "scope": {"kind": "install", "ref": name},
        "pins": {"closure": "cd" * 32, "manifest": "ef" * 32,
                 "tools": [{"name": "create_issue", "sha256": "01" * 32}, {"name": "get_me", "sha256": "02" * 32},
                           {"name": "search_code", "sha256": "03" * 32}]},
        "image": {"kind": "oci", "ref": "ghcr.io/example/widget-mcp-server", "digest": DIGEST},
        "runtime": "runc", "tier": "medium", "capabilities": {"memory": "none", "files": []}, "launch": copy.deepcopy(LAUNCH),
        "directions": {"get_me": "read", "create_issue": "send", "search_code": "read"}, "card_requires": {"create_issue": ["title"]},
    }


def entry_dict(name: str = "widgets") -> dict:
    """The checked list's entry for `widgets`: the block it was checked with, the launch of its one server, and its fixed tier."""
    return {
        "name": name, "tier": "medium", "version": "1.0",
        "block": {"version": 1, "servers": {"widgets": {
            "image": {"kind": "oci", "ref": "ghcr.io/example/widget-mcp-server", "digest": DIGEST},
            "hosts": ["api.widgets.example"],
            "secrets": [{"name": "widgets-token", "kind": "token", "var": "WIDGETS_TOKEN"}],
            "tools": {"create_issue": {"direction": "send"}}}}},
        "launch": copy.deepcopy(LAUNCH),
        "upstream": {"repository": "example/widgets", "last_release": "2026-10-01"},
    }


#: The day the tests apply the risk profile on: a month after `widgets`' newest release.
TODAY = date(2026, 10, 31)
TOOLS = [
    {"name": "get_me", "description": "Who am I", "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"readOnlyHint": True}},
    {"name": "create_issue", "description": "File an issue",
     "inputSchema": {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]}},
    {"name": "search_code", "description": "Search", "inputSchema": {"type": "object"}},
]
SETTINGS = {"tools": {"get_me": "allow", "create_issue": "ask", "search_code": "off"}, "tier_override": None,
            "runtime": None, "files": [{"path": "/data", "host_dir": "/Users/example/documents", "mode": "ro"}]}


def golden_tools() -> list[dict]:
    """The widgets as the Go sentinel's loader test reads them (`gateway/internal/policy/testdata/plugins/widgets`): a description
    in a script that is not ASCII, and `create_issue` taking an argument that publishes an enum and a default."""
    listed = copy.deepcopy(TOOLS)
    listed[0]["description"] = "Who am I \u2014 na\u00efve caf\u00e9 \u2615 \"quoted\" <b>&"
    listed[1]["inputSchema"]["properties"].update({"state": {"type": "string", "enum": ["open", "closed"], "default": "open"},
                                                   "body": {"type": "string"}})
    return listed


def spec(name: str = "widgets", version: str = "1.0") -> WorkloadSpec:
    return WorkloadSpec.from_dict(spec_dict(name, version))


def tools_of(version: str) -> list[dict]:
    """The advertised list; a later version describes `get_me` differently, so its file's bytes differ from the first's."""
    listed = copy.deepcopy(TOOLS)
    listed[0]["description"] += "" if version == "1.0" else " (v2)"
    return listed


def install(store: PolicyStore, name: str = "widgets", version: str = "1.0", settings: dict | None = None) -> None:
    """Install over what is there, as a caller that read it just before would."""
    current = store.read(name)
    store.install(spec(name, version), tools_of(version), Settings.from_dict(settings or SETTINGS),
                  rev=current.rev if current else None)


def write_golden(destination: Path) -> None:
    """Write the store the Go sentinel's loader test reads, with the console's own writer, over what is at `destination`."""
    with tempfile.TemporaryDirectory() as scratch:
        PolicyStore(Path(scratch)).install(spec(), golden_tools(), Settings.from_dict(SETTINGS), rev=None)
        (destination / "widgets").mkdir(parents=True, exist_ok=True)
        for file in ("spec", "tools", "settings"):
            shutil.copyfile(Path(scratch) / "widgets" / f"{file}.json", destination / "widgets" / f"{file}.json")


if __name__ == "__main__":
    write_golden(Path(sys.argv[1]))
