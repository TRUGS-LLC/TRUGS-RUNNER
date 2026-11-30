# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Bound action transport, framing and retained content, including refusal records."""

import gc
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from executable_trug import process, rail, step_protocol
from executable_trug.content import json_bytes
from executable_trug.identity import bytes_sha256
from executable_trug.record import VerifiedRecord, read_record
from executable_trug.record_schema import RecordError
from executable_trug.step_protocol import StepStream

INVOCATION = "invocation-under-test"


def request() -> dict[str, Any]:
    return {
        "step_protocol_version": 2,
        "action_id": "action",
        "action_kind": "program",
        "input": {"selected": "任务"},
        "pre_state": {"x": 1},
        "surface": {"files": ["declared"]},
        "environment": "host",
        "response_contract": None,
        "evidence_workspace_ref": {
            "evidence_dir": "/run/evidence",
            "tickets_dir": "/run/evidence/tickets",
        },
        "invocation_token": INVOCATION,
    }


def response(**fields: Any) -> dict[str, Any]:
    return {
        "step_protocol_version": 2,
        "invocation_token": INVOCATION,
        "result": {"answer": "任务"},
        "evidence_refs": {},
    } | fields


def frame(kind: str, sequence: int, **payload: Any) -> dict[str, Any]:
    return {
        "step_protocol_version": 2,
        "invocation_token": INVOCATION,
        "sequence": sequence,
        "kind": kind,
    } | payload


def wire(*frames: dict[str, Any]) -> bytes:
    return b"".join(json_bytes(item) + b"\n" for item in frames)


def action_fixture(root: Path) -> tuple[Path, Path, dict[str, Any]]:
    kind = "program"
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)

    def node(identity: str, noun: str, properties: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": identity,
            "type": noun,
            "properties": properties,
            "parent_id": "root",
            "contains": [],
            "metric_level": "BASE_" + noun,
            "dimension": "control",
        }

    surface = {
        "model": None,
        "harness": None,
        "environment": "host",
        "environment_requirement": "needs",
        "files": ["file"],
        "skills": ["skill"],
        "instruction_files": ["prompt"],
        "memory": [],
        "tools": [],
        "bindings": ["bind-data", "bind-state", "bind-input"],
    }
    nodes = [
        node(
            "root",
            "PIPELINE",
            {
                "entry": "act",
                "actor": "actor",
                "max_steps": 5,
                "state": {"count": 0},
                "state_rules": {
                    "count": {"schema": {"type": "integer"}, "merge": "replace"}
                },
                "step_protocol_version": 2,
            },
        ),
        node("actor", "PARTY", {}),
        node(
            "act",
            "PARTY",
            {
                "kind": "observation",
                "action_kind": kind,
                "gate_id": "gate",
                "command_surface": surface,
            },
        ),
        node("done", "PARTY", {"kind": "terminal"}),
        node(
            "gate",
            "DATA",
            {
                "route_gate": {
                    "cases": [
                        {
                            "id": "case",
                            "outcome": "done",
                            "edge": "route",
                            "predicate": {"otherwise": True},
                        }
                    ]
                }
            },
        ),
        node("input", "RECORD", {}),
        node("state", "RECORD", {}),
    ]
    nodes[0]["parent_id"] = None
    raw = b'print("invoked")\n'
    for identity, data, noun in [
        ("endpoint", raw, "ENDPOINT"),
        ("file", b'{"value":7}', "DATA"),
        ("skill", b"skill instructions", "DATA"),
        ("prompt", b"prompt instructions", "DATA"),
    ]:
        path = identity + ".txt"
        (root / path).write_bytes(data)
        nodes.append(node(identity, noun, {"path": path, "digest": bytes_sha256(data)}))
    nodes[0]["contains"] = [n["id"] for n in nodes[1:]]
    edges = [
        {"from_id": "actor", "to_id": "endpoint", "relation": "MAY"},
        {"from_id": "act", "to_id": "endpoint", "relation": "TO"},
        {
            "id": "route",
            "from_id": "act",
            "to_id": "done",
            "relation": "ROUTES",
            "properties": {"on": "done"},
        },
    ]
    for identity, source, category, selection in [
        ("bind-data", "file", "data", ["value"]),
        ("bind-state", "state", "state", ["count"]),
        ("bind-input", "input", "run_input", []),
    ]:
        edges.append(
            {
                "id": identity,
                "from_id": source,
                "to_id": "act",
                "relation": "BINDS",
                "properties": {"name": category, "source": category, "path": selection},
            }
        )
    document: dict[str, Any] = {
        "name": "v2-fixture",
        "version": "1.0.0",
        "type": "PROJECT",
        "dimension": "control",
        "dimensions": {"control": {"description": "fixture"}},
        "nodes": nodes,
        "edges": edges,
    }
    entry = root / "rail.json"
    write_action(entry, document)
    return entry, root, document


