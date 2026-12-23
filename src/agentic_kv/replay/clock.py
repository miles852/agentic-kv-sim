import asyncio
import heapq
from typing import Protocol

from ..trace.converter import number


def micros(seconds):
    return round(number(seconds, "duration") * 1_000_000)


class Clock(Protocol):
    now: int

    def start(self, sessions: int): ...
    def finish(self): ...
    async def sleep(self, seconds, key, *, completion=False): ...


class VirtualClock:
    """Each live session owns at most one timer. Advance only when all are parked."""

    def start(self, sessions):
        self.now = 0
        self.live = sessions
        self.queue = []

    def _advance(self):
        if self.queue and len(self.queue) == self.live:
            self.now, _, _, future = heapq.heappop(self.queue)
            future.set_result(None)

    async def sleep(self, seconds, key, *, completion=False):
        future = asyncio.get_running_loop().create_future()
        # At a tie, complete in-flight requests before submitting ready ones.
        heapq.heappush(self.queue, (self.now + micros(seconds), not completion, key, future))
        self._advance()
        await future

    def finish(self):
        self.live -= 1
        self._advance()


class RealClock:
    """Use monotonic elapsed microseconds for real HTTP requests."""

    def start(self, sessions):
        self.origin = asyncio.get_running_loop().time()

    @property
    def now(self):
        return round((asyncio.get_running_loop().time() - self.origin) * 1_000_000)

    async def sleep(self, seconds, key, *, completion=False):
        await asyncio.sleep(seconds)

    def finish(self):
        pass
