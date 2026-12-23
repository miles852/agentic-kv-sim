from ..replay.interfaces import RequestResult
from .cache import Cache


class CPUSimulatorBackend:
    def __init__(self, clock, config):
        self.clock = clock
        self.cache = Cache(config)
        self.stats = {}

    async def execute(self, request):
        stats = self.stats[request.key] = {}
        with self.cache.request(request, stats) as hits:
            await self.clock.sleep(request.api_time_s, request.key, completion=True)
        return RequestResult(cached_tokens=hits)
