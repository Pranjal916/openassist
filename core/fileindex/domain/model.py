"""The shapes the index is made of: a folder the Files plugin was given, a file seen in it, and what kind of file it is by its name.

A file is `new` when it was listed and not read, `indexed` when its text was read and is searchable (a file that is not text is `listed`: its name is searchable and nothing
else) and `skipped` with a reason when it could not be read. A file a later listing does not name is forgotten.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

__all__ = ["LIST_TOOL", "READ_TOOL", "Folder", "Kind", "State", "kind_of", "readable"]

#: The two read tools of the Files plugin (the reference MCP filesystem server) the index calls, and no other.
LIST_TOOL = "directory_tree"
READ_TOOL = "read_multiple_files"


class Kind(StrEnum):
    MARKDOWN = "markdown"
    TEXT = "text"
    PDF = "pdf"
    IMAGE = "image"
    OFFICE = "office"
    OTHER = "other"


class State(StrEnum):
    NEW = "new"
    INDEXED = "indexed"
    LISTED = "listed"
    SKIPPED = "skipped"


_TEXT = frozenset(["md", "markdown", "txt", "text", "rst", "org", "adoc", "csv", "tsv", "json", "jsonl", "yaml", "yml", "toml", "ini", "cfg", "conf", "html", "htm", "xml", "tex", "bib", "srt", "vtt", "log", "py", "js", "mjs", "ts", "tsx", "jsx", "go", "rs", "java", "kt", "swift", "c", "h", "cc", "cpp", "hpp", "cs", "rb", "php", "sh", "zsh", "bash", "fish", "sql", "lua", "pl", "r", "scala", "dart", "vue", "svelte", "css", "scss", "ipynb"])
_IMAGE = frozenset(["png", "jpg", "jpeg", "gif", "heic", "heif", "webp", "tif", "tiff", "bmp", "svg", "raw", "cr2", "nef"])
_OFFICE = frozenset(["doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "pages", "numbers", "key", "rtf"])


def readable(kind: Kind) -> bool:
    """Whether the index reads the text of a file of this kind. A PDF, an image and an Office file are listed by name only: their text needs an extractor that is not built."""
    return kind in (Kind.MARKDOWN, Kind.TEXT)


def kind_of(name: str) -> Kind:
    """The kind of file `name` is, from its last extension. A name with none (`Makefile`, `LICENSE`) is `other`: only a name the index knows as text is read."""
    ext = name.rpartition(".")[2].lower() if "." in name.strip(".") else ""
    if ext in ("md", "markdown"):
        return Kind.MARKDOWN
    if ext in _TEXT:
        return Kind.TEXT
    if ext == "pdf":
        return Kind.PDF
    if ext in _IMAGE:
        return Kind.IMAGE
    if ext in _OFFICE:
        return Kind.OFFICE
    return Kind.OTHER


@dataclass(frozen=True)
class Folder:
    """A folder a plugin was given: where it stands in the plugin's room (`room_path`), where it is on the host (`host_dir`) and the mode the owner gave it."""

    plugin: str
    room_path: str
    host_dir: str
    mode: str

    @property
    def key(self) -> str:
        return f"{self.plugin}:{self.room_path}"
