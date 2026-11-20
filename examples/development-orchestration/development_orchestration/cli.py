# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Run one role TRUG or the composed development orchestration TRUG."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from executable_trug.json_codec import dumps as json_dumps
from executable_trug.json_codec import dumps_pretty as json_dumps_pretty
from executable_trug.json_codec import loads as json_loads
from executable_trug.program import ProgramError
from executable_trug.rail import RailError
from executable_trug.record_schema import RecordError

EXAMPLE_ROOT = Path(__file__).resolve().parents[1]
if str(EXAMPLE_ROOT) not in sys.path:
    sys.path.insert(0, str(EXAMPLE_ROOT))

# This enum is the public role-domain contract. Fresh operations validate it
# against the installed registry; resume never imports installed definitions.
ROLES = ("discussion", "recommend", "propose", "feasibility", "spec", "code", "audit")


def _read_json(path: str) -> Any:
    try:
        if path == "-":
            return json_loads(sys.stdin.read())
        return json_loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"input is not readable JSON: {exc}") from exc


def _write_json(document: Any) -> None:
    print(json_dumps_pretty(document, sort_keys=True, ensure_ascii=False))


_UNSUPPLIED_HEAD = object()


# AGENT developer SHALL IMPLEMENT FUNCTION read_state.
def read_state(run_dir, expected_head=_UNSUPPLIED_HEAD):
    """Example projection from a fully verified record."""
    from executable_trug.content import read_object
    from executable_trug.json_codec import loads
    from executable_trug.record import read_record, run_lock, same_head

    with run_lock(run_dir, exclusive=False):
        view = read_record(
            run_dir, None if expected_head is _UNSUPPLIED_HEAD else expected_head
        )
        if expected_head is not _UNSUPPLIED_HEAD and not same_head(
            expected_head, view.head
        ):
            raise RecordError(
                "subrun head differs from current head",
                check="subrun.current_head",
                run_locator=str(run_dir),
                head=view.head,
                expected=expected_head,
                observed=view.head,
            )
    pending = view.position["pending_observation"]
    observation = next((e for e in view.entries if e["digest"] == pending), None)
    return dict(
        view.position,
        state=view.state,
        word=view.input,
        program=view.entries[0]["data"]["program"],
        head=view.head,
        observation=None
        if observation is None
        else loads(
            read_object(run_dir, observation["data"]["response_ref"]).decode("utf-8")
        ),
        events=[e["data"] for e in view.entries if e["kind"] == "transition"],
    )


def _run_role(role: str, document: Any, run_dir: Path) -> tuple[int, dict[str, Any]]:
    from capabilities.orchestration_runtime import load_registry
    from capabilities.role_runtime import validate_request, validate_response

    from executable_trug import runner

    request = validate_request(document, role)
    registry = load_registry()
    graph = EXAMPLE_ROOT / registry["roles"][role]["graph"]
    encoded = json_dumps(request, sort_keys=True, ensure_ascii=False)
    started = runner.start(
        graph,
        EXAMPLE_ROOT,
        encoded,
        run_dir,
        snapshot_store=(run_dir.parent / "store").resolve(),
        actions_v2=True,
    )
    finished = started
    while finished["position"]["phase"] == "running":
        finished = runner.continue_run(run_dir, finished["head"])
    state = read_state(run_dir, finished["head"])
    terminal = state["cursor"]
    if terminal not in registry["roles"][role]["terminals"]:
        raise ValueError(f"role stopped at undeclared terminal {terminal!r}")
    if terminal in {"invalid_request", "role_failed", "response_invalid"}:
        error = state["state"].get("error")
        if not isinstance(error, dict):
            error = {"kind": terminal, "message": "role graph stopped without detail"}
        return 21, {
            "protocol": "executable-trug.role-run.v1",
            "role": role,
            "status": "failed",
            "terminal": terminal,
            "error": error,
        }
    response = validate_response(state["state"].get("response"), request)
    return 0, response


def _owner_outcome(view: dict[str, Any], requested: str | None) -> str | None:
    if requested is None:
        return None
    mapping = {
        "accept": "accept",
        "repair": "request_repair",
        "replan": "request_replan",
        "stop": "stop",
    }
    outcome = mapping[requested]
    if outcome not in view["allowed_outcomes"]:
        raise ValueError(
            f"owner disposition {requested!r} maps to {outcome!r}, but cursor "
            f"{view['cursor']!r} permits {view['allowed_outcomes']}"
        )
    return requested


