"""The clock the console's pump and its streams pace by (`ports.Clock`): the monotonic clock and the loop's own sleep. Tests move a fake."""

from __future__ import annotations

import asyncio
import time

__all__ = ["SystemClock"]


class SystemClock:
    def now(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
