"""Run against a dedicated, experiment-owned server. Flush before each case."""
import argparse
import asyncio
import json
from pathlib import Path

from agentic_kv.evaluation.report import report
from agentic_kv.replay.server_client import preflight, replay_server
from agentic_kv.simulator.metrics import simulate


def execute(name, server, profile):
    source = Path("results/requests.jsonl") if name.startswith("full-") else Path("cases") / f"{name}.jsonl"
    folder = Path("runs") / name
    preflight(server, source, folder, profile)
    simulate(source, folder/"cpu.json", folder/"sim.json")
    ok = asyncio.run(replay_server(folder/"manifest.json", folder/"server.json", "flush"))
    valid = report(folder/"sim.json", folder/"server.json", folder/"report.md")
    data = json.loads((folder/"diff.json").read_text())
    print(name, data.get("exact"), data.get("requests"), data.get("delta_pp"), data["errors"][:2], flush=True)
    if not ok or not valid:
        raise RuntimeError(f"incomplete or incomparable case {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dedicated-server", required=True)
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("cases", nargs="+")
    args = parser.parse_args()
    for case in args.cases:
        execute(case, args.dedicated_server, args.profile)
