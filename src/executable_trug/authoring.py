# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""V2 authoring wrappers (Actions §10); execution uses only start/continue."""

from pathlib import Path
from tempfile import TemporaryDirectory

from . import runner, snapshot
from .admission import AdmissionError, canonical_relative_path
from .identity import IdentityError, bytes_sha256
from .json_codec import dumps_pretty, loads
from .program import ProgramError, load_program_bytes
from .record import read_record
from .record_schema import RecordError
from .storage import StorageError

SPEC = "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §10"


# AGENT developer SHALL IMPLEMENT FUNCTION read_json.
def read_json(path):
    """Read a caller-owned JSON file, preserving exact values and rejecting duplicates."""
    try:
        return loads(Path(path).read_text(encoding="utf-8"), reject_duplicates=True)
    except (OSError, ValueError) as exc:
        raise RecordError(
            "authoring_json_invalid", detail=str(exc), citations=[SPEC], recorded=False
        ) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION create.
def create(directory):
    """Create an exclusive local draft: program, person review, gates and samples."""
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=False)

    def node(identity, noun, properties):
        return {
            "id": identity,
            "type": noun,
            "properties": properties,
            "parent_id": "root",
            "contains": [],
            "metric_level": "BASE_" + noun,
            "dimension": "control",
        }

    def surface(binding):
        return {
            "model": None,
            "harness": None,
            "environment": "host",
            "environment_requirement": "needs",
            "files": [],
            "skills": [],
            "instruction_files": [],
            "memory": [],
            "tools": [],
            "bindings": [binding],
        }

    nodes = [
        node(
            "root",
            "PIPELINE",
            {
                "entry": "work",
                "actor": "actor",
                "max_steps": 8,
                "state": {},
                "state_rules": {},
                "step_protocol_version": 2,
            },
        ),
        node("actor", "PARTY", {}),
        node("input", "RECORD", {}),
        node(
            "work",
            "PARTY",
            {
                "kind": "observation",
                "action_kind": "program",
                "gate_id": "work-gate",
                "command_surface": surface("work-input"),
            },
        ),
        node(
            "review",
            "PARTY",
            {
                "kind": "decision",
                "action_kind": "person",
                "gate_id": "review-gate",
                "command_surface": surface("review-input"),
            },
        ),
        node("passed", "PARTY", {"kind": "terminal"}),
        node("denied", "PARTY", {"kind": "terminal"}),
        node(
            "work-gate",
            "DATA",
            {
                "route_gate": {
                    "cases": [
                        {
                            "id": "finished",
                            "outcome": "review",
                            "edge": "to-review",
                            "predicate": {"otherwise": True},
                        }
                    ]
                }
            },
        ),
        node(
            "review-gate",
            "DATA",
            {
                "route_gate": {
                    "cases": [
                        {
                            "id": "accept",
                            "outcome": "accept",
                            "edge": "to-passed",
                            "predicate": {
                                "equals": {
                                    "field": {"source": "person_input", "path": []},
                                    "constant": {"value": "ACCEPT"},
                                }
                            },
                        },
                        {
                            "id": "deny",
                            "outcome": "deny",
                            "edge": "to-denied",
                            "predicate": {"otherwise": True},
                        },
                    ]
                }
            },
        ),
    ]
    files = {
        "work.py": 'import json,sys\nr=json.load(sys.stdin)\ns={"step_protocol_version":2,"invocation_token":r["invocation_token"],"result":r["input"],"evidence_refs":{}}\nprint(json.dumps({"step_protocol_version":2,"invocation_token":r["invocation_token"],"sequence":0,"kind":"final","response":s}))\n',
        "review.json": dumps_pretty(
            {
                "action_id": "review",
                "action_kind": "person",
                "prompt": "Review the supplied input. Submit ACCEPT or any denial value.",
                "response_contract": {
                    "description": "Exact ACCEPT; all other values deny"
                },
            }
        ),
    }
    edges = []
    for action, filename in [("work", "work.py"), ("review", "review.json")]:
        raw = files[filename].encode("utf-8")
        (root / filename).write_bytes(raw)
        endpoint = action + "-endpoint"
        nodes.append(
            node(endpoint, "ENDPOINT", {"path": filename, "digest": bytes_sha256(raw)})
        )
        edges.extend(
            [
                {"from_id": "actor", "to_id": endpoint, "relation": "MAY"},
                {"from_id": action, "to_id": endpoint, "relation": "TO"},
                {
                    "id": action + "-input",
                    "from_id": "input",
                    "to_id": action,
                    "relation": "BINDS",
                    "properties": {"name": "task", "source": "run_input", "path": []},
                },
            ]
        )
    for identity, source, target, outcome in [
        ("to-review", "work", "review", "review"),
        ("to-passed", "review", "passed", "accept"),
        ("to-denied", "review", "denied", "deny"),
    ]:
        edges.append(
            {
                "id": identity,
                "from_id": source,
                "to_id": target,
                "relation": "ROUTES",
                "properties": {"on": outcome},
            }
        )
    nodes[0]["parent_id"] = None
    nodes[0]["contains"] = [n["id"] for n in nodes[1:]]
    graph = {
        "name": "authoring-draft",
        "version": "1.0.0",
        "type": "PROJECT",
        "dimension": "control",
        "dimensions": {"control": {"description": "Draft rail"}},
        "nodes": nodes,
        "edges": edges,
    }
    (root / "rail.json").write_text(dumps_pretty(graph) + "\n", encoding="utf-8")
    samples = [
        {
            "input": "sample",
            "person_inputs": [{"source": "person", "value": "ACCEPT"}],
            "expected_routes": ["review", "accept"],
            "expected_cursor": "passed",
            "expected_stop_reason": None,
        },
        {
            "input": "sample",
            "person_inputs": [{"source": "person", "value": "DENY"}],
            "expected_routes": ["review", "deny"],
            "expected_cursor": "denied",
            "expected_stop_reason": None,
        },
        {
            "input": "sample",
            "person_inputs": [],
            "expected_routes": ["review"],
            "expected_cursor": "review",
            "expected_stop_reason": "person_input_required",
        },
    ]
    (root / "samples.json").write_text(dumps_pretty(samples) + "\n", encoding="utf-8")
    (root / "input.json").write_text('"sample"\n', encoding="utf-8")
    (root / "accept.json").write_text(
        '{"source":"person","value":"ACCEPT"}\n', encoding="utf-8"
    )
    return {"graph": str(root / "rail.json"), "samples": str(root / "samples.json")}