def write_action(path: Path, document: dict[str, Any]) -> None:
    path.write_text(json.dumps(document), encoding="utf-8")


def action_properties(document: dict[str, Any]) -> dict[str, Any]:
    return next(n["properties"] for n in document["nodes"] if n["id"] == "act")


def continue_fixture(
    tmp_path: Path, *, response: str
) -> tuple[Path, dict[str, Any], Path]:
    kind = "program"
    entry, root, document = action_fixture(tmp_path / "install")
    # Marker is a selected run artifact; the capability inspects the already
    # durable record at launch. No git history, home path or ambient marker.
    action_properties(document)["command_surface"]["files"].append(
        {"run_artifact": "effect", "path": "effect.txt"}
    )
    code = """import json, pathlib, sys
from executable_trug.record import read_record
request = json.load(sys.stdin)
evidence = pathlib.Path(request["evidence_workspace_ref"]["evidence_dir"])
view = read_record(evidence.parents[1])
assert view.entries[-1]["kind"] == "step_intent"
marker = evidence / "effect.txt"
with marker.open("a") as stream:
    stream.write("effect\\n")
response = {"step_protocol_version": 2, "invocation_token": request["invocation_token"],
        "result": {"answer": "λ"}, "evidence_refs": {}, "state_patch": {"count": 1}}
"""
    code += (
        (response or "")
        + """
print(json.dumps({"step_protocol_version": 2, "invocation_token": request["invocation_token"],
              "sequence": 0, "kind": "final", "response": response}))
"""
    )
    endpoint = next(n for n in document["nodes"] if n["id"] == "endpoint")
    endpoint["properties"]["path"] = "endpoint.py"
    target = root / endpoint["properties"]["path"]
    target.write_text(code, encoding="utf-8")
    encoded = target.read_bytes()
    endpoint["properties"]["digest"] = bytes_sha256(encoded)
    write_action(entry, document)
    run = tmp_path / "run"
    started = rail.start(
        entry, root, "input λ", run, snapshot_store=tmp_path / "store", actions_v2=True
    )
    assert started["chain_integrity"] is None
    assert started["step_protocol_version"] == 2
    assert started["action_kind"] == kind and started["gate_id"] == "gate"
    assert started["available_routes"] == {
        "done": next(e["to_id"] for e in document["edges"] if e.get("id") == "route")
    }
    assert started["capability"]["id"] == "endpoint"
    assert started["environment"] == "host"
    assert started["unenforced_controls"][0]["status"] == "not_enforced"
    return run, started["head"], root


# AGENT developer SHALL IMPLEMENT FUNCTION retained_value.
def retained_value(view: VerifiedRecord, ref: dict[str, Any]) -> Any:
    return view.values[
        (ref["object_id"], ref["codec"], ref["byte_length"], ref["media_type"])
    ]


def stream_values(stream: StepStream) -> list[Any]:
    values = gc.get_referents(stream)
    return values + [
        item for value in values if type(value) is dict for item in value.values()
    ]


def frame_buffers(stream: StepStream) -> list[bytearray]:
    return [value for value in stream_values(stream) if isinstance(value, bytearray)]


def budgets(
    monkeypatch: pytest.MonkeyPatch,
    *,
    stdout: int = 65536,
    frame: int = 4096,
    content: int = 8192,
) -> None:
    # Also set absent constants on the old code for the behavioral revert check.
    monkeypatch.setattr(process, "STDOUT_LIMIT", stdout, raising=False)
    monkeypatch.setattr(step_protocol, "FRAME_LIMIT", frame, raising=False)
    monkeypatch.setattr(step_protocol, "CONTENT_LIMIT", content, raising=False)


def assert_incomplete(stream: StepStream, name: str, limit: int) -> None:
    with pytest.raises(RecordError, match="step_response_incomplete") as caught:
        stream.finish()
    assert caught.value.evidence["limit"] == name
    assert caught.value.evidence["limit_bytes"] == limit
    assert name in caught.value.evidence["detail"]


def test_named_default_byte_budgets() -> None:
    assert getattr(process, "STDOUT_LIMIT", None) == 64 * 1024 * 1024
    assert getattr(step_protocol, "FRAME_LIMIT", None) == 8 * 1024 * 1024
    assert getattr(step_protocol, "CONTENT_LIMIT", None) == 16 * 1024 * 1024


