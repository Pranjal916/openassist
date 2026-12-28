"""What the security scan reads, and the lockfile collectors that find it.

Pure: a `uv.lock`, `go.mod`, `package-lock.json` or config file in, `Artifact` rows out; no database,
network or core imports. `Artifact` lives here, with its producer, which keeps the scanner free of a cycle.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from core.util.fingerprint import sha256_hex

__all__ = ["Artifact", "python_deps", "go_deps", "npm_deps", "files", "sha"]


@dataclass(frozen=True)
class Artifact:
    """Something whose content decides whether this system is safe. Frozen: a record of scanned bytes."""

    kind: str          # dep | policy | prompt | schedule | skill | tool_manifest
    name: str
    hash: str
    version: str = ""
    ecosystem: str = ""
    path: str = ""
    content: str = ""


sha = sha256_hex


_PY_PIN = re.compile(r'^name\s*=\s*"([^"]+)"\s*$\n^version\s*=\s*"([^"]+)"', re.M)
_GO_PIN = re.compile(r"^\s*([\w./-]+)\s+(v[\w.\-+]+)", re.M)


def python_deps(lock: Path) -> list[Artifact]:
    if not lock.exists():
        return []
    text = lock.read_text(encoding="utf-8", errors="replace")
    out = []
    for name, version in _PY_PIN.findall(text):
        out.append(Artifact("dep", name, sha(f"PyPI\x1f{name}\x1f{version}"),
                            version=version, ecosystem="PyPI", path=str(lock)))
    return out


def go_deps(mod: Path) -> list[Artifact]:
    if not mod.exists():
        return []
    text = mod.read_text(encoding="utf-8", errors="replace")
    out = []
    inside = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("require ("):
            inside = True
            continue
        if inside and stripped == ")":
            inside = False
            continue
        target = stripped[len("require "):] if stripped.startswith("require ") else (
            stripped if inside else "")
        m = _GO_PIN.match(target)
        if m:
            name, version = m.group(1), m.group(2)
            out.append(Artifact("dep", name, sha(f"Go\x1f{name}\x1f{version}"),
                                version=version, ecosystem="Go", path=str(mod)))
    return out


def npm_deps(lock: Path) -> list[Artifact]:
    """Every pinned package in `frontend/package-lock.json`, including transitive ones.

    Lockfile v2/v3: `packages` maps `node_modules/<name>` to `{version}`. The root entry (`""`) and
    `link: true` workspace symlinks are skipped.
    """
    if not lock.exists():
        return []
    try:
        data = json.loads(lock.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError:
        return []
    out = []
    for location, meta in (data.get("packages") or {}).items():
        if not location or not isinstance(meta, dict) or meta.get("link"):
            continue
        version = meta.get("version")
        if not version:
            continue
        name = location.split("node_modules/")[-1]
        out.append(Artifact("dep", name, sha(f"npm\x1f{name}\x1f{version}"),
                            version=version, ecosystem="npm", path=str(lock)))
    return out


def files(paths: list[tuple[str, Path]]) -> list[Artifact]:
    out = []
    for kind, path in paths:
        if not path.exists():
            continue
        content = path.read_text(encoding="utf-8", errors="replace")
        out.append(Artifact(kind, path.name, sha(content), path=str(path), content=content))
    return out
