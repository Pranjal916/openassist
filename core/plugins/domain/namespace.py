"""The rows of a `memory-namespace-policy` spec (`contracts/workload-spec.schema.json`): what a turn may read of each part of the memory folder
and write to it. Split from `workload_spec` for its size; that module re-exports every name here."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from core.plugins.domain.fields import exact as _exact
from core.plugins.domain.fields import text as _text

__all__ = ["NAMESPACE", "NAMESPACE_PATH", "Namespace", "ReadMode", "WriteMode", "parse"]

NAMESPACE = r"[a-z][a-z-]{0,31}"
NAMESPACE_PATH = r"[A-Za-z0-9][A-Za-z0-9_./-]{0,127}"


class ReadMode(StrEnum):
    """Declared in the order a child may move along: right is narrower."""

    ALWAYS = "always"
    CLEAN = "clean"
    NONE = "none"


class WriteMode(StrEnum):
    """Declared in the order a child may move along: right is narrower."""

    ALWAYS = "always"
    HELD = "held"
    OWNER = "owner"
    NONE = "none"


@dataclass(frozen=True)
class Namespace:
    name: str
    path: str
    read: ReadMode
    write: WriteMode

    @classmethod
    def from_dict(cls, raw: object) -> Namespace:
        body = _exact(raw, ("name", "path", "read", "write"), "namespaces")
        path = _text(body["path"], NAMESPACE_PATH, "namespaces.path")
        if ".." in path.split("/"):
            raise ValueError("namespaces.path: climbs out of its root")
        return cls(_text(body["name"], NAMESPACE, "namespaces.name"), path,
                   ReadMode(body["read"]), WriteMode(body["write"]))

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "path": self.path, "read": self.read.value,
                "write": self.write.value}


def parse(raw: object) -> tuple[Namespace, ...]:
    """Rows with a name and a path of their own: a path two rows share would have no one owner."""
    if not isinstance(raw, list):
        raise ValueError("namespaces: not a list")
    rows = tuple(Namespace.from_dict(r) for r in raw)
    for key in ("name", "path"):
        seen = [getattr(r, key).casefold() for r in rows]
        if len(set(seen)) != len(seen):
            raise ValueError(f"namespaces: two rows share a {key}")
    return rows