@pytest.mark.parametrize("excess", [0, 1, 100000])
def test_stdout_exact_boundary_and_overflow(
    monkeypatch: pytest.MonkeyPatch, excess: int
) -> None:
    budgets(monkeypatch, stdout=4096)
    capture = process.collect_process(
        [sys.executable, "-c", f"import os; os.write(1, b'x' * {4096 + excess})"],
        b"",
        intent_digest="limit-test",
        timeout_seconds=5,
    )
    assert capture.stdout == b"x" * 4096
    assert capture.diagnostics is not None
    assert capture.diagnostics["capture_complete"] is (excess == 0)
    if excess:
        assert capture.diagnostics["failure_code"] == "capture_limit_exceeded"
        assert "STDOUT_LIMIT" in capture.diagnostics["failure_reason"]
        assert "4096" in capture.diagnostics["failure_reason"]
    else:
        assert capture.diagnostics["failure_code"] is None
        assert capture.diagnostics["exit_code"] == 0
    assert capture.diagnostics["timed_out"] is False


@pytest.mark.parametrize("fragmented", [False, True])
@pytest.mark.parametrize("newline", [False, True])
def test_unfinished_and_terminated_frames_never_exceed_budget(
    monkeypatch: pytest.MonkeyPatch, fragmented: bool, newline: bool
) -> None:
    budgets(monkeypatch, frame=128)
    stream = StepStream(INVOCATION)
    data = b"x" * 129 + (b"\n" if newline else b"")
    if fragmented:
        stream.feed(data[:128])
        assert max(map(len, frame_buffers(stream)), default=0) == 128
        stream.feed(data[128:])
    else:
        stream.feed(data)
    assert max(map(len, frame_buffers(stream)), default=0) <= 128
    stream.feed(b"x" * 100000)
    assert max(map(len, frame_buffers(stream)), default=0) <= 128
    assert_incomplete(stream, "FRAME_LIMIT", 128)


@pytest.mark.parametrize("newline", [False, True])
def test_frame_at_exact_boundary_accepts_final(
    monkeypatch: pytest.MonkeyPatch, newline: bool
) -> None:
    data = json_bytes(frame("final", 0, response=response()))
    budgets(monkeypatch, frame=len(data))
    stream = StepStream(INVOCATION)
    for offset in range(0, len(data), 7):
        stream.feed(data[offset : offset + 7])
    if newline:
        stream.feed(b"\n")
    assert stream.finish() == response()
    assert not any(frame_buffers(stream))


@pytest.mark.parametrize("fragmented", [False, True])
def test_content_budget_counts_utf8_list_separators_and_final(
    monkeypatch: pytest.MonkeyPatch, fragmented: bool
) -> None:
    chunks = ["任务", {"text": "λ"}]
    final = response()
    limit = len(json_bytes(chunks)) + len(json_bytes(final))
    budgets(monkeypatch, content=limit)
    data = wire(
        frame("content", 0, content=chunks[0]),
        frame("content", 1, content=chunks[1]),
        frame("final", 2, response=final),
    )
    stream = StepStream(INVOCATION)
    for offset in range(0, len(data), 1 if fragmented else len(data)):
        stream.feed(data[offset : offset + (1 if fragmented else len(data))])
    assert stream.finish() == final
    assert stream.chunks == chunks
    assert stream.content_bytes == limit
    budgets(monkeypatch, content=limit - 1)
    refused = StepStream(INVOCATION)
    refused.feed(data)
    assert refused.chunks == chunks
    assert final not in stream_values(refused)
    assert len(json_bytes(refused.chunks)) <= limit - 1
    assert_incomplete(refused, "CONTENT_LIMIT", limit - 1)


