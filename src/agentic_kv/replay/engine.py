import asyncio

from .clock import Clock, micros
from .interfaces import ReplayBackend


class ReplayEngine:
    async def run(self, sessions, backend: ReplayBackend, clock: Clock, offsets=None):
        offsets = offsets or {}
        if offsets.keys() - sessions.keys():
            raise ValueError("unknown session offset")
        for offset in offsets.values():
            micros(offset)
        clock.start(len(sessions))
        events = []

        async def worker(sid, requests):
            offset = offsets.get(sid, 0)
            delay = offset + requests[0].arrival_s
            failed = False
            try:
                for request in requests:
                    event = dict(session_id=sid, turn_id=request.turn_id,
                                 input_digest=request.input_digest, input_source=request.input_source,
                                 input_tokens=len(request.input_ids), output_tokens=request.output_tokens,
                                 offset_s=offset, arrival_s=request.arrival_s,
                                 wait_after_s=request.wait_after_s, ready_s=None, submit_s=None,
                                 finish_s=None, cached_tokens=None, status="skipped", error=None)
                    if failed:
                        events.append(event)
                        continue
                    event["ready_s"] = (clock.now + micros(delay)) / 1e6
                    await clock.sleep(delay, request.key)
                    event["submit_s"] = clock.now / 1e6
                    events.append(event)
                    try:
                        result = await backend.execute(request)
                        event.update(status="ok", cached_tokens=result.cached_tokens)
                    except Exception as exc:
                        failed = True
                        event.update(status="failed", error=f"{type(exc).__name__}: {exc}")
                    event["finish_s"] = clock.now / 1e6
                    delay = request.wait_after_s
            finally:
                clock.finish()

        await asyncio.gather(*(worker(sid, group) for sid, group in sessions.items()))
        return events
