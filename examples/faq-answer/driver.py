# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Offline FAQ example driver: public start/continue, explicit worker and head."""

import argparse
import json
from pathlib import Path

from executable_trug import authoring, rail
from executable_trug.record import read_runnable
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--question", default="How do I reset my password?")
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--snapshot-store", type=Path)
    parser.add_argument("--worker-command", default="")
    parser.add_argument("--expected-head", type=Path)
    parser.add_argument("--head-file", type=Path)
    parser.add_argument("--operator-choice", choices=("retry", "abandon"))
    parser.add_argument(
        "--recover-head",
        action="store_true",
        help="verify the stopped run and save its current head without continuing",
    )
    parser.add_argument(
        "--processes-stopped",
        action="store_true",
        help="confirm the driver and all capability processes have stopped",
    )
    args = parser.parse_args()
    if args.recover_head and (
        not args.processes_stopped
        or args.head_file is None
        or args.expected_head is not None
        or args.operator_choice is not None
    ):
        parser.error(
            "--recover-head requires --processes-stopped and --head-file; "
            "it cannot be combined with continuation or operator choice"
        )
    if args.operator_choice is not None and args.expected_head is None:
        parser.error("--operator-choice requires --expected-head")
    adapter = {"EXECUTABLE_TRUG_AGENT": args.worker_command}
    try:
        if args.recover_head:
            record = read_runnable(args.run_dir)
            args.head_file.write_text(json.dumps(record.head) + "\n", encoding="utf-8")
            print(json.dumps({"head": record.head, "position": record.position}))
            return 0
        if args.expected_head is None:
            root = Path(__file__).resolve().parent
            view = rail.start(
                root / "faq-answer.trug.json",
                root,
                args.question,
                args.run_dir,
                snapshot_store=args.snapshot_store,
                actions_v2=True,
            )
        else:
            options = {}
            if args.operator_choice is not None:
                options["operator_choice"] = args.operator_choice
            view = rail.continue_run(
                args.run_dir,
                authoring.read_json(args.expected_head),
                adapter_values=adapter,
                processes_stopped=args.processes_stopped,
                **options,
            )
        view = authoring.drive(args.run_dir, view, adapter_values=adapter)
        if args.head_file:
            args.head_file.write_text(json.dumps(view["head"]) + "\n", encoding="utf-8")
        print(json.dumps(view))
        if view["position"]["halt_reason"] == "state_result_invalid":
            return 2
        return (
            21
            if view["position"]["cursor"] in {"failed", "halted"}
            or view["position"]["phase"] == "halted"
            else 0
        )
    except RecordError as exc:
        print(json.dumps({"error": exc.reason, "evidence": exc.evidence}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
