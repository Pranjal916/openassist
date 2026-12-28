"""What an image request has done so far, for the install page: a bounded tail of the engine's output.

Pull and build events stream in; `Progress` keeps the last `MAX_LINES` (`MAX_BYTES` total) and a pull's byte share,
read like `tool_progress` plus `percent` and `step`. The text is untrusted: escapes stripped, drawn as text. Memory
only, and carries nothing the build was given (`tests/rooms/test_image_progress.py`).
"""

from __future__ import annotations

import re
import threading
from collections import deque
from collections.abc import Mapping
from typing import Any

__all__ = ["MAX_BYTES", "MAX_LINES", "Progress", "built_id", "error_of"]

#: The most lines kept, and the most bytes of them: the newest win.
MAX_LINES = 200
MAX_BYTES = 16 * 1024
#: The longest one line is kept.
LINE_CHARS = 240
_ESCAPES = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[@-_]|[\x00-\x08\x0b-\x1f\x7f]")
_STEP = re.compile(r"^Step (\d+)/(\d+) : ")


def _clean(text: str) -> str:
    return _ESCAPES.sub("", text).rstrip()[:LINE_CHARS]


class Progress:
    """One request's tail. `feed` takes the engine's events as they come, from the build's thread; `read` is what a poll sees."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lines: deque[str] = deque(maxlen=MAX_LINES)
        self._size = 0
        self._count = 0
        self._layers: dict[str, tuple[int, int]] = {}
        self._said: dict[str, str] = {}
        self._step: tuple[int, int] | None = None
        self.done = False
        self.failed = False

    def line(self, text: str) -> None:
        """One line of output, cleaned and kept."""
        for part in text.splitlines() or [""]:
            clean = _clean(part)
            if not clean:
                continue
            with self._lock:
                if found := _STEP.match(clean):
                    self._step = (int(found.group(1)), int(found.group(2)))
                self._keep(clean)

    def _keep(self, clean: str) -> None:
        if len(self._lines) == self._lines.maxlen:
            self._size -= len(self._lines[0].encode())
        self._lines.append(clean)
        self._size += len(clean.encode())
        self._count += 1
        while self._size > MAX_BYTES and len(self._lines) > 1:
            self._size -= len(self._lines.popleft().encode())

    def feed(self, event: Mapping[str, Any]) -> None:
        """One streamed event (`stream`, a layer `status`, `error`); a layer's status is kept only when it changes."""
        if not isinstance(event, Mapping):
            return
        if isinstance(event.get("stream"), str):
            self.line(event["stream"])
        if isinstance(event.get("error"), str):
            self.line(event["error"])
        status, layer = event.get("status"), event.get("id")
        if not isinstance(status, str):
            return
        detail = event.get("progressDetail")
        current, total = (detail.get("current"), detail.get("total")) if isinstance(detail, Mapping) else (None, None)
        if isinstance(layer, str) and isinstance(current, int) and isinstance(total, int) and total > 0:
            with self._lock:
                self._layers[layer] = (min(current, total), total)
        said = f"{layer}: {status}" if isinstance(layer, str) else status
        if isinstance(layer, str):
            with self._lock:
                if self._said.get(layer) == status:
                    return
                self._said[layer] = status
                if status in ("Download complete", "Pull complete", "Already exists") and layer in self._layers:
                    self._layers[layer] = (self._layers[layer][1], self._layers[layer][1])
        self.line(said)

    def read(self) -> dict[str, Any]:
        """`{tail, lines, bytes, percent, step, done, failed}`; `percent` None until a size is known, builds have `step`."""
        with self._lock:
            done = sum(current for current, _ in self._layers.values())
            total = sum(size for _, size in self._layers.values())
            return {"tail": "\n".join(self._lines), "lines": self._count, "bytes": done,
                    "percent": round(100 * done / total) if total else None, "step": list(self._step) if self._step else None,
                    "done": self.done, "failed": self.failed}


def built_id(event: Any) -> str | None:
    """The image a build event names: `aux.ID`, or the id on a "Successfully built" line."""
    if not isinstance(event, Mapping):
        return None
    aux, stream = event.get("aux"), event.get("stream")
    if isinstance(aux, Mapping) and isinstance(aux.get("ID"), str):
        return str(aux["ID"])
    return stream.split()[-1] if isinstance(stream, str) and stream.startswith("Successfully built ") else None


def error_of(event: Any) -> str | None:
    """The failure an event streamed, cut short, or None."""
    return str(event["error"]).strip()[:400] if isinstance(event, Mapping) and event.get("error") else None
