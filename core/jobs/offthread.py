"""Work that never runs on a turn's thread or a job's: one thread of its own at a time, and once more if it was asked again meanwhile. The private marks' rebuild
(`core.jobs.marks`) and the claims' embedding (`core.jobs.embed`) are asked for after a write and must neither wait for it nor pile up behind each other."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

__all__ = ["Worker"]

logger = logging.getLogger(__name__)


class Worker:
    """Runs `work` on a daemon thread named `name`, one at a time; asked again while it runs, it runs once more. `failed` is told of a thread that could not start (a container at its
    `pids_limit`), and the next request tries again: nothing here may leave `_alive` set with no thread behind it."""

    def __init__(self, work: Callable[[], None], failed: Callable[[Exception], None], *, name: str) -> None:
        self._work, self._failed, self._name = work, failed, name
        self._lock = threading.Lock()
        self._again = False
        self._alive = False

    def poke(self) -> None:
        with self._lock:
            self._again = True
            if self._alive:
                return
            self._alive = True
        try:
            threading.Thread(target=self._run, name=self._name, daemon=True).start()
        except BaseException as exc:
            with self._lock:
                self._alive = False
            if not isinstance(exc, Exception):
                raise
            logger.warning("the %s thread could not start", self._name, exc_info=True)
            self._failed(exc)

    def _run(self) -> None:
        try:
            while True:
                with self._lock:
                    if not self._again:
                        self._alive = False
                        return
                    self._again = False
                try:
                    self._work()
                except Exception:                                         # noqa: BLE001
                    logger.exception("the %s thread's work raised", self._name)
        except BaseException:
            with self._lock:
                self._alive = False
            raise
