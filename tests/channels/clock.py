"""A clock the tests move by hand: `sleep` advances it at once and is recorded, so a wait is asserted, never spent."""

from __future__ import annotations

import asyncio


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = start
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds

    def advance(self, seconds: float) -> None:
        self.t += seconds


class SteppedClock(FakeClock):
    """A clock whose `sleep` waits until `pass_time` has carried it past the wait, so a timer fires only when a test says the time passed."""

    def __init__(self, start: float = 1000.0) -> None:
        super().__init__(start)
        self._waiting: list[tuple[float, asyncio.Future[None]]] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        woken: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiting.append((self.t + seconds, woken))
        await woken

    async def pass_time(self, seconds: float) -> None:
        """Let what is scheduled start its sleep, move the clock on, wake each sleeper whose time has come, and let what they start run."""
        await _settle()
        self.t += seconds
        for due in [w for w in self._waiting if w[0] <= self.t]:
            self._waiting.remove(due)
            if not due[1].done():
                due[1].set_result(None)
        await _settle()


async def _settle() -> None:
    for _ in range(10):
        await asyncio.sleep(0)