def test_many_small_content_frames_stop_retention(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    budgets(monkeypatch, content=11)
    stream = StepStream(INVOCATION)
    stream.feed(wire(*(frame("content", i, content="") for i in range(100))))
    assert stream.chunks == ["", "", ""]
    assert len(json_bytes(stream.chunks)) == 10
    assert stream.content_bytes == 10
    assert response() not in stream_values(stream)
    assert_incomplete(stream, "CONTENT_LIMIT", 11)


def test_many_frames_in_one_feed_use_individual_frame_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frames = [frame("content", i, content=i) for i in range(10)]
    frames.append(frame("final", 10, response=response()))
    limit = max(len(json_bytes(value)) for value in frames)
    budgets(monkeypatch, frame=limit)
    stream = StepStream(INVOCATION)
    stream.feed(wire(*frames))
    assert stream.finish() == response()
    assert stream.chunks == list(range(10))
    assert not any(frame_buffers(stream))


@pytest.mark.parametrize("streamed", [False, True])
def test_malformed_transport_still_stops_at_stdout_budget(
    monkeypatch: pytest.MonkeyPatch, streamed: bool
) -> None:
    budgets(monkeypatch, stdout=512)
    capture = process.collect_step_process(
        [
            sys.executable,
            "-c",
            "import os,time; os.write(1, b'{bad}\\n' + b'x' * 20000); time.sleep(30)",
        ],
        request(),
        intent_digest="limit-test",
        timeout_seconds=0.5,
        streamed=streamed,
    )
    assert len(capture.process.stdout) == 512
    assert capture.process.diagnostics["timed_out"] is False
    assert capture.process.diagnostics["capture_complete"] is False
    assert capture.error.reason == "step_response_incomplete"
    assert "STDOUT_LIMIT" in capture.error.evidence["detail"]
    assert capture.response is None


@pytest.mark.parametrize("name", ["STDOUT_LIMIT", "FRAME_LIMIT", "CONTENT_LIMIT"])
def test_limit_halts_run_with_named_retained_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    budgets(monkeypatch, stdout=8192, frame=1024, content=512)
    if name == "STDOUT_LIMIT":
        budgets(monkeypatch, stdout=256)
        code = "import os,time; os.write(1, b'{bad}\\n' + b'x' * 300); time.sleep(0.5)"
        limit = 256
    elif name == "FRAME_LIMIT":
        code = "import os,time; os.write(1, b'x' * 1025); time.sleep(0.5)"
        limit = 1024
    else:
        code = """import time
for sequence in range(3):
    print(json.dumps({"step_protocol_version": 2,
                      "invocation_token": request["invocation_token"],
                      "sequence": sequence, "kind": "content", "content": "x" * 300}), flush=True)
time.sleep(0.5)
"""
        limit = 512
    run, head, _ = continue_fixture(tmp_path, response=code)
    with pytest.raises(RecordError, match="step_response_incomplete"):
        rail.continue_run(run, head)
    view = read_record(run)
    assert [entry["kind"] for entry in view.entries] == ["start", "step_intent", "halt"]
    assert view.state == {"count": 0}
    assert view.position["pending_intent"] is not None
    assert view.position["phase"] == "halted"
    detail = retained_value(view, view.entries[-1]["data"]["detail_ref"])
    diagnostic = retained_value(view, detail["diagnostics_ref"])
    assert diagnostic["capture_complete"] is False
    assert diagnostic["timed_out"] is False
    assert diagnostic["failure_code"] == "capture_limit_exceeded"
    assert name in diagnostic["failure_reason"]
    assert str(limit) in diagnostic["failure_reason"]
    assert diagnostic["intent_digest"] == view.entries[1]["digest"]
    protocol = retained_value(view, detail["protocol_detail_ref"])
    assert protocol["reason"] == "step_response_incomplete"
    assert name in protocol["detail"]
    chunks = retained_value(view, detail["chunks_ref"])
    assert len(json_bytes(chunks)) <= step_protocol.CONTENT_LIMIT
    raw = retained_value(view, detail["response_ref"])
    assert len(raw) <= process.STDOUT_LIMIT
    assert detail["final_response_ref"] is None


def test_default_stdout_budget_is_enforced() -> None:
    # Exercise the shipped value too; other tests use small budgets for boundaries.
    limit = 64 * 1024 * 1024
    capture = process.collect_process(
        [sys.executable, "-c", f"import os; os.write(1, b'x' * {limit + 1})"],
        b"",
        intent_digest="limit-test",
        timeout_seconds=10,
    )
    assert len(capture.stdout) == limit
    assert capture.diagnostics is not None
    assert capture.diagnostics["capture_complete"] is False
    assert "STDOUT_LIMIT" in capture.diagnostics["failure_reason"]


@pytest.mark.parametrize("excess", [0, 1])
def test_nonstreamed_final_content_boundary(
    monkeypatch: pytest.MonkeyPatch, excess: int
) -> None:
    data = json_bytes(response())
    budgets(monkeypatch, content=len(data) - excess)
    if excess:
        with pytest.raises(RecordError, match="step_response_incomplete") as caught:
            step_protocol.decode_response(data, INVOCATION)
        assert caught.value.evidence["limit"] == "CONTENT_LIMIT"
    else:
        assert step_protocol.decode_response(data, INVOCATION) == response()


def test_nonstreamed_content_overflow_stops_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    budgets(monkeypatch, content=256)
    capture = process.collect_step_process(
        [
            sys.executable,
            "-c",
            "import os,time; os.write(1,b'x' * 300); time.sleep(30)",
        ],
        request(),
        intent_digest="limit-test",
        timeout_seconds=0.5,
        streamed=False,
    )
    assert capture.process.diagnostics["timed_out"] is False
    assert capture.process.diagnostics["capture_complete"] is False
    assert "CONTENT_LIMIT" in capture.process.diagnostics["failure_reason"]
    assert capture.response is None
    assert capture.error.reason == "step_response_incomplete"
