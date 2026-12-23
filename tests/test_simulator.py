import asyncio
import json
import random
import tempfile
import unittest
from pathlib import Path

from agentic_kv.replay.mock import MockBackend
from agentic_kv.replay.prepare import parse_request, prepare
from agentic_kv.trace.loader import load_sessions
from agentic_kv.replay.clock import VirtualClock
from agentic_kv.replay.engine import ReplayEngine
from agentic_kv.replay.interfaces import PreparedRequest
from agentic_kv.simulator.backend import CPUSimulatorBackend
from agentic_kv.simulator.cache import Cache, Config
from agentic_kv.simulator.metrics import simulate

ROOT = Path(__file__).resolve().parents[1]


def req(pattern, sid="S", duration=1, output=0):
    ids = tuple(ord(c) for c in pattern for _ in range(4)) if isinstance(pattern, str) else pattern
    return PreparedRequest(sid, 0, ids, "fixture", "test", output, 0, duration, None)


def run(cache, pattern):
    with cache.request(req(pattern), {}) as hits:
        return hits


class CacheTests(unittest.TestCase):
    def test_lru(self):
        cache = Cache(Config(4, 12, "full_prefix"))
        self.assertEqual([run(cache, key) for key in ("AB", "AC", "AB", "AD")], [0, 4, 8, 4])
        self.assertEqual(cache.evictions[0]["freed_pages"], 1)
        self.assertEqual(run(cache, "AB"), 8)
        self.assertEqual(run(cache, "AD"), 8)
        self.assertEqual(run(cache, "AC"), 4)

    def test_boundaries(self):
        cache = Cache(Config(4, 32))
        with cache.request(req((1, 2, 3)), {}) as hits:
            self.assertEqual((hits, cache.used), (0, 1))
        self.assertEqual(cache.used, 0)
        run(cache, "AB")
        stats = {}
        with cache.request(req("AB"), stats) as hits:
            self.assertEqual((stats["raw_matched_tokens"], hits), (8, 4))
        self.assertEqual(run(cache, req("AB").input_ids + (1,)), 8)
        self.assertEqual(run(cache, "DB"), 0)

    def test_whole_leaf_and_parent(self):
        cache = Cache(Config(4, 12, "full_prefix"))
        run(cache, "ABC")
        run(cache, "D")
        self.assertEqual(cache.evictions[0]["freed_pages"], 3)
        run(cache, "DE")
        run(cache, "XYZ")
        self.assertEqual(len(cache.evictions[-1]["leaves"]), 2)

    def test_split_locked_edge_and_rollback(self):
        cache = Cache(Config(4, 12, "full_prefix"))
        run(cache, "AB")
        with cache.request(req("AB"), {}):
            with cache.request(req("AC"), {}):
                a = cache.tree.root.children[(65,) * 4]
                self.assertEqual(a.refs, 2)
                self.assertEqual(cache.used, 3)
                with self.assertRaisesRegex(RuntimeError, "capacity_blocked"):
                    run(cache, "D")
            self.assertEqual(a.refs, 1)
            run(cache, "D")
            self.assertEqual(cache.locked, 2)
        self.assertEqual((cache.locked, a.refs), (0, 0))
        with self.assertRaisesRegex(ValueError, "requires 4"):
            run(cache, "ABCD")
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            with cache.request(req("AB", output=4), {}):
                raise RuntimeError("cancel")
        self.assertEqual((cache.private, cache.locked), (0, 0))

    def test_invalid_config(self):
        for args in [(0, 4), (4, 0), (4, 7), (4, 8, "unknown")]:
            with self.assertRaises(ValueError):
                Config(*args)

    def test_naive_oracle(self):
        rng = random.Random(99)
        history = []
        cache = Cache(Config(4, 10000))
        for _ in range(100):
            ids = req("".join(rng.choices("ABC", k=rng.randint(1, 7)))).input_ids
            ids += (42,) * rng.randrange(4)
            length = (len(ids) - 1) // 4 * 4
            while length and not any(h[:length] == ids[:length] for h in history):
                length -= 4
            self.assertEqual(run(cache, ids), length)
            history.append(ids)
        self.assertFalse(cache.evictions)


class BackendTests(unittest.TestCase):
    def overlap(self, capacity):
        clock = VirtualClock()
        backend = CPUSimulatorBackend(clock, Config(4, capacity, "full_prefix"))
        sessions = {sid: [req("AB", sid, i)] for i, sid in enumerate("XY", 1)}
        events = asyncio.run(ReplayEngine().run(sessions, backend, clock))
        self.assertEqual((backend.cache.private, backend.cache.locked), (0, 0))
        self.assertEqual(backend.cache.resident, 2)
        return events

    def test_duplicate_cold_writeback(self):
        self.assertEqual([x["cached_tokens"] for x in self.overlap(16)], [0, 0])

    def test_pressure_does_not_hang(self):
        events = self.overlap(8)
        self.assertEqual(events[0]["status"], "ok")
        self.assertIn("capacity_blocked", events[1]["error"])

    def test_real_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "sim.json"
            source = Path(tmp) / "requests.jsonl"
            prepare(ROOT / "data/processed/agentic.jsonl", source)
            summary = simulate(source, ROOT / "configs/phase3.json", output)
            report = json.loads(output.read_bytes())
            self.assertEqual((summary["succeeded"], summary["input_tokens"], summary["virtual_s"]),
                             (33, 1508817, 2079.05))
            self.assertTrue(summary["complete"])
            self.assertEqual(summary["evicted_pages"], 0)
            # Independent full-history prefix oracle on original local block IDs.
            seen = {}
            raw = (ROOT / "data/processed/agentic.jsonl").read_text().splitlines()
            clock = VirtualClock()
            sessions = load_sessions(source, parse_request)
            mock = asyncio.run(ReplayEngine().run(sessions, MockBackend(clock), clock))
            for row, event, reference in zip(map(json.loads, raw), report["events"],
                                             mock, strict=True):
                for field in ("input_digest", "turn_id", "session_id", "submit_s", "finish_s"):
                    self.assertEqual(event[field], reference[field])
                node = seen
                hits = 0
                for h in row["hash_ids"]:
                    if h in node:
                        hits += 64
                    node = node.setdefault(h, {})
                expected = min(hits, (row["input_tokens"] - 1) // 64 * 64)
                self.assertEqual(event["cached_tokens"], expected)
