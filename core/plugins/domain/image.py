"""What a plugin's room runs, pinned (`docs/specs/plugins.md`): an `oci` repository pulled by digest, an `npm` or `pypi` package at one exact version, or
`bundled`: first-party source of the product's own `plugins/<ref>`, with the pins of what it depends on. The schema holds `IMAGE_REF` loosely;
each kind's own form of `ref` is held here."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from core.plugins.domain.fields import choice, exact, text, texts

__all__ = ["BUNDLED_REF", "IMAGE_DIGEST", "IMAGE_REF", "NPM_PIN", "OCI_MAX", "OCI_PART", "PACKAGE_REGISTRIES", "PIN", "Image", "ImageKind", "registry_of"]

IMAGE_DIGEST = r"sha256:[0-9a-f]{64}"
#: No colon, so no tag; a registry on a port is a decision for a self-hoster and not a ref that parses by accident.
IMAGE_REF = r"[A-Za-z0-9@][A-Za-z0-9@._/=+-]{0,254}"
#: An `oci` repository is `OCI_PART`s joined by `/`, at most `OCI_MAX` characters; a `bundled` ref names a folder of `plugins/`.
OCI_PART = r"[a-z0-9]+(?:[._-][a-z0-9]+)*"
OCI_MAX = 255
BUNDLED_REF = r"[a-z][a-z0-9-]{0,31}"
#: A package at one exact version: a pypi `ref` and each pypi `extra`.
PIN = r"[A-Za-z0-9][A-Za-z0-9._-]*==[0-9][A-Za-z0-9.+!_-]*"
NPM_PIN = r"(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*@[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?"


#: The registries an `oci` image of a package the owner typed may be pulled from. The daemon pulls it before any card and outside the proxy, so the
#: package's own bytes may not pick the host: the checked list names its images itself, and a package's comes from here.
PACKAGE_REGISTRIES = ("docker.io", "ghcr.io")


def registry_of(ref: str) -> str:
    """The registry the Docker engine pulls the `oci` repository `ref` from. Its first component is a registry when a path follows it and it has
    a dot or is `localhost`; any other ref is Docker Hub's, `docker.io`."""
    first, slash, _ = ref.partition("/")
    return first if slash and ("." in first or first == "localhost") else "docker.io"


class ImageKind(StrEnum):
    OCI = "oci"
    NPM = "npm"
    PYPI = "pypi"
    BUNDLED = "bundled"


@dataclass(frozen=True)
class Image:
    """An `oci` ref names no tag and its `digest` is what the broker pulls; `extra` is more pypi pins that ride the lock."""

    kind: ImageKind
    ref: str
    digest: str = ""
    extra: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: object, where: str = "image") -> Image:
        body = exact(raw, ("kind", "ref"), where, optional=("digest", "extra"))
        kind = choice(ImageKind, body["kind"], f"{where}.kind")
        form = {ImageKind.OCI: rf"(?=.{{1,{OCI_MAX}}}$){OCI_PART}(?:/{OCI_PART})*", ImageKind.PYPI: PIN, ImageKind.NPM: NPM_PIN, ImageKind.BUNDLED: BUNDLED_REF}[kind]
        digest = text(body["digest"], IMAGE_DIGEST, f"{where}.digest") if "digest" in body else ""
        extra = texts(body["extra"], PIN, f"{where}.extra") if "extra" in body else ()
        if (kind is ImageKind.OCI) != bool(digest) or (extra and kind not in (ImageKind.PYPI, ImageKind.BUNDLED)) or (kind is ImageKind.BUNDLED and not extra):
            raise ValueError(f"{where}: an oci image has a digest and a package none, only pypi and bundled take extra pins, and a bundled image needs some")
        return cls(kind, text(body["ref"], form, f"{where}.ref"), digest, extra)

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind.value, "ref": self.ref, **({"digest": self.digest} if self.digest else {}),
                **({"extra": list(self.extra)} if self.extra else {})}
