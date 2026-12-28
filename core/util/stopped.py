"""The owner's Stop, as the model's stream meets it.

A run's stop is read between steps, but one step can be a minute-long streamed call. So the stream
asks between pieces whether the run was stopped; if so the piece in hand is the last, the stream
closes, and the call answers with what was said and no tool call. Unreported tokens settle at the
reservation's estimate (`core.inference.sdk`). `metered.streaming(watch=...)` ends a stream the same
way for the call's own reason. A leaf, so `core.security.metered` and the dialects can both name it.
"""

from __future__ import annotations

__all__ = ["OwnerStopped"]


class OwnerStopped(Exception):
    """Raised from the streaming callback when the owner has stopped the run, or when the call's own watch ends it; caught by the dialect that is reading the stream and by nobody else."""
