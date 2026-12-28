"""The shipped plugins as the console would install them, over the tool lists their servers declare."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from core.plugins.adapters import checked
from core.plugins.adapters.policystore import PolicyStore
from core.plugins.domain import entryspec, origin
from core.plugins.domain.settings import Settings
from tests.plugins.labfile import EXAMPLE

LISTS = Path(__file__).resolve().parent / "tool_lists"
#: The tool list each shipped plugin's server declares, by the file it is in.
VECTORS = {"filesystem": "mcp-filesystem-1.0.2", "google-workspace": "workspace-mcp-2.2.1", "github": "github-mcp-server-2.1.0",
           "obsidian": "mcpvault-0.18.3-read-only", "browser": "playwright-mcp-0.0.85", "documents": "markitdown-mcp-0.0.1a8"}
#: A key standing for the image the broker would hold, which no test of the list builds.
CLOSURE = "ab" * 32
#: Where the owner would have pointed the filesystem plugin's `/mnt` slot and the Obsidian plugin's `/vault`: synthetic folders.
FOLDERS = {"filesystem": [{"path": "/mnt/documents", "host_dir": "/Users/example/documents", "mode": "ro"}],
           "obsidian": [{"path": "/vault", "host_dir": "/Users/example/vault", "mode": "ro"}],
           "documents": [{"path": "/mnt/documents", "host_dir": "/Users/example/documents", "mode": "ro"}],
           **{name: [] for name in VECTORS if name not in ("filesystem", "obsidian", "documents")}}


def tools_of(vector: str) -> list[dict[str, Any]]:
    return json.loads((LISTS / f"{vector}.json").read_text(encoding="utf-8"))["tools"]


def write(destination: Path) -> None:
    """Install both into a store of their own and copy the three files of each to `destination`, over what is there."""
    with tempfile.TemporaryDirectory() as scratch:
        store = PolicyStore(Path(scratch))
        for name, vector in VECTORS.items():
            listed = checked.load(lab=EXAMPLE)[name]
            tools = tools_of(vector)
            spec, shown = entryspec.propose(listed.entry, listed.source_digest, tools, CLOSURE, listed.entry.tier, origin.of(f"checked:{name}"))
            settings = Settings.from_dict({"tools": {effect.name: effect.default.value for effect in shown}, "tier_override": None,
                                           "runtime": None, "files": FOLDERS[name]})
            store.install(spec, tools, settings, rev=None)
            (destination / name).mkdir(parents=True, exist_ok=True)
            for file in ("spec", "tools", "settings"):
                shutil.copyfile(Path(scratch) / name / f"{file}.json", destination / name / f"{file}.json")


if __name__ == "__main__":
    write(Path(sys.argv[1]))
