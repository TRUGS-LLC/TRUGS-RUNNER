#!/usr/bin/env python3
"""Verify/replay retained gateway evidence offline; live calls require explicit live."""

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from support.gateway_exit.layout import capture, read_bytes


# AGENT developer SHALL IMPLEMENT FUNCTION parser.
def parser():
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    verify = commands.add_parser(
        "verify", help="offline full record and snapshot checks"
    )
    verify.add_argument("directory", type=Path)
    verify.add_argument("--expectations", required=True, type=Path)
    replay = commands.add_parser(
        "replay", help="offline temporary layout restoration and verification"
    )
    replay.add_argument("directory", type=Path)
    layout = commands.add_parser(
        "capture", help="capture original completed case layout once"
    )
    layout.add_argument("directory", type=Path)
    bundle = commands.add_parser(
        "bundle", help="write bounded framed evidence to stdout"
    )
    bundle.add_argument("directory", type=Path)
    extract = commands.add_parser(
        "extract", help="extract a bounded frame, verify inventory and replay offline"
    )
    extract.add_argument("--log", type=Path, required=True)
    extract.add_argument("--output", type=Path, required=True)
    live = commands.add_parser(
        "live", help="host only: explicitly call an operator-started gateway"
    )
    live.add_argument("--provider", choices=("sol", "local-vllm"), required=True)
    live.add_argument("--gateway-socket", type=Path, required=True)
    live.add_argument("--model", required=True)
    live.add_argument("--output", type=Path, required=True)
    live.add_argument(
        "--call-limit",
        type=int,
        default=3,
        help="maximum isolated attempts (default: 3)",
    )
    live.add_argument(
        "--case-timeout",
        type=float,
        default=310,
        help="host wall-clock seconds per case (default: 310)",
    )
    return root


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "live":
            from support.gateway_exit.driver import run_checks

            result = run_checks(
                args.provider,
                args.gateway_socket,
                args.model,
                args.output,
                call_limit=args.call_limit,
                case_timeout=args.case_timeout,
            )
        elif args.command == "verify":
            from support.gateway_exit.verifier import verify

            result = verify(args.directory, json.loads(read_bytes(args.expectations)))
        elif args.command == "replay":
            from support.gateway_exit.replay import replay

            result = replay(args.directory)
        elif args.command == "capture":
            result = {"status": "passed", "inventory": capture(args.directory)}
        elif args.command == "bundle":
            from support.gateway_exit.bundle import emit

            emit(args.directory, sys.stdout.buffer)
            return 0
        else:
            from support.gateway_exit.bundle import extract

            result = {"status": "passed", **extract(args.log, args.output)}
    except Exception as exc:  # noqa: BLE001 - Safe portable CLI error boundary.
        # Keep free-form/provider content out of portable error reports.
        print(json.dumps({"status": "blocked", "error_type": type(exc).__name__}))
        return 2
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
