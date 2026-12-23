import asyncio
import hashlib
import json
from dataclasses import asdict

from ..replay.clock import VirtualClock
from ..replay.engine import ReplayEngine
from ..replay.prepare import parse_request
from ..trace.loader import load_sessions, write_rows
from .backend import CPUSimulatorBackend
from .cache import Config


def simulate(source, config_path, output):
    if config_path.resolve() == output.resolve():
        raise ValueError("config and output must differ")
    try:
        config = Config(**json.loads(config_path.read_text(encoding="utf8")))
    except TypeError as exc:
        raise ValueError(f"invalid config: {exc}") from exc
    sessions = load_sessions(source, parse_request)
    clock = VirtualClock()
    backend = CPUSimulatorBackend(clock, config)
    events = asyncio.run(ReplayEngine().run(sessions, backend, clock))
    cache = backend.cache
    cache.check()
    assert not cache.private and not cache.locked
    for event in events:
        event.update(backend.stats.get((event["session_id"], event["turn_id"]), {}))
    ok = [e for e in events if e["status"] == "ok"]
    inputs = sum(e["input_tokens"] for e in ok)
    hits = sum(e["cached_tokens"] for e in ok)
    summary = dict(complete=len(ok) == len(events), sessions=len(sessions),
                   requests=len(events), succeeded=len(ok),
                   failed=sum(e["status"] == "failed" for e in events),
                   skipped=sum(e["status"] == "skipped" for e in events),
                   input_tokens=inputs, cached_tokens=hits,
                   hit_rate=hits / inputs if inputs else None,
                   eviction_calls=len(cache.evictions),
                   evicted_leaves=sum(len(e["leaves"]) for e in cache.evictions),
                   evicted_pages=sum(e["freed_pages"] for e in cache.evictions),
                   total_pages=cache.limit, peak_pages=cache.peak, final_pages=cache.used,
                   peak_utilization=cache.peak / cache.limit,
                   final_utilization=cache.used / cache.limit, virtual_s=clock.now / 1e6)
    report = dict(implementation="cpu_reference_v1", config=asdict(config),
                  requests_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                  assumptions=["cold_start", "recorded_api_time", "reserve_input_and_target_output",
                               "publish_on_completion", "fail_on_capacity_blocked"],
                  summary=summary, events=events, evictions=cache.evictions)
    write_rows(output, [report])
    return summary
