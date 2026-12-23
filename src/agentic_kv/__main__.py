import argparse
import asyncio
from collections import Counter
from pathlib import Path

from .evaluation.report import report
from .replay.server_client import preflight, replay_server
from .replay.clock import VirtualClock
from .replay.engine import ReplayEngine
from .replay.mock import MockBackend
from .replay.prepare import parse_request, prepare
from .simulator.metrics import simulate
from .trace.converter import convert
from .trace.loader import load_sessions, write_rows


def main():
    parser = argparse.ArgumentParser(prog="python -m agentic_kv")
    commands = parser.add_subparsers(dest="command", required=True)
    probe = commands.add_parser("preflight")
    probe.add_argument("--server", required=True)
    for field in ("requests", "run-dir", "profile"):
        probe.add_argument("--" + field, type=Path, required=True)
    probe.add_argument("--fixture", action="store_true")
    comparison = commands.add_parser("compare")
    for field in ("simulation", "server", "output"):
        comparison.add_argument("--" + field, type=Path, required=True)
    for name, source in (("convert", "input"), ("prepare", "trace"), ("replay", "requests"),
                         ("simulate", "requests")):
        command = commands.add_parser(name)
        if name == "replay":
            inputs = command.add_mutually_exclusive_group(required=True)
            inputs.add_argument("--requests", dest="source", type=Path)
            inputs.add_argument("--manifest", type=Path)
            command.add_argument("--cold-start", choices=["fresh", "flush"])
        else:
            command.add_argument("--" + source, dest="source", type=Path, required=True)
        command.add_argument("--output", type=Path, required=True)
        if name == "prepare":
            command.add_argument("--seed", type=int, default=0)
            command.add_argument("--mode", choices=["synthetic_ids", "recorded_history"],
                                 default="synthetic_ids")
        elif name == "simulate":
            command.add_argument("--config", type=Path, required=True)
        elif name == "replay":
            command.add_argument("--backend", choices=["mock", "sglang"], required=True)
            command.add_argument("--offset", action="append", default=[], metavar="SESSION=SECONDS")
    args = parser.parse_args()
    try:
        if args.command == "preflight":
            preflight(args.server, args.requests, args.run_dir, args.profile, args.fixture)
            print("preflight passed", args.run_dir)
            return 0
        if args.command == "compare":
            valid = report(args.simulation, args.server, args.output)
            print("comparable" if valid else "not comparable", args.output)
            return int(not valid)
        if args.command == "replay":
            if args.backend == "sglang":
                if not args.manifest or args.offset:
                    parser.error("sglang requires --manifest and fixed offsets")
                ok = asyncio.run(replay_server(args.manifest, args.output, args.cold_start))
                print("complete" if ok else "incomplete", args.output)
                return int(not ok)
            if args.manifest or args.cold_start:
                parser.error("mock requires --requests and no cold-start option")
        if args.source.resolve() == args.output.resolve():
            raise ValueError("input and output must differ")
        if args.command == "convert":
            sessions, turns = convert(args.source, args.output)
        elif args.command == "prepare":
            sessions, turns = prepare(args.source, args.output, args.seed, args.mode)
        elif args.command == "simulate":
            summary = simulate(args.source, args.config, args.output)
            for key, value in summary.items():
                print(f"{key:20} {value}")
            print(f"output               {args.output}")
            return int(not summary["complete"])
        else:
            offsets = {}
            for item in args.offset:
                sid, seconds = item.rsplit("=", 1)
                offsets[sid] = float(seconds)
            groups = load_sessions(args.source, parse_request)
            clock = VirtualClock()
            events = asyncio.run(ReplayEngine().run(groups, MockBackend(clock), clock, offsets))
            write_rows(args.output, events)
            counts = Counter(e["status"] for e in events)
            print(f"sessions={len(groups)} requests={len(events)} ok={counts['ok']} "
                  f"failed={counts['failed']} skipped={counts['skipped']} "
                  f"virtual_s={clock.now / 1e6} output={args.output}")
            return int(bool(counts["failed"]))
    except (ValueError, OSError, OverflowError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(f"sessions={sessions} requests={turns} output={args.output}")


if __name__ == "__main__":
    raise SystemExit(main())