# AGENT developer SHALL IMPLEMENT FUNCTION check.
def check(graph, install_root=None):
    """Admit the v2 rail and its pinned declarations using read-only operations."""
    graph = Path(graph)
    root = Path(install_root) if install_root is not None else graph.parent
    try:
        with snapshot._snapshot_check("source_locator", "."):
            root = root.resolve(strict=True)
            graph = graph.absolute()
            relative = canonical_relative_path(graph.relative_to(root).as_posix())
        source, _ = snapshot._read_source(root, relative)
        # V2 admission checks every declaration's containment, bytes/pin and
        # executable metadata, and refuses child/fan-out rails at this stage.
        program = load_program_bytes(source, graph, root, actions_v2=True)
        return {"valid": True, "rail_id": program.rail_id, "step_protocol_version": 2}
    except (
        snapshot.SnapshotError,
        OSError,
        ValueError,
        AdmissionError,
        IdentityError,
        ProgramError,
        StorageError,
    ) as exc:
        raise snapshot._snapshot_refusal(
            exc, "authoring check refused", "authoring_check", actions_v2=True
        ) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION drive.
def drive(run_dir, view, *, limit=100_000, adapter_values=None, gateway_socket=None):
    """Use only returned heads; stop at a person pause, halt or terminal."""
    for _ in range(limit):
        if (
            view["position"]["phase"] != "running"
            or view.get("pending_person") is not None
        ):
            return view
        try:
            view = runner.continue_run(
                run_dir,
                view["head"],
                adapter_values=adapter_values,
                gateway_socket=gateway_socket,
            )
        except RecordError as exc:
            # A durable halt is an authoring stop. Verify it against the exact
            # exception head; refusals/integrity/storage failures still propagate.
            if exc.evidence.get("recorded") is not True or "head" not in exc.evidence:
                raise
            record = read_record(run_dir, exc.evidence["head"])
            if (
                record.position["phase"] != "halted"
                or record.position["halt_reason"] != exc.reason
            ):
                raise
            program = runner.load_captured_program(
                record.entries[0]["data"]["program"], actions_v2=True
            )
            return runner._v2_driver_view(record, program)

    raise RecordError(
        "driver_limit_exceeded",
        head=view["head"],
        limit=limit,
        citations=[SPEC],
        recorded=False,
    )


