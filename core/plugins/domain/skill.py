"""A skill a plugin brings (Agent Skills: a folder with a `SKILL.md`), as the install card lists it and accept registers it."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Bundle"]


@dataclass(frozen=True)
class Bundle:
    """`path` is the folder the install staged, and `sha256` the hash of its every file (`core.skills.registry.bundle_sha256`) at that
    moment: accept registers the bundle only if the folder still hashes to it. `loaded` is false for a skill that carries `scripts/`: those
    are listed on the card and never installed (instruction-only at P1). `text` is its `SKILL.md` as staged, which the card shows whole, so the
    owner's tap grants the bytes they read; `always` is whether its frontmatter names `always:` (refused at install: only a bundled skill may
    apply to every turn); `asked` is the `allowed-tools` it names, or `None` for all of the plugin's own."""

    name: str
    path: str
    sha256: str
    loaded: bool
    text: str = ""
    always: bool = False
    asked: tuple[str, ...] | None = None
    #: The skill scan's verdict on the staged bytes (`core.skills.registry.review`), `ok` or `concern`, and what it found: on the card
    #: before the tap, and stored against the registered hash at accept.
    verdict: str = ""
    findings: str = ""
