"""The one grammar for SKILL.md frontmatter, shared by the registry and the bundled reader; a leaf module."""

from __future__ import annotations

import re

__all__ = ["FENCE", "parse", "declared_tools"]

#: The frontmatter fence: `---`, a block, `---`.
FENCE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)


def parse(block: str) -> dict:
    """A small YAML subset: `key: value` and one level of nesting.

    Not a YAML library: this parses untrusted bundles, and anything unparsable is ignored, so a missing required
    key fails closed at the caller.
    """
    out: dict = {}
    current: dict | None = None
    for raw in block.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw.startswith((" ", "\t")):
            if current is None:
                continue
            key, _, value = raw.strip().partition(":")
            if _:
                current[key.strip()] = value.strip().strip("'\"")
            continue
        key, _, value = raw.partition(":")
        if not _:
            continue
        key, value = key.strip(), value.strip().strip("'\"")
        if value:
            out[key], current = value, None
        else:
            current = {}
            out[key] = current
    return out


def declared_tools(text: str, *, where: str) -> tuple[str, ...] | None:
    """The tools a SKILL.md declares (`allowed-tools`, space-separated, or `tools:`, comma-separated), or None.

    Both set is refused; a non-string is refused, as reading it as none would leave a turn unnarrowed. `where`
    names the file."""
    match = FENCE.match(text)
    meta = parse(match.group(1)) if match else {}
    keys = [key for key in ("allowed-tools", "tools") if key in meta]
    if len(keys) > 1:
        raise ValueError(f"{where}: sets both `allowed-tools:` and `tools:`; refused rather than choosing one")
    if not keys:
        return None
    raw = meta[keys[0]]
    if not isinstance(raw, str):
        raise ValueError(
            f"{where}: `{keys[0]}:` must be a string of tool names ({'space' if keys[0] == 'allowed-tools' else 'comma'}-separated), "
            f"found {type(raw).__name__} ({raw!r}); refused rather than read as declaring "
            "nothing")
    return tuple(t for t in (raw.split() if keys[0] == "allowed-tools" else (t.strip() for t in raw.split(","))) if t)
