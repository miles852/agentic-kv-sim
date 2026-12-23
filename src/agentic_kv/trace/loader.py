"""Shared JSONL validation for normalized and prepared sessions."""
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from .converter import number


def load_sessions(path, parse):
    groups, locations = {}, {}
    with Path(path).open(encoding="utf8") as stream:
        for line, raw in enumerate(stream, 1):
            if not raw.strip():
                continue
            location = f"{path}:{line}"
            try:
                row = json.loads(raw)
                if not isinstance(row, dict):
                    raise ValueError("expected object")
                sid, turn = row["session_id"], row["turn_id"]
                location += f" ({sid}, {turn})"
                if not isinstance(sid, str) or not sid.strip():
                    raise ValueError("invalid session_id")
                number(turn, "turn_id", integer=True)
                group = groups.setdefault(sid, [])
                if turn != len(group):
                    raise ValueError(f"expected turn {len(group)}")
                if group and locations[sid][1] is None:
                    raise ValueError(f"nonterminal null wait at {locations[sid][0]}")
                for key in ("arrival_s", "api_time_s"):
                    number(row[key], key)
                for key in ("input_tokens", "output_tokens"):
                    number(row[key], key, integer=True)
                wait = row["wait_after_s"]
                if wait is not None:
                    number(wait, "wait_after_s")
                locations[sid] = location, wait
                group.append(parse(row))
            except (ValueError, KeyError, TypeError, OverflowError) as exc:
                raise ValueError(f"{location}: {exc}") from exc
    if not groups:
        raise ValueError(f"{path}: empty trace")
    for location, wait in locations.values():
        if wait is not None:
            raise ValueError(f"{location}: terminal wait must be null")
    return groups


def write_rows(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile("w", dir=path.parent, encoding="utf8", delete=False)
    try:
        with tmp:
            for row in rows:
                tmp.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
        Path(tmp.name).replace(path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
