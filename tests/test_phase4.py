import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path

from benchmarks.phase4_fixture import fixture, PROFILE
from agentic_kv.evaluation.compare import compare
from agentic_kv.evaluation.report import report
from agentic_kv.replay.prepare import Builder
from agentic_kv.replay.server_client import preflight, replay_server
from agentic_kv.simulator.metrics import simulate
from agentic_kv.trace.loader import write_rows


class Phase4(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root/"input"
        self.profile = self.root/"profile"
        self.profile.write_text(json.dumps(PROFILE))
        self.run_dir = self.root/"run"
        self.remote = self.run_dir/"server.json"
        self.cpu = self.run_dir/"sim.json"
        build = Builder(1).build
        self.rows = [build(dict(session_id="a", turn_id=i, block_size=4,
                                hash_ids=list(range(2+i)), hash_id_scope="local", tail_tokens=0,
                                input_tokens=8+4*i, output_tokens=1, arrival_s=0, api_time_s=1,
                                wait_after_s=None if i else 0)) for i in range(2)]
        write_rows(self.source, self.rows)

    def start(self, s):
        s.info["page_size"] = 4
        preflight(s.url, self.source, self.run_dir, self.profile, True)
        simulate(self.source, self.run_dir/"cpu.json", self.cpu)

    def replay(self, cold="fresh"):
        return asyncio.run(replay_server(self.run_dir/"manifest.json", self.remote, cold))

    def test_compare(self):
        with fixture() as s:
            self.start(s)
            self.assertTrue(self.replay())
            self.assertEqual(s.flushes, 0)
            self.assertEqual(s.calls[0]["input_ids"], self.rows[0]["input_ids"])
        cpu = json.loads(self.cpu.read_text())
        http = json.loads(self.remote.read_text())
        self.assertEqual(compare(cpu, http)["exact"], 2)
        event = http["events"][1]
        event["cached_tokens"] = 4
        diff = compare(cpu, http)
        self.assertEqual([diff[k] for k in ("cpu_rate", "server_rate", "delta_pp", "mae", "max_abs")],
                         [0.4, 0.2, 20, 2, 4])
        self.assertEqual(diff["first_difference"]["turn_id"], 1)
        write_rows(self.remote, [http])
        self.assertTrue(report(self.cpu, self.remote, self.root/"report.md"))
        self.assertIn("首个分歧", (self.root/"report.md").read_text())
        for field, value in (("cached_tokens", None), ("cached_tokens", 13), ("prompt_tokens", 11),
                             ("sent_digest", "tampered"), ("wait_after_s", 42), ("completion_tokens", 0)):
            old = event[field]
            event[field] = value
            self.assertFalse(compare(cpu, http)["comparable"])
            event[field] = old
        for events in (http["events"][:1], http["events"][::-1], http["events"]+[event]):
            self.assertFalse(compare(cpu, dict(http, events=events))["comparable"])
        http["config"]["capacity_tokens"] = 64
        write_rows(self.remote, [http])
        self.assertFalse(report(self.cpu, self.remote, self.root/"report.md"))

    def test_cancellation_and_cold_check(self):
        self.rows[1]["wait_after_s"] = 0
        self.rows.append(dict(self.rows[1], turn_id=2, wait_after_s=None))
        write_rows(self.source, self.rows)
        with fixture() as s:
            self.start(s)
            self.assertTrue(self.replay())
        cpu = json.loads(self.cpu.read_text())
        http = json.loads(self.remote.read_text())
        cpu["events"][1]["cached_tokens"] = 4
        http["events"][2]["cached_tokens"] = 4
        diff = compare(cpu, http)
        self.assertEqual(diff["delta_pp"], 0)
        self.assertEqual(diff["exact"], 1)
        self.assertGreater(diff["mae"], 0)
        http["events"][0]["cached_tokens"] = 4
        self.assertFalse(compare(cpu, http)["comparable"])

    def test_flush_and_drift(self):
        with fixture() as s:
            self.start(s)
            s.flush_status = 400
            with self.assertRaisesRegex(ValueError, "400"):
                self.replay("flush")
            s.info["page_size"] = 8
            with self.assertRaisesRegex(ValueError, "drift"):
                self.replay("flush")
            self.assertEqual(s.calls, [])
            self.assertEqual(s.flushes, 1)

    def test_timeout_no_retry(self):
        with fixture() as s:
            self.profile.write_text(json.dumps(dict(PROFILE, timeout_s=0.15)))
            self.start(s)
            s.delay = 0.4
            self.assertFalse(self.replay())
            self.assertEqual(len(s.calls), 1)
            self.assertEqual([e["status"] for e in json.loads(self.remote.read_text())["events"]],
                             ["failed", "skipped"])

    def test_missing_metrics_concurrency(self):
        self.rows[1].update(session_id="b", turn_id=0)
        self.rows[0]["wait_after_s"] = None
        write_rows(self.source, self.rows)
        with fixture() as s:
            s.metrics_status = 404
            s.barrier = threading.Barrier(2)
            self.start(s)
            self.assertTrue(self.replay("flush"))
            self.assertGreaterEqual(json.loads(self.remote.read_text())["metrics_errors"], 2)

    def test_bad_response(self):
        with fixture() as s:
            self.start(s)
            s.override["cached_tokens"] = None
            self.assertFalse(self.replay())
            self.assertEqual(len(s.calls), 1)

    def test_input_and_mode_guards(self):
        with fixture() as s:
            with self.assertRaisesRegex(ValueError, "fixture"):
                preflight(s.url, self.source, self.run_dir, self.profile)
            self.profile.write_text(json.dumps(dict(PROFILE, special_ids=self.rows[0]["input_ids"][:1])))
            with self.assertRaisesRegex(ValueError, "special token"):
                self.start(s)
