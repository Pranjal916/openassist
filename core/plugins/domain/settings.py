"""What the owner sets on an installed plugin, `settings.json`: per-tool postures, tier and runtime overrides (`None`:
none), and the host folder behind each path. Postures are the owner's alone: no tier or block writes `off`."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, NamedTuple

from core.plugins.domain.fields import choice, exact, text
from core.plugins.domain.workload_spec import TOOL_PIN, FsMode, Runtime, Tier

__all__ = ["Folder", "Posture", "Settings"]


class Posture(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    OFF = "off"


#: A path the broker can hand the engine: absolute, no control characters or lone surrogates, at most `PATH_MAX`.
PATH_MAX = 4096
_PATH = rf"/[^\x00-\x1f\x7f\ud800-\udfff]{{0,{PATH_MAX - 1}}}"


def _absolute(value: object, where: str) -> str:
    path = text(value, _PATH, where)
    if {".", ".."} & set(path.split("/")):
        raise ValueError(f"{where}: a path with no dot segments")
    return path


def _tools(raw: object) -> tuple[tuple[str, Posture], ...]:
    if not isinstance(raw, dict):
        raise ValueError("settings.tools: not an object")
    return tuple(sorted((text(k, TOOL_PIN, "settings.tools"), choice(Posture, v, "settings.tools.posture"))
                        for k, v in raw.items()))


class Folder(NamedTuple):
    """A room path, its host folder and the owner's mode (`ro`, `rw`, or none for the declared widest); it may only tighten."""

    path: str
    host_dir: str
    mode: FsMode | None = None


def _files(raw: object) -> tuple[Folder, ...]:
    if not isinstance(raw, list):
        raise ValueError("settings.files: not a list")
    rows = [exact(row, ("path", "host_dir"), "settings.files", optional=("mode",)) for row in raw]
    return tuple(sorted(Folder(_absolute(r["path"], "settings.files.path"), _absolute(r["host_dir"], "settings.files.host_dir"),
                               choice(FsMode, r["mode"], "settings.files.mode") if "mode" in r else None) for r in rows))


@dataclass(frozen=True)
class Settings:
    #: (tool, posture), sorted by tool name.
    tools: tuple[tuple[str, Posture], ...]
    tier_override: Tier | None = None
    runtime: Runtime | None = None
    #: The folders behind the plugin's declared paths, sorted by room path.
    files: tuple[Folder, ...] = ()

    @classmethod
    def from_dict(cls, raw: object) -> Settings:
        body = exact(raw, ("tools", "tier_override", "runtime", "files"), "settings")
        override, runtime = body["tier_override"], body["runtime"]
        return cls(_tools(body["tools"]),
                   None if override is None else choice(Tier, override, "settings.tier_override"),
                   None if runtime is None else choice(Runtime, runtime, "settings.runtime"),
                   _files(body["files"]))

    def tier_in_force(self, computed: Tier) -> Tier:
        """The tier the plugin is held to: the owner's override of Settings › Advanced, else the one it was accepted at."""
        return self.tier_override or computed

    def with_files(self, raw: object) -> Settings:
        """These settings with folders `raw` (`{path, host_dir, mode?}` rows); `ValueError` for a bad or duplicate row. Grammar only."""
        folders = _files(raw)
        if len({folder.path for folder in folders}) != len(folders):
            raise ValueError("settings.files: a path is given two folders")
        return dataclasses.replace(self, files=folders)

    def to_dict(self) -> dict[str, Any]:
        return {"tools": {name: posture.value for name, posture in self.tools},
                "tier_override": self.tier_override.value if self.tier_override else None,
                "runtime": self.runtime.value if self.runtime else None,
                "files": self.file_rows()}

    def file_rows(self) -> list[dict[str, str]]:
        """The folders as `with_files` takes them back: rows of `{path, host_dir, mode?}`."""
        return [{"path": f.path, "host_dir": f.host_dir, **({"mode": f.mode.value} if f.mode else {})} for f in self.files]
