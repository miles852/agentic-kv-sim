"""Convert local-hash Weka sessions, one complete session per input line."""
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def number(value, name, *, integer=False):
    valid = type(value) is int or (
        not integer and type(value) is float and math.isfinite(value)
    )
    if not valid or value < 0:
        raise ValueError(f"expected nonnegative {name}")
    return value


def normalize(session):
    if not isinstance(session, dict):
        raise ValueError("expected a session object")
    sid = session["id"]
    if not isinstance(sid, str) or not sid.strip():
        raise ValueError("invalid id")
    size = number(session["block_size"], "block_size", integer=True)
    if not size or session["hash_id_scope"] != "local":
        raise ValueError("expected positive block_size and local hash scope")
    requests = session["requests"]
    if not isinstance(requests, list) or not requests:
        raise ValueError("expected nonempty requests")

    previous = None
    for i, req in enumerate(requests):
        if not isinstance(req, dict):
            raise ValueError(f"invalid request {i}")
        arrival = number(req["t"], "t")
        duration = number(req["api_time"], "api_time")
        count = number(req["in"], "in", integer=True)
        output = number(req["out"], "out", integer=True)
        blocks = req["hash_ids"]
        if (not isinstance(blocks, list) or len(blocks) != count // size
                or any(type(h) is not int for h in blocks)):
            raise ValueError(f"turn {i}: hash_ids must cover exactly the full blocks")
        think = req.get("think_time")
        if think is not None:
            number(think, "think_time")
        if previous is not None:
            if arrival < previous["arrival_s"]:
                raise ValueError(f"turn {i}: decreasing timestamp")
            gap = arrival - previous["arrival_s"] - previous["api_time_s"]
            if think is None and gap < 0:
                raise ValueError(f"turn {i}: negative inferred wait")
            previous.update(
                wait_after_s=think if think is not None else gap,
                wait_source="next.think_time" if think is not None else "inferred",
                timing_residual_s=gap - think if think is not None else None,
            )
            yield previous
        previous = dict(
            session_id=sid, turn_id=i, arrival_s=arrival, api_time_s=duration,
            think_time_s=think, wait_after_s=None, wait_source="terminal",
            timing_residual_s=None, input_tokens=count, output_tokens=output,
            block_size=size, hash_id_scope="local", hash_ids=blocks,
            tail_tokens=count % size,
        )
        for key in ("model", "type", "stop", "input_types", "output_types",
                    "messages", "assistant", "assistant_reply"):
            if key in req:
                previous[key] = req[key]
    yield previous


def convert(source: Path, output: Path):
    files = sorted(source.rglob("*.jsonl")) if source.is_dir() else [source]
    if not files or any(p.resolve() == output.resolve() for p in files):
        raise ValueError("expected input JSONL files separate from output")
    output.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    turns = 0
    tmp = NamedTemporaryFile("w", dir=output.parent, encoding="utf8", delete=False)
    try:
        with tmp:
            for path in files:
                with path.open(encoding="utf8") as stream:
                    for line_no, line in enumerate(stream, 1):
                        if not line.strip():
                            continue
                        try:
                            for row in normalize(json.loads(line)):
                                sid = row["session_id"]
                                if row["turn_id"] == 0:
                                    if sid in seen:
                                        raise ValueError(f"duplicate session {sid}")
                                    seen.add(sid)
                                tmp.write(json.dumps(row, ensure_ascii=False,
                                                     allow_nan=False, separators=(",", ":")) + "\n")
                                turns += 1
                        except (KeyError, ValueError) as exc:
                            raise ValueError(f"{path}:{line_no}: {exc}") from exc
            if not turns:
                raise ValueError("no requests")
        os.replace(tmp.name, output)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return len(seen), turns
