"""SGLang native HTTP API. No redirects, automatic retries or implicit cache resets."""
import asyncio
import hashlib
import http.client
import json
import math
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from .clock import RealClock
from .engine import ReplayEngine
from .interfaces import RequestResult
from .prepare import digest, parse_request
from ..trace.loader import load_sessions, write_rows


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Client:
    def __init__(self, url, timeout, fixture=False):
        self.fixture = fixture
        self.url = urlsplit(url)
        require(self.url.scheme in ("http", "https") and self.url.hostname
                and not self.url.username and not self.url.password
                and self.url.path in ("", "/") and not self.url.query and not self.url.fragment,
                "expected HTTP(S) origin without credentials")
        self.timeout = timeout

    def call(self, endpoint, payload=None):
        cls = http.client.HTTPSConnection if self.url.scheme == "https" else http.client.HTTPConnection
        headers = {"Content-Type": "application/json"}
        key = os.environ.get("SGLANG_ADMIN_KEY" if endpoint == "/flush_cache" else "SGLANG_API_KEY")
        if key and not self.fixture:
            headers["Authorization"] = "Bearer " + key
        conn = cls(self.url.hostname, self.url.port, timeout=self.timeout)
        try:
            body = None if payload is None else json.dumps(payload, separators=(",", ":"))
            conn.request("GET" if body is None else "POST", endpoint, body, headers)
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError(f"{endpoint} HTTP {response.status}")
            raw = response.read().decode()
            if endpoint in ("/metrics", "/flush_cache"):
                return raw
            result = json.loads(raw)
            require(isinstance(result, dict), f"invalid {endpoint} response")
            return result
        except http.client.HTTPException as exc:
            raise ValueError(f"{endpoint} HTTP error: {exc}") from exc
        finally:
            conn.close()


def sample(client):
    snapshot = {"timestamp": time.time(), "gauges": []}
    try:
        for line in client.call("/metrics").splitlines():
            match = re.match(r'^(sglang:(?:cache_hit_rate|max_total_num_tokens|token_usage))(\{.*\})?\s+(\S+)', line)
            if match:
                name, labels, value = match.groups()
                value = float(value)
                if math.isfinite(value):
                    snapshot["gauges"].append(dict(name=name, labels=labels, value=value))
        if not snapshot["gauges"]:
            snapshot["error"] = "no matching metrics"
    except (OSError, ValueError) as exc:
        snapshot["error"] = str(exc)
    return snapshot


def inspect(client, profile, fixture):
    info = client.call("/server_info")
    require((bool(info.get("fixture")) or info.get("version") == "fixture") == fixture, "fixture mode mismatch")
    require(fixture or info.get("load_format") != "dummy", "dummy weights are not a real run")
    require(info.get("model_path") == profile["model_path"], "model mismatch")
    require(profile["revision"] and not profile["revision"].startswith("REPLACE")
            and info.get("revision") == profile["revision"], "pin deployed model revision")
    require(info.get("version") and info.get("dp_size") == 1
            and info.get("disable_radix_cache") is False
            and info.get("radix_eviction_policy") == "lru"
            and not info.get("enable_hierarchical_cache")
            and not info.get("speculative_algorithm")
            and not info.get("allow_auto_truncate"), "unsupported or unknown cache/scheduling settings")
    page = info.get("page_size")
    context = info.get("context_length")
    require(type(context) is int and context == profile["context_length"], "context length mismatch")
    states = info.get("internal_states", [])
    require(isinstance(states, list) and len(states) <= 1, "expected one KV pool")
    state = states[0] if states else {}
    capacity = state.get("max_total_num_tokens") or state.get("memory_usage", {}).get("token_capacity")
    gauges = [g["value"] for g in sample(client)["gauges"]
              if g["name"] == "sglang:max_total_num_tokens"]
    if capacity is None and len(gauges) == 1 and gauges[0].is_integer():
        capacity = int(gauges[0])
    require(type(page) is int and page > 0 and type(capacity) is int and capacity > 0
            and capacity % page == 0 and all(x == capacity for x in gauges),
            "cannot confirm aligned effective capacity")
    fields = ("model_path", "revision", "version", "context_length", "page_size", "dp_size",
              "tp_size", "device", "load_format", "max_running_requests", "chunked_prefill_size", "kv_cache_dtype", "attention_backend",
              "radix_eviction_policy", "disable_radix_cache", "enable_hierarchical_cache")
    return {**{k: info.get(k) for k in fields}, "capacity_tokens": capacity}


def validate_inputs(source, profile, settings):
    groups = load_sessions(source, parse_request)
    banned = set(profile["special_ids"])
    for group in groups.values():
        for r in group:
            require(r.input_ids and r.output_tokens > 0 and
                    len(r.input_ids) + r.output_tokens <= min(settings["context_length"],
                                                           settings["capacity_tokens"]),
                    f"{r.key} invalid length or exceeds context/capacity")
            require(all(t < profile["vocab_size"] and t not in banned for t in r.input_ids),
                    f"{r.key} invalid or special token")
    return groups


