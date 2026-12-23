from .interfaces import RequestResult


class MockBackend:
    def __init__(self, clock, durations=None):
        self.clock = clock
        self.durations = durations or {}

    async def execute(self, request):
        duration = self.durations.get(request.key, request.api_time_s)
        await self.clock.sleep(duration, request.key, completion=True)
        return RequestResult()
