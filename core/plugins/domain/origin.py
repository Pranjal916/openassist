"""Where a plugin came from: the checked list by name, the registry by exact name, a package by URL and sha256, or a pasted line by its
canonical text (`paste.Line.text`).

Read once and carried through score, spec, caveat and card; recorded as `WorkloadSpec.origin`. It says where files came
from, never who vouches: the checked list vouches by name and digest.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from core.workload.fetch import host_of

__all__ = ["Kind", "Origin", "of", "recorded"]

#: Between a package's URL and its sha256 in the source the owner types and the spec records.
PIN = "#sha256="


class Kind(StrEnum):
    CHECKED = "checked"
    REGISTRY = "registry"
    PACKAGE = "package"
    LINE = "line"


@dataclass(frozen=True)
class Origin:
    """`name` as its source writes it; whether it is well formed is the resolver's to say."""

    kind: Kind
    name: str

    @property
    def text(self) -> str:
        return f"{self.kind.value}:{self.name}"

    @property
    def checked(self) -> bool:
        return self.kind is Kind.CHECKED

    @property
    def registry(self) -> bool:
        return self.kind is Kind.REGISTRY

    @property
    def package(self) -> bool:
        return self.kind is Kind.PACKAGE

    @property
    def line(self) -> bool:
        return self.kind is Kind.LINE

    @property
    def inferred(self) -> bool:
        """A registry server or a pasted line: no block, so inference fills every field and the floor reads it."""
        return self.kind in (Kind.REGISTRY, Kind.LINE)

    @property
    def host(self) -> str | None:
        """The host a package is read from, the one name the owner's source shows; `None` for any other origin."""
        return host_of(self.name.partition(PIN)[0]) if self.package else None

    @property
    def pin(self) -> str | None:
        """The sha256 a package is pinned at, as the owner typed it; `None` for any other origin."""
        return self.name.partition(PIN)[2] if self.package else None


def of(source: str) -> Origin | None:
    """The origin a source names by its prefix, or `None` for a source of no kind this console installs."""
    kind, colon, name = source.partition(":")
    try:
        return Origin(Kind(kind), name) if colon and name else None
    except ValueError:
        return None


def recorded(origin: str | None, plugin: str) -> Origin:
    """The origin a stored spec records; none is read as the checked list's, an assumption the page never vouches on."""
    return (of(origin) if origin else None) or Origin(Kind.CHECKED, plugin)
