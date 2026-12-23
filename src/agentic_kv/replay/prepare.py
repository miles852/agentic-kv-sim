import hashlib
import json
import struct

from ..trace.converter import number
from ..trace.loader import load_sessions, write_rows
from .interfaces import PreparedRequest

VERSION = "shake256-u14-v1"
LOW = 256
HIGH = LOW + 2**14


def digest(ids):
    return hashlib.sha256(json.dumps(ids, separators=(",", ":")).encode()).hexdigest()


def parse_request(row):
    ids = row["input_ids"]
    if (row["input_source"] != "synthetic_ids" or row["algorithm"] != VERSION
            or row["id_range"] != [LOW, HIGH]):
        raise ValueError("unsupported input encoding")
    if not isinstance(ids, list) or len(ids) != row["input_tokens"]:
        raise ValueError("input length mismatch")
    if any(type(t) is not int or not LOW <= t < HIGH for t in ids):
        raise ValueError("invalid token ID")
    if digest(ids) != row["input_digest"]:
        raise ValueError("input digest mismatch")
    return PreparedRequest(row["session_id"], row["turn_id"], tuple(ids),
                           row["input_digest"], row["input_source"], row["output_tokens"],
                           row["arrival_s"], row["api_time_s"], row["wait_after_s"])


def tokens(key, count):
    data = json.dumps(key, separators=(",", ":")).encode()
    raw = hashlib.shake_256(data).digest(2 * count)
    return tuple(LOW + (x % (HIGH - LOW)) for x, in struct.iter_unpack(">H", raw))


def common_prefix(a, b):
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


class Builder:
    def __init__(self, seed):
        self.seed = seed
        self.blocks = {}
        self.owners = {}
        self.previous = {}

    def build(self, row):
        sid, turn = row["session_id"], row["turn_id"]
        size = number(row["block_size"], "block_size", integer=True)
        hashes, count = row["hash_ids"], row["input_tokens"]
        if (row["hash_id_scope"] != "local" or not size or not isinstance(hashes, list)
                or any(type(h) is not int for h in hashes)
                or divmod(count, size) != (len(hashes), row["tail_tokens"])):
            raise ValueError("invalid local block layout")
        prev_size, prev_hashes, prev_ids = self.previous.get(sid, (size, [], []))
        if size != prev_size:
            raise ValueError("block size changed")
        ids = []
        for h in hashes:
            key = (sid, h)
            if key not in self.blocks:
                block = tokens((VERSION, self.seed, "block", sid, h), size)
                if self.owners.setdefault(block, key) != key:
                    raise ValueError("block collision, change seed")
                self.blocks[key] = block
            ids.extend(self.blocks[key])
        ids.extend(tokens((VERSION, self.seed, "tail", sid, turn), count % size))
        shared = common_prefix(prev_hashes, hashes)
        overlap = common_prefix(prev_ids, ids)
        if overlap // size != shared:
            raise ValueError("full block prefix mismatch")
        self.previous[sid] = size, hashes, ids
        meta = {k: row[k] for k in ("session_id", "turn_id", "input_tokens",
                "output_tokens", "arrival_s", "api_time_s", "wait_after_s", "block_size")}
        return dict(meta, input_source="synthetic_ids", algorithm=VERSION, seed=self.seed,
                    id_range=[LOW, HIGH], shared_blocks=shared, extra_prefix_tokens=overlap % size,
                    input_digest=digest(ids), input_ids=ids)


def prepare(source, output, seed=0, mode="synthetic_ids"):
    if mode != "synthetic_ids":
        raise ValueError("recorded_history requires messages and a configured tokenizer")
    sessions = load_sessions(source, Builder(seed).build)
    write_rows(output, (r for group in sessions.values() for r in group))
    return len(sessions), sum(map(len, sessions.values()))
