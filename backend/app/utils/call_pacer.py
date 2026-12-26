"""Keep calls to a provider under its rate limit."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class CallPacer:
    """Let a provider see at most ``calls`` arrive in any ``seconds``.

    A turn ends that long after its answer, not after its start. The provider
    counts arrivals, and opening a connection can delay one by a good part of
    a second.
    """

    def __init__(self, calls: int, seconds: float) -> None:
        self._seconds = seconds
        self._turns = asyncio.Semaphore(max(1, calls))

    @asynccontextmanager
    async def turn(self) -> AsyncIterator[None]:
        await self._turns.acquire()
        try:
            yield
        finally:
            asyncio.get_running_loop().call_later(
                self._seconds,
                self._turns.release,
            )
