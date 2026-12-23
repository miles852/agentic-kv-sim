import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from agentic_kv.replay.clock import VirtualClock
from agentic_kv.replay.engine import ReplayEngine
from agentic_kv.replay.interfaces import RequestResult
from agentic_kv.replay.mock import MockBackend
from agentic_kv.replay.prepare import Builder, parse_request, prepare
from agentic_kv.trace.loader import load_sessions, write_rows

TRACE = Path(__file__).resolve().parents[1] / "data/processed/agentic.jsonl"


def sample(sid="A", turn=0, wait=None):
    return dict(session_id=sid, turn_id=turn, arrival_s=0, api_time_s=1,
                wait_after_s=wait, input_tokens=5, output_tokens=2,
                block_size=4, tail_tokens=1, hash_id_scope="local", hash_ids=[10])


class PrepareTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "trace"
        self.output = Path(tmp.name) / "requests"

    def test_blocks_and_tail(self):
        build = Builder(0).build
        a, b, c = map(build, [sample(), sample(turn=1), sample("B")])
        self.assertEqual(a["input_ids"][:4], b["input_ids"][:4])
        self.assertNotEqual(a["input_ids"][:4], c["input_ids"][:4])
        self.assertEqual(len(b["input_ids"]), 5)
        self.assertEqual(b["shared_blocks"], 1)
        self.assertEqual(Builder(0).build(sample()), a)

    def test_reject_bad_trace(self):
        for rows in ([], [sample(wait=1)], [sample(), sample(turn=1)],
                     [sample(wait=0), sample()], [sample(turn=2)], [sample(wait=-1)],
                     [dict(sample(), arrival_s=float("inf"))], [dict(sample(), hash_ids=[])]):
            self.source.write_text("".join(json.dumps(r)+"\n" for r in rows))
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                prepare(self.source, self.output)
        with self.assertRaisesRegex(ValueError, "tokenizer"):
            prepare(self.source, self.output, mode="recorded_history")

    def test_tampering(self):
        row = Builder(0).build(sample())
        for patch in (dict(input_digest="wrong"), dict(input_tokens=4)):
            write_rows(self.output, [dict(row, **patch)])
            with self.assertRaisesRegex(ValueError, "A, 0"):
                load_sessions(self.output, parse_request)

    def test_real_two_backends(self):
        class Recorder(MockBackend):
            def __init__(self, clock, text, durations):
                super().__init__(clock, durations)
                self.seen = {}
                self.text = text

            async def execute(self, request):
                self.seen[request.key] = request.input_ids, request.input_digest
                await super().execute(request)
                return RequestResult(text=self.text)

        self.assertEqual(prepare(TRACE, self.output), (1, 33))
        clock = VirtualClock()
        first = Recorder(clock, "first", {})
        second = Recorder(clock, "second", {("trace_0002", 0): 10})
        def run(backend):
            sessions = load_sessions(self.output, parse_request)
            return asyncio.run(ReplayEngine().run(sessions, backend, clock))
        events = run(first)
        self.assertEqual(events, run(first))
        self.assertEqual(run(second)[1]["submit_s"], 13)
        self.assertEqual(first.seen, second.seen)
        self.assertEqual(len(first.seen), 33)
        self.assertEqual(sum(e["input_tokens"] for e in events), 1508817)
        self.assertEqual(sum(e["output_tokens"] for e in events), 18463)
        self.assertEqual(sum(e["wait_after_s"] or 0 for e in events), 1778)
        self.assertEqual(events[1]["submit_s"], 8.23)
        self.assertEqual(events[-1]["submit_s"], 2075.31)
        self.assertEqual(events[-1]["finish_s"], 2079.05)
        for i, (event, raw) in enumerate(zip(events, map(json.loads, TRACE.read_text().splitlines()), strict=True)):
            self.assertEqual(event["turn_id"], i)
            self.assertEqual(event["status"], "ok")
            self.assertAlmostEqual(event["finish_s"] - event["submit_s"], raw["api_time_s"])
            if i:
                prev = events[i-1]
                self.assertAlmostEqual(event["submit_s"], prev["finish_s"] + prev["wait_after_s"])
