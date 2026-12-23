import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from agentic_kv.trace.converter import convert, normalize

DATA = Path(__file__).resolve().parents[1] / "data"
RAW = DATA / "raw/agentx_weka/trace_0002.jsonl"


class ConverterTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "raw.jsonl"
        self.result = Path(tmp.name) / "result.jsonl"
        self.session = json.loads(RAW.read_bytes())

    def test_real_roundtrip(self):
        self.assertEqual(hashlib.sha256(RAW.read_bytes()).hexdigest(),
                         "166def3908fcb9baf7b80d41e560a8f693253924c9284da07a010c30345154e3")
        self.assertEqual(convert(RAW, self.result), (1, 33))
        self.assertEqual(self.result.read_bytes(), (DATA / "processed/agentic.jsonl").read_bytes())
        rows = list(map(json.loads, self.result.read_text().splitlines()))
        raw = self.session["requests"]
        for i, (req, row) in enumerate(zip(raw, rows, strict=True)):
            self.assertEqual((row["session_id"], row["turn_id"]), ("trace_0002", i))
            for key, name in {"in": "input_tokens", "out": "output_tokens",
                              "t": "arrival_s", "api_time": "api_time_s",
                              "think_time": "think_time_s"}.items():
                self.assertEqual(req[key], row[name])
            for key in ("hash_ids", "stop", "model", "type", "input_types", "output_types"):
                self.assertEqual(req[key], row[key])
            self.assertEqual(len(row["hash_ids"]) * 64 + row["tail_tokens"], req["in"])
            if i + 1 < len(raw):
                self.assertEqual(row["wait_after_s"], raw[i+1]["think_time"])
                self.assertAlmostEqual(req["t"] + req["api_time"] + row["wait_after_s"],
                                       raw[i+1]["t"], delta=1)
        self.assertIsNone(rows[-1]["wait_after_s"])
        self.assertEqual(sum(r["wait_after_s"] for r in rows[:-1]), 1778)

    def test_two_sessions(self):
        self.source.write_bytes(RAW.read_bytes() + json.dumps(dict(self.session, id="other")).encode())
        self.assertEqual(convert(self.source, self.result), (2, 66))
        first = self.result.read_bytes()
        convert(self.source, self.result)
        self.assertEqual(first, self.result.read_bytes())

    def test_optional_history_and_inferred_gap(self):
        req = self.session["requests"]
        req[0]["assistant_reply"] = "记录回复"
        del req[1]["think_time"]
        row = next(normalize(self.session))
        self.assertEqual(row["assistant_reply"], "记录回复")
        self.assertEqual(row["wait_source"], "inferred")
        self.assertAlmostEqual(row["wait_after_s"], 3.77)
        req[1]["t"] = 1
        with self.assertRaisesRegex(ValueError, "negative inferred"):
            list(normalize(self.session))

    def test_reject_invalid(self):
        for patch in ({"t": 0}, {"hash_ids": []}, {"in": -1}, {"think_time": -1},
                      {"api_time": float("nan")}, {"out": True}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                session = json.loads(RAW.read_bytes())
                session["requests"][2].update(patch)
                list(normalize(session))

    def test_atomic_failure(self):
        self.result.write_text("unchanged")
        for extra in (RAW.read_bytes(), b"{", b"{}"):
            with self.subTest(extra=extra[:10]), self.assertRaisesRegex(ValueError, "raw.jsonl:2"):
                self.source.write_bytes(RAW.read_bytes() + extra)
                convert(self.source, self.result)
            self.assertEqual(self.result.read_text(), "unchanged")
