import asyncio
import unittest

from agentic_kv.replay.clock import VirtualClock
from agentic_kv.replay.engine import ReplayEngine
from agentic_kv.replay.interfaces import PreparedRequest
from agentic_kv.replay.mock import MockBackend


def pair(sid, duration, wait):
    return [PreparedRequest(sid, i, (300+i,), "test", "synthetic_ids", 1,
                            0 if not i else 999, duration if not i else 1,
                            wait if not i else None) for i in range(2)]


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.groups = {"B": pair("B", 2, 1), "A": pair("A", 5, 2)}
        self.clock = VirtualClock()

    def replay(self, backend=None, offsets=None):
        return asyncio.run(ReplayEngine().run(self.groups, backend or MockBackend(self.clock),
                                              self.clock, offsets))

    def test_overlap_and_slowdown(self):
        events = self.replay()
        self.assertEqual([(e["session_id"], e["submit_s"], e["finish_s"]) for e in events],
                         [("A", 0, 5), ("B", 0, 2), ("B", 3, 4), ("A", 7, 8)])
        slower = self.replay(MockBackend(self.clock, {("A", 0): 9}))
        self.assertEqual([e["submit_s"] for e in slower], [0, 0, 3, 11])
        self.assertEqual(self.replay(offsets={"A": 1})[-1]["finish_s"], 9)

    def test_tie_priority_and_zero(self):
        history = []

        class Recording(MockBackend):
            async def execute(self, req):
                history.append(("start", req.key))
                result = await super().execute(req)
                history.append(("end", req.key))
                return result

        self.groups["A"] = pair("A", 0, 0)
        self.replay(Recording(self.clock), {"A": 2})
        self.assertEqual(history[1:5], [("end", ("B", 0)), ("start", ("A", 0)),
                                       ("end", ("A", 0)), ("start", ("A", 1))])

    def test_failure_isolated(self):
        class Failing(MockBackend):
            async def execute(self, req):
                if req.session_id == "A":
                    raise RuntimeError("failed")
                return await super().execute(req)

        events = self.replay(Failing(self.clock))
        self.assertEqual([e["status"] for e in events], ["failed", "skipped", "ok", "ok"])
        self.assertIsNone(events[1]["submit_s"])
        self.assertEqual(events[-1]["finish_s"], 4)
