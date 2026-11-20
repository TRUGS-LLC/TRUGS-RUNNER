# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Authoring wrappers, v2 start/continue and record maintenance commands."""

from __future__ import annotations

import argparse
from pathlib import Path

from .json_codec import dumps_pretty as json_dumps_pretty
from .pin import PinError, pin_graph
from .program import ProgramError
from .record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION inspect.
def inspect(run_dir, retained_head=None):
    """Inspect the verified log and retained content."""
    from .maintenance import inspect_record

    return inspect_record(run_dir, retained_head)


# AGENT developer SHALL IMPLEMENT FUNCTION erase_content.
def erase_content(
    run_dir, expected_head, *, processes_stopped=False, external_writers_stopped=False
):
    """Erase under the caller's retained head and explicit quiescence evidence."""
    from .maintenance import erase

    return erase(
        run_dir,
        expected_head,
        processes_stopped=processes_stopped,
        external_writers_stopped=external_writers_stopped,
    )


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main(argv: list[str] | None = None) -> int:
    """Parse the single execution contract and the maintenance operations."""
    from . import authoring, runner, snapshot
    from .person import ABSENT

    parser = argparse.ArgumentParser(prog="executable-trug")
    sub = parser.add_subparsers(dest="verb", required=True)
    create = sub.add_parser("create")
    create.add_argument("directory", type=Path)
    for verb in ("check", "run", "test", "start", "pin"):
        node = sub.add_parser(verb)
        node.add_argument("graph", type=Path)
        node.add_argument("--install-root", type=Path)
        if verb in {"run", "start"}:
            node.add_argument("--run-dir", type=Path, required=True)
            node.add_argument("--input-file", type=Path, required=True)
            node.add_argument("--snapshot-store", type=Path)
        if verb in {"run", "test"}:
            node.add_argument(
                "--gateway-socket",
                type=Path,
                help="operator control socket for the separately started model gateway",
            )
        if verb == "test":
            node.add_argument("--samples", type=Path, required=True)
    node = sub.add_parser("continue")
    node.add_argument("--run-dir", type=Path, required=True)
    node.add_argument("--expected-head", type=Path, required=True)
    node.add_argument("--person-input-file", type=Path)
    node.add_argument("--resolution", choices=("retry", "abandon"))
    node.add_argument("--operator-note-file", type=Path)
    node.add_argument("--processes-stopped", action="store_true")
    node.add_argument(
        "--gateway-socket",
        type=Path,
        help="operator control socket; supply again on each model continuation",
    )
    args = parser.parse_args(argv)
    try:
        if args.verb == "create":
            result = authoring.create(args.directory)
        elif args.verb == "continue":
            result = runner.continue_run(
                args.run_dir,
                authoring.read_json(args.expected_head),
                person_input=authoring.read_json(args.person_input_file)
                if args.person_input_file is not None
                else ABSENT,
                operator_choice=args.resolution,
                operator_note=authoring.read_json(args.operator_note_file)
                if args.operator_note_file is not None
                else None,
                processes_stopped=args.processes_stopped,
                gateway_socket=args.gateway_socket,
            )
        elif args.verb == "check":
            result = authoring.check(args.graph, args.install_root)
        elif args.verb == "pin":
            result = pin_graph(args.graph, args.install_root or args.graph.parent)
        elif args.verb == "test":
            result = authoring.test_samples(
                args.graph,
                authoring.read_json(args.samples),
                install_root=args.install_root,
                gateway_socket=args.gateway_socket,
            )
        else:
            value = authoring.read_json(args.input_file)
            if args.verb == "run":
                result = authoring.run(
                    args.graph,
                    value,
                    args.run_dir,
                    install_root=args.install_root,
                    snapshot_store=args.snapshot_store,
                    gateway_socket=args.gateway_socket,
                )
            else:
                result = runner.start(
                    args.graph,
                    args.install_root or args.graph.parent,
                    value,
                    args.run_dir,
                    snapshot_store=args.snapshot_store,
                )
        print(json_dumps_pretty(result))
        if args.verb == "test":
            return 0 if result["passed"] else 21
        if args.verb in {"run", "continue"}:
            return 21 if result["position"]["phase"] == "halted" else 0
        return 0
    except RecordError as exc:
        print(json_dumps_pretty({"error": exc.reason, "evidence": exc.evidence}))
    except (ProgramError, PinError, snapshot.SnapshotError, OSError) as exc:
        evidence = getattr(exc, "evidence", None) or {
            "detail": str(exc),
            "recorded": False,
        }
        print(
            json_dumps_pretty(
                {
                    "error": getattr(exc, "reason", type(exc).__name__),
                    "evidence": evidence,
                    "citations": getattr(exc, "citations", [authoring.SPEC]),
                }
            )
        )
    return 2
