"""How the Files plugin's answers are read: by shape, bounded, never believed past that.

Payloads (`structuredContent` or text) are brought to text; secret-shaped lines are dropped and text is capped.
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Callable, Mapping
from typing import Any

from core.fileindex.domain.exclude import excluded

__all__ = ["MAX_DEPTH", "MAX_FILES", "MAX_TEXT", "Listed", "kept", "labelled", "payload_text", "texts", "tree"]

MAX_DEPTH = 24
MAX_FILES = 50_000
#: The most of one file's text that is kept to search, in bytes.
MAX_TEXT = 120 * 1024
_NAME = re.compile(r"[^\x00-\x1f\x7f/]{1,255}")

Listed = list[str]


def payload_text(data: Mapping[str, Any]) -> str | None:
    """The one text a tool's answer says: the `text` the reader keeps for a server that sends words, else `content` of its `structuredContent`; none if it sent neither."""
    for key in ("text", "content", "result"):
        value = data.get(key)
        if isinstance(value, str):
            return value
    return None


def _nodes(data: Mapping[str, Any]) -> list[Any] | None:
    text = payload_text(data)
    try:
        nodes = json.loads(text) if text is not None else data.get("tree")
    except ValueError:
        return None
    return nodes if isinstance(nodes, list) else None


def _name(node: Any) -> str:
    """The name a listing node carries if it is a clean one component, else ""."""
    name = node.get("name") if isinstance(node, dict) else None
    return name if isinstance(name, str) and _NAME.fullmatch(name) and name not in (".", "..") else ""


def tree(data: Mapping[str, Any], patterns: tuple[str, ...]) -> tuple[Listed, str]:
    """`(files, says)` from a `directory_tree` answer: relative paths, no excluded names, within `MAX_FILES` and
    `MAX_DEPTH`. A cut listing is a failure (`says`), never taken as whole."""
    nodes = _nodes(data)
    if nodes is None:
        return [], "the folder's listing was not a list of files"
    found: Listed = []
    stack: list[tuple[list[Any], str, int]] = [(nodes, "", 0)]
    while stack:
        level, base, depth = stack.pop()
        if depth > MAX_DEPTH:
            return [], f"the folder goes deeper than {MAX_DEPTH} levels"
        for node in level:
            if not (name := _name(node)) or excluded(rel := posixpath.join(base, name), patterns):
                continue
            if node.get("type") == "directory" and isinstance(node.get("children"), list):
                stack.append((node["children"], rel, depth + 1))
            elif node.get("type") == "file":
                found.append(rel)
    if len(found) > MAX_FILES:
        return [], f"the folder holds more than {MAX_FILES:,} files to list in one read; add its subfolders instead"
    return sorted(found), ""


def texts(output: str, asked: list[str]) -> dict[str, str | None]:
    """`{path: text}` from a `read_multiple_files` answer, each file's text running from its `<path>:` line to the
    next; `None` for a path missing or answered as an error."""
    marks: list[tuple[int, int, str, bool]] = []
    for path in asked:
        found = re.search(rf"(?m)^{re.escape(path)}:([^\n]*)$", output)
        if found:
            marks.append((found.start(), found.end(), path, found.group(1).strip() != ""))
    marks.sort()
    out: dict[str, str | None] = dict.fromkeys(asked)
    for i, (_, end, path, error) in enumerate(marks):
        stop = marks[i + 1][0] if i + 1 < len(marks) else len(output)
        body = output[end + 1 : stop] if end < len(output) else ""
        body = re.sub(r"\n?---\n?$", "", body.rstrip("\n") + "\n").rstrip("\n") if not error else ""
        out[path] = None if error else body
    return out


#: The word (not inside a longer one, but after an underscore is fine: `client_secret`, `access_token`), an optional closing quote (a JSON or YAML key is written `"api_key": "x"`, and the quote stands between the word and its colon), then `:`, `=` or `is`, then something.
_LABEL = re.compile(r"""(?i)(?<![a-z])(pass(?:word|wd|phrase)?|secret|token|api[ _-]?key|private[ _-]?key|credential|pin|cvv|iban|ssn)(?![a-z])["'`]?\s*(?:is\b|[:=])\s*\S""")


def labelled(line: str) -> bool:
    """Whether the line names a secret and gives it (`password: x`, `api key is x`, `"api_key": "x"`). The shape of a long key or a one-time code is the composition's to add."""
    return bool(_LABEL.search(line))


def kept(text: str, is_secret: Callable[[str], bool]) -> str:
    """`text` without the lines shaped like a secret, cut to `MAX_TEXT` bytes on a line. A file the index may read is not one whose password the index may keep."""
    out: list[str] = []
    size = 0
    for line in text.splitlines():
        if not line.strip() or is_secret(line):
            continue
        size += len(line.encode("utf-8", "ignore")) + 1
        if size > MAX_TEXT:
            break
        out.append(line)
    return "\n".join(out)