def cpu_config(info):
    return dict(policy="lru", page_size=info["page_size"], capacity_tokens=info["capacity_tokens"],
                lookup_rule="recompute_last", writeback="prompt_only")


def preflight(server, source, directory, profile_path, fixture=False):
    profile = json.loads(profile_path.read_text())
    allowed = ("model_path", "revision", "vocab_size", "special_ids", "context_length",
               "timeout_s", "metrics_interval_s")
    profile = {k: profile[k] for k in allowed}
    for k in ("timeout_s", "metrics_interval_s"):
        require(math.isfinite(profile[k]) and profile[k] > 0, f"invalid {k}")
    client = Client(server, profile["timeout_s"], fixture)
    settings = inspect(client, profile, fixture)
    validate_inputs(source, profile, settings)
    require(not directory.exists() or not any(directory.iterdir()), "use an empty run directory")
    manifest = dict(server=server, requests=str(source.resolve()), profile=profile, settings=settings,
                    requests_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                    kind="fixture" if fixture else "sglang", config=cpu_config(settings))
    write_rows(directory / "manifest.json", [manifest])
    write_rows(directory / "cpu.json", [manifest["config"]])


class ServerBackend:
    def __init__(self, client):
        self.client = client
        self.details = {}

    async def execute(self, request):
        payload = dict(input_ids=request.input_ids, stream=False,
                       sampling_params=dict(temperature=0, ignore_eos=True,
                                            max_new_tokens=request.output_tokens))
        sent = digest(payload["input_ids"])
        require(sent == request.input_digest, "outgoing ID mismatch")
        details = self.details[request.key] = dict(sent_digest=sent)
        response = await asyncio.to_thread(self.client.call, "/generate", payload)
        meta = response["meta_info"]
        for name in ("prompt_tokens", "completion_tokens", "cached_tokens", "finish_reason"):
            details[name] = meta.get(name)
        if isinstance(response.get("output_ids"), list):
            details["output_digest"] = digest(response["output_ids"])
        for name, expected in (("prompt_tokens", len(request.input_ids)),
                               ("completion_tokens", request.output_tokens)):
            require(type(meta.get(name)) is int and meta[name] == expected, f"{name} mismatch")
        hits = meta.get("cached_tokens")
        require(type(hits) is int and 0 <= hits <= len(request.input_ids), "invalid cached_tokens")
        reason = meta.get("finish_reason")
        if isinstance(reason, dict):
            reason = reason.get("type")
        require(reason in ("length", "stop"), "unexpected finish_reason")
        return RequestResult(cached_tokens=hits)


def cold_evidence(events):
    # Concurrent sends can reach the scheduler in a different order.
    if not events or any(e.get("status") != "ok" for e in events):
        return False
    first_finish = min(e["finish_s"] for e in events)
    return any(e.get("cached_tokens") == 0 and e["submit_s"] <= first_finish for e in events)


async def replay_server(manifest_path, output, cold):
    m = json.loads(manifest_path.read_text())
    profile = m["profile"]
    source = Path(m["requests"])
    metrics = output.with_name("metrics.jsonl")
    require(cold in ("fresh", "flush"), "explicit --cold-start fresh or flush required")
    require(not output.exists() and not metrics.exists() and output != metrics, "use new output paths")
    require(hashlib.sha256(source.read_bytes()).hexdigest() == m["requests_sha256"], "requests changed")
    require(m["kind"] in ("fixture", "sglang"), "unknown experiment kind")
    client = Client(m["server"], profile["timeout_s"], m["kind"] == "fixture")
    settings = inspect(client, profile, m["kind"] == "fixture")
    require(settings == m["settings"] and cpu_config(settings) == m["config"], "server config drift")
    groups = validate_inputs(source, profile, settings)
    if cold == "flush":
        client.call("/flush_cache", {})
    monitor = Client(m["server"], min(profile["timeout_s"], 3), m["kind"] == "fixture")
    snapshots = [await asyncio.to_thread(sample, monitor)]
    stop = asyncio.Event()

    async def poll():
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), profile["metrics_interval_s"])
            except asyncio.TimeoutError:
                snapshots.append(await asyncio.to_thread(sample, monitor))

    backend = ServerBackend(client)
    task = asyncio.create_task(poll())
    try:
        events = await ReplayEngine().run(groups, backend, RealClock())
    finally:
        stop.set()
        await task
    snapshots.append(await asyncio.to_thread(sample, monitor))
    write_rows(metrics, snapshots)
    for event in events:
        event.update(backend.details.get((event["session_id"], event["turn_id"]), {}))
    complete = cold_evidence(events)
    report = dict(kind=m["kind"], config=m["config"], settings=settings, cold_start=cold,
                  requests_sha256=m["requests_sha256"], complete=complete, events=events,
                  metrics_samples=len(snapshots), metrics_errors=sum("error" in x for x in snapshots))
    write_rows(output, [report])
    return complete