# AGENT developer SHALL IMPLEMENT FUNCTION run.
def run(
    graph,
    input_value,
    run_dir,
    *,
    install_root=None,
    snapshot_store=None,
    adapter_values=None,
    gateway_socket=None,
):
    graph = Path(graph)
    root = Path(install_root) if install_root is not None else graph.parent
    view = runner.start(
        graph,
        root,
        input_value,
        run_dir,
        snapshot_store=snapshot_store,
        actions_v2=True,
    )
    return drive(
        run_dir, view, adapter_values=adapter_values, gateway_socket=gateway_socket
    )


# AGENT SHALL VALIDATE RECORD authoring_samples.
def test_samples(graph, samples, *, install_root=None, gateway_socket=None):
    """Run declared samples in fresh records; exact route/stop/cursor expectations."""
    if not isinstance(samples, list) or not samples:
        raise RecordError("authoring_samples_invalid", citations=[SPEC], recorded=False)
    fields = {
        "input",
        "person_inputs",
        "expected_routes",
        "expected_cursor",
        "expected_stop_reason",
    }
    for sample in samples:
        if (
            not isinstance(sample, dict)
            or set(sample) != fields
            or not isinstance(sample["person_inputs"], list)
            or not isinstance(sample["expected_routes"], list)
            or any(not isinstance(r, str) for r in sample["expected_routes"])
            or not isinstance(sample["expected_cursor"], str)
            or not (
                sample["expected_stop_reason"] is None
                or isinstance(sample["expected_stop_reason"], str)
            )
        ):
            raise RecordError(
                "authoring_samples_invalid", citations=[SPEC], recorded=False
            )
    results = []
    for sample in samples:
        with TemporaryDirectory(prefix="authoring-sample-") as temporary:
            root = Path(temporary)
            run_dir = root / "run"
            view = run(
                graph,
                sample["input"],
                run_dir,
                install_root=install_root,
                snapshot_store=root / "store",
                gateway_socket=gateway_socket,
            )
            try:
                for submission in sample["person_inputs"]:
                    view = runner.continue_run(
                        run_dir,
                        view["head"],
                        person_input=submission,
                        gateway_socket=gateway_socket,
                    )
                    view = drive(run_dir, view, gateway_socket=gateway_socket)
            except RecordError as exc:
                if (
                    exc.evidence.get("recorded") is not True
                    or "head" not in exc.evidence
                ):
                    raise
                record = read_record(run_dir, exc.evidence["head"])
                if (
                    record.position["phase"] != "halted"
                    or record.position["halt_reason"] != exc.reason
                ):
                    raise
                view = {
                    "head": record.head,
                    "position": record.position,
                    "status": record.status,
                }
            record = read_record(run_dir, view["head"])
            routes = [
                e["data"]["outcome"]
                for e in record.entries
                if e["kind"] == "transition"
            ]
            stop = (
                "person_input_required"
                if view.get("pending_person") is not None
                else view["position"]["halt_reason"]
            )
            actual = {
                "routes": routes,
                "cursor": view["position"]["cursor"],
                "stop_reason": stop,
            }
            passed = (
                routes == sample["expected_routes"]
                and actual["cursor"] == sample["expected_cursor"]
                and stop == sample["expected_stop_reason"]
            )
            results.append({"passed": passed, **actual})
    return {"passed": all(r["passed"] for r in results), "samples": results}
