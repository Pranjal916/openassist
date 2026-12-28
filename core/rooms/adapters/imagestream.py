"""The engine's pull and build, streamed: docker-py's low-level `api.pull(stream=True, decode=True)` and `api.build(decode=True)`, so each layer's
bytes and each line a build prints reach the broker's `Progress` (`core/rooms/domain/progress.py`) as they come, instead of `images.pull` and `images.build`
returning only at the end and the build's log being thrown away. An `error` the engine streams is raised as the `EngineError` it is. The client and the
engine's failures are `engine.py`'s, the one module that imports docker (`tests/architecture/test_docker_only_in_the_broker.py`)."""

from __future__ import annotations

import contextlib
import io
from collections.abc import Callable, Mapping
from typing import Any

from core.rooms.domain.progress import built_id, error_of
from core.rooms.ports import Built, EngineError

__all__ = ["build", "pull"]

Seen = Callable[[Mapping[str, Any]], None] | None


def _said(event: Any, progress: Seen) -> None:
    """One event to `progress` (a failing reader never fails the pull); an `error` the engine streamed is raised."""
    if progress is not None and isinstance(event, Mapping):
        with contextlib.suppress(Exception):
            progress(event)
    if failed := error_of(event):
        raise EngineError(failed)


def pull(client: Any, reference: str, progress: Seen, *, failures: tuple[type[BaseException], ...]) -> Built:
    """`repository@sha256:...`, which the engine verifies against the digest."""
    try:
        for event in client.api.pull(reference, stream=True, decode=True):
            _said(event, progress)
        image = client.images.get(reference)
    except failures as exc:
        raise EngineError(f"the engine did not pull the image: {exc}") from exc
    return Built(image.id, str(image.attrs.get("Architecture", "")))


def build(client: Any, context: bytes, args: Mapping[str, str], labels: Mapping[str, str], progress: Seen, *, timeout: int,
          failures: tuple[type[BaseException], ...]) -> Built:
    """The tar `context` built with no cache, as `images.build` builds it; the image is the first one an event names (`built_id`)."""
    try:
        made = None
        for event in client.api.build(fileobj=io.BytesIO(context), custom_context=True, buildargs=dict(args), labels=dict(labels), rm=True,
                                      forcerm=True, nocache=True, pull=True, timeout=timeout, decode=True):
            _said(event, progress)
            made = made or built_id(event)
        if made is None:
            raise EngineError("the engine's build named no image")
        image = client.images.get(made)
    except failures as exc:
        raise EngineError(f"the engine did not build the image: {exc}") from exc
    return Built(image.id, str(image.attrs.get("Architecture", "")))
