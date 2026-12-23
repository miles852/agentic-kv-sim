from collections import Counter

from ..replay.server_client import cold_evidence, cpu_config


def compare(cpu, server):
    errors = []
    kind = server.get("kind")
    if kind not in ("fixture", "sglang"):
        errors.append("unknown source")
    if not cpu["summary"].get("complete") or not server.get("complete"):
        errors.append("incomplete run")
    if ("cold_start" not in cpu["assumptions"] or server.get("cold_start") not in ("fresh", "flush")
            or not cold_evidence(server["events"])):
        errors.append("cold start not confirmed")
    if not cpu.get("requests_sha256") or cpu["requests_sha256"] != server.get("requests_sha256"):
        errors.append("request file mismatch")
    settings = server["settings"]
    if (server.get("kind") == "sglang" and settings.get("version") == "fixture"):
        errors.append("fixture source mismatch")
    if (cpu["config"] != server["config"] or server["config"] != cpu_config(settings)
            or settings.get("radix_eviction_policy") != "lru" or settings.get("disable_radix_cache") is not False
            or settings.get("dp_size") != 1 or settings.get("enable_hierarchical_cache")):
        errors.append("configuration mismatch")

    def index(events, side):
        result, turns = {}, Counter()
        for e in events:
            sid, turn = e["session_id"], e["turn_id"]
            key = sid, turn
            if key in result or type(turn) is not int or turn != turns[sid]:
                errors.append(f"{side} duplicate or unordered {key}")
            turns[sid] += 1
            if e.get("status") != "ok":
                errors.append(f"{side} failed or skipped {key}")
            result[key] = e
        return result

    a, b = index(cpu["events"], "cpu"), index(server["events"], "server")
    if not a or a.keys() != b.keys():
        errors.append("request scope mismatch")
    rows = []
    for key, x in a.items():
        if key not in b:
            continue
        y = b[key]
        fields = ("input_digest", "input_tokens", "output_tokens", "wait_after_s", "arrival_s", "offset_s")
        if (any(k not in x or k not in y or x[k] != y[k] for k in fields)
                or not x.get("input_digest") or x.get("input_digest") != y.get("sent_digest")):
            errors.append(f"input or timing policy mismatch {key}")
        n = x["input_tokens"]
        p, q = x.get("cached_tokens"), y.get("cached_tokens")
        if (any(type(t) is not int for t in (p, q, n, y.get("prompt_tokens"), y.get("completion_tokens")))
                or not 0 <= p <= n or not 0 <= q <= n or y["prompt_tokens"] != n
                or y["completion_tokens"] != x["output_tokens"]):
            errors.append(f"invalid counts {key}")
            continue
        rows.append(dict(session_id=key[0], turn_id=key[1], input_tokens=n,
                         cpu=p, server=q, delta=p-q))
    total = sum(r["input_tokens"] for r in rows)
    if not total:
        errors.append("zero denominator")
    result = dict(kind=kind, comparable=not errors, errors=errors, rows=rows,
                  metrics_errors=server.get("metrics_errors"), config=cpu["config"],
                  requests_sha256=cpu["requests_sha256"])
    if errors:
        return result
    hits, actual = (sum(r[key] for r in rows) for key in ("cpu", "server"))
    absolute = [abs(r["delta"]) for r in rows]
    first = next((i for i, d in enumerate(absolute) if d), None)
    result.update(requests=len(rows), input_tokens=total, cpu_cached=hits, server_cached=actual,
                  cpu_rate=hits/total, server_rate=actual/total, delta_pp=100*(hits-actual)/total,
                  mae=sum(absolute)/len(rows), max_abs=max(absolute), exact=absolute.count(0),
                  exact_rate=absolute.count(0)/len(rows), first_difference=None if first is None else rows[first],
                  neighborhood=[] if first is None else [
                      r for r in rows if r["session_id"] == rows[first]["session_id"]
                      and abs(r["turn_id"] - rows[first]["turn_id"]) <= 2])
    return result