def _run_parent(
    document: Any, run_dir: Path, owner_decision: str | None
) -> tuple[int, dict[str, Any]]:
    from executable_trug import runner

    graph = EXAMPLE_ROOT / "development-orchestration.trug.json"
    encoded = {
        "document": json_dumps(document, sort_keys=True, ensure_ascii=True),
        "application_root": str(run_dir.resolve()),
    }
    if run_dir.exists():
        existing = read_state(run_dir)
        if existing.get("word") != encoded:
            raise ValueError("existing composed run has a different project request")
        declared = existing.get("program")
        if not isinstance(declared, dict) or declared.get("rail_path") != graph.name:
            raise ValueError("existing run does not belong to the composed graph")
        runner.readmit_binding(declared, actions_v2=True)
        head = existing["head"]
    else:
        from capabilities.orchestration_runtime import validate_project

        validate_project(document)
        started = runner.start(
            graph,
            EXAMPLE_ROOT,
            encoded,
            run_dir,
            snapshot_store=(run_dir.parent / "store").resolve(),
            actions_v2=True,
        )
        head = started["head"]
    while True:
        state = read_state(run_dir, head)
        if state["phase"] != "running":
            result = {
                "protocol": "executable-trug.development-run.v1",
                "status": "terminal",
                "cursor": state["cursor"],
                "steps": state["steps"],
                "workflow": state["state"].get("workflow"),
                "review": state["state"].get("review"),
                "child_failure": state["state"].get("child_failure"),
                "events": state["events"],
                "head": head,
            }
            return (0 if state["cursor"] == "accepted" else 21), result
        if state["cursor"].startswith("owner_after_"):
            paused = runner.continue_run(run_dir, head)
            head = paused["head"]
            choices = paused["allowed_outcomes"]
            chosen = _owner_outcome(
                {"allowed_outcomes": choices, "cursor": state["cursor"]}, owner_decision
            )
            if chosen is None:
                return 3, {
                    "protocol": "executable-trug.development-run.v1",
                    "status": "awaiting_human",
                    "cursor": state["cursor"],
                    "allowed_outcomes": choices,
                    "steps": state["steps"],
                    "workflow": state["state"].get("workflow"),
                    "review": state["state"].get("review"),
                    "events": state["events"],
                    "head": paused["head"],
                }
            advanced = runner.continue_run(
                run_dir, head, person_input={"source": "person", "value": chosen}
            )
            owner_decision = None
        else:
            advanced = runner.continue_run(run_dir, head)
        head = advanced["head"]


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="development-orchestration")
    sub = parser.add_subparsers(dest="verb", required=True)

    sub.add_parser("roles", help="list independently runnable role TRUGs")

    role_parser = sub.add_parser("role", help="run exactly one standalone role TRUG")
    role_parser.add_argument("role", choices=ROLES)
    role_parser.add_argument(
        "--input", required=True, help="role request JSON path, or - for stdin"
    )
    role_parser.add_argument("--run-dir", type=Path, required=True)

    run_parser = sub.add_parser(
        "orchestrate", help="run the composed development lifecycle"
    )
    run_parser.add_argument(
        "--input", required=True, help="project JSON path, or - for stdin"
    )
    run_parser.add_argument("--run-dir", type=Path, required=True)
    run_parser.add_argument(
        "--owner-decision",
        choices=("accept", "repair", "replan", "stop"),
        default=None,
        help="explicit human disposition; omitted means pause at the human gate",
    )

    args = parser.parse_args(argv)
    try:
        if args.verb == "roles":
            from capabilities.orchestration_runtime import load_registry

            registry = load_registry()
            if set(registry["roles"]) != set(ROLES):
                raise ValueError("CLI role vocabulary differs from the registry")
            _write_json(
                {
                    "protocol": registry["protocol"],
                    "roles": [
                        {
                            "role": role,
                            "graph": registry["roles"][role]["graph"],
                            "terminals": registry["roles"][role]["terminals"],
                        }
                        for role in ROLES
                    ],
                }
            )
            return 0
        document = _read_json(args.input)
        if args.verb == "role":
            code, result = _run_role(args.role, document, args.run_dir)
        else:
            code, result = _run_parent(document, args.run_dir, args.owner_decision)
        _write_json(result)
        return code
    except RecordError as exc:
        _write_json(
            {
                "protocol": "executable-trug.error.v1",
                "status": "failed",
                "error": {
                    "kind": exc.reason,
                    "message": str(exc),
                    "evidence": exc.evidence,
                },
            }
        )
        return 2
    except ValueError as exc:
        _write_json(
            {
                "protocol": "executable-trug.error.v1",
                "status": "failed",
                "error": {"kind": "invalid_request", "message": str(exc)},
            }
        )
        return 2
    except (
        RailError,
        ProgramError,
        OSError,
        json.JSONDecodeError,
        KeyError,
        TypeError,
    ) as exc:
        _write_json(
            {
                "protocol": "executable-trug.error.v1",
                "status": "failed",
                "error": {"kind": "runtime_failure", "message": str(exc)},
            }
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
