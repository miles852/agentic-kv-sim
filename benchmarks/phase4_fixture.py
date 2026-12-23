"""Loopback-only protocol fixture. No model, generation, eviction or server-side timing."""
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agentic_kv.trace.loader import write_rows

PROFILE = dict(model_path="fixture", revision="fixture-v1", vocab_size=20000,
               special_ids=[], context_length=81920, timeout_s=10, metrics_interval_s=0.2)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, obj, code=200):
        raw = (obj if isinstance(obj, str) else json.dumps(obj)).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        s = self.server
        if self.path == "/server_info":
            self.reply(s.info)
        elif self.path == "/metrics":
            self.reply('sglang:cache_hit_rate{model="fixture"} 0.5\n'
                       'sglang:max_total_num_tokens 131072\n', s.metrics_status)
        else:
            self.reply({}, 404)

    def do_POST(self):
        s = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/flush_cache":
            s.flushes += 1
            if s.flush_status == 200:
                s.prefixes.clear()
            return self.reply("flush", s.flush_status)
        if self.path != "/generate":
            return self.reply({}, 404)
        s.calls.append(body)
        if s.barrier:
            s.barrier.wait(timeout=3)
        time.sleep(s.delay)
        ids = body["input_ids"]
        page = s.info["page_size"]
        node = s.prefixes
        hits = 0
        for i in range(page, len(ids)+1, page):
            key = tuple(ids[i-page:i])
            if key in node and i < len(ids):
                hits += page
            node = node.setdefault(key, {})
        meta = dict(prompt_tokens=len(ids), completion_tokens=body["sampling_params"]["max_new_tokens"],
                    cached_tokens=hits, finish_reason={"type": "length"})
        meta.update(s.override)
        self.reply(dict(meta_info=meta))


@contextmanager
def fixture():
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as s:
        s.url = f"http://127.0.0.1:{s.server_port}"
        s.info = dict(model_path="fixture", revision="fixture-v1", version="fixture",
                      context_length=81920, dp_size=1, tp_size=1, page_size=64, fixture=True,
                      disable_radix_cache=False, radix_eviction_policy="lru",
                      internal_states=[{"memory_usage": {"token_capacity": 131072}}])
        s.calls, s.prefixes, s.override = [], {}, {}
        s.flushes = s.delay = 0
        s.barrier = None
        s.metrics_status = s.flush_status = 200
        thread = threading.Thread(target=s.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield s
        finally:
            s.shutdown()
            thread.join()


def demo(root):
    root.mkdir(parents=True, exist_ok=False)
    profile = root / "profile.json"
    profile.write_text(json.dumps(PROFILE))
    source = root / "quick.jsonl"
    with open("results/requests.jsonl") as stream:
        write_rows(source, (dict(r, wait_after_s=0 if r["wait_after_s"] is not None else None)
                            for r in map(json.loads, stream)))
    run = root / "run"

    def cli(*args):
        env = {k: v for k, v in os.environ.items() if k not in ("SGLANG_API_KEY", "SGLANG_ADMIN_KEY")}
        subprocess.run([sys.executable, "-m", "agentic_kv", *args], env=env, check=True)

    with fixture() as s:
        cli("preflight", "--server", s.url, "--fixture", "--requests", source,
            "--profile", profile, "--run-dir", run)
        cli("simulate", "--requests", source, "--config", run/"cpu.json", "--output", run/"sim.json")
        cli("replay", "--backend", "sglang", "--manifest", run/"manifest.json",
            "--cold-start", "flush", "--output", run/"server.json")
        cli("compare", "--simulation", run/"sim.json", "--server", run/"server.json",
            "--output", run/"report.md")
        assert len(s.calls) == 33 and s.flushes == 1
        diff = json.loads((run/"diff.json").read_text())
        assert diff["exact"] == 33 and diff["input_tokens"] == 1508817 and diff["kind"] == "fixture"


if __name__ == "__main__":
    demo(Path(sys.argv[1]))
