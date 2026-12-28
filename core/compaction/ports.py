"""What the engine asks of the world: a model that writes the checkpoint, and the prefix that is read again at a summary pass."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

__all__ = ["Reply", "Summariser", "Prefix", "SummaryLateError"]


@dataclass(frozen=True)
class Reply:
    """The summariser's answer and what it cost. `units` is the run budget's weight of the call (`core.cost.metering.units_of`)."""

    text: str
    #: "" when it came to an end of its own; "length" when the provider's limit or the cap on its words ended it; "repeating" when it began to loop and the stream was stopped
    #: (`domain.runaway`). The text is what had been written, and the engine does not keep it.
    cut: str = ""
    #: The reply asked for a tool, which is never run: the text is ignored and the model is asked once more.
    called_tool: bool = False
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cached_in: int = 0
    units: int = 0
    latency_ms: int = 0


class SummaryLateError(Exception):
    """The summary ran past the time the owner waits for one (`max_compaction_summary_seconds`, a pass inside a turn): the call was cut and its words are thrown away, and the
    engine writes the checkpoint without the model."""

    def __init__(self, seconds: float) -> None:
        super().__init__(f"the summary took longer than {round(seconds)} s")
        self.seconds = seconds


class Summariser(Protocol):
    """The model that writes the checkpoint: the run's own unless the owner set a `summariser` role."""

    @property
    def window(self) -> int | None:
        """The summariser's own window, or None when it is the run's."""
        ...

    @property
    def thinking(self) -> int:
        """The thinking allowance the request carries, in tokens: counted in the fit."""
        ...

    def summarise(self, messages: Sequence[dict[str, Any]], *, target: int, cap: int) -> Reply:
        """Send `messages` (the history, then the one trailing instruction) for a checkpoint of about `target` tokens, none of it past `cap` words' worth, and answer. Raises when the
        model cannot be reached or does not answer in time."""
        ...


class Prefix(Protocol):
    """The system message, read again where the cache is rebuilt anyway (a summary pass): never on rung 1, never between passes."""

    def reread(self, system: dict[str, Any]) -> dict[str, Any]:
        """The system message to carry on with; `system` itself when nothing changed or nothing could be read."""
        ...
