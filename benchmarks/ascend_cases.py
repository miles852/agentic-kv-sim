"""Build small controlled diagnostics alongside the unchanged full trace."""
import json
from pathlib import Path

from agentic_kv.replay.prepare import digest
from agentic_kv.trace.loader import write_rows


def cases(directory, source):
    directory.mkdir()
    rows = list(map(json.loads, source.read_text().splitlines()))

    def make(ids, sid, turn, wait=None, arrival=0, output=1, service=0.1):
        return dict(rows[0], session_id=sid, turn_id=turn, input_ids=ids, input_tokens=len(ids),
                    input_digest=digest(ids), output_tokens=output, arrival_s=arrival,
                    api_time_s=service, wait_after_s=wait, shared_blocks=None,
                    extra_prefix_tokens=None, algorithm=rows[0]["algorithm"])

    def branch(index, length):
        # Cycle valid IDs, separating branches at the first token.
        return [256 + (index * 1009 + i) % 16000 for i in range(length)]

    for length in (63, 64, 65, 127, 128, 129):
        ids = branch(0, length)
        write_rows(directory / f"boundary-{length}.jsonl",
                   [make(ids, "boundary", 0, 0), make(ids, "boundary", 1)])

    for name, size in (("control", 4096), ("pressure", 36001)):
        seq = [0, 1, 2, 0, 3, 1]
        write_rows(directory / f"{name}.jsonl",
                   [make(branch(i, size), "lru", j, 0 if j < len(seq)-1 else None)
                    for j, i in enumerate(seq)])

    prefix = branch(0, 4096)
    for name, wait in (("serial", 0), ("overlap", 0)):
        # Warm the shared prefix in A0. For overlap B starts after a delay.
        warm = make(prefix + [1111], "A", 0, wait, service=0.1)
        a = make(prefix + branch(1, 128), "A", 1, None, output=256, service=5)
        if name == "serial":
            a["wait_after_s"] = 0
            b = make(prefix + branch(2, 128), "A", 2)
        else:
            b = make(prefix + branch(2, 128), "B", 0, arrival=1)
        write_rows(directory / f"{name}.jsonl", [warm, a, b])

    write_rows(directory / "quick.jsonl",
               (dict(row, wait_after_s=0 if row["wait_after_s"] is not None else None,
                     output_tokens=1) for row in rows))


if __name__ == "__main__":
    cases(Path("cases"), Path("results/requests.jsonl"))
