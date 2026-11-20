# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""The public role surfaces run alone and through the same composed graph."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

import pytest
from conftest import LocalOperations, captured_root
from referencing import Registry

from executable_trug.json_codec import dumps as json_dumps
from executable_trug.json_codec import loads as json_loads
from executable_trug.program import load_program

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/development-orchestration"
REQUESTS = EXAMPLE / "fixtures" / "requests"
BUILDABILITY = EXAMPLE / "fixtures" / "buildability"
PROJECT = EXAMPLE / "fixtures" / "project-valid.json"
REQUEST_SCHEMA = EXAMPLE / "schemas" / "role-request.schema.json"
RESPONSE_SCHEMA = EXAMPLE / "schemas" / "role-response.schema.json"
UNICODE_REQUESTS = EXAMPLE / "fixtures" / "unicode"

if str(EXAMPLE) not in sys.path:
    sys.path.insert(0, str(EXAMPLE))

from capabilities import orchestration_runtime, role_runtime
from capabilities.orchestration_runtime import (
    ROLES,
    OrchestrationError,
    initial_workflow,
    load_registry,
    run_child_role,
)
from development_orchestration.cli import read_state
from development_orchestration.schema_validation import (
    UnicodeScalarDraft202012Validator,
    schema_resource,
)

REQUEST_SCHEMA_DOCUMENT = json.loads(REQUEST_SCHEMA.read_text(encoding="utf-8"))
RESPONSE_SCHEMA_DOCUMENT = json.loads(RESPONSE_SCHEMA.read_text(encoding="utf-8"))
SCHEMA_REGISTRY = Registry().with_resource(
    RESPONSE_SCHEMA_DOCUMENT["$id"], schema_resource(RESPONSE_SCHEMA_DOCUMENT)
)
REQUEST_VALIDATOR = UnicodeScalarDraft202012Validator(
    REQUEST_SCHEMA_DOCUMENT, registry=SCHEMA_REGISTRY
)
RESPONSE_VALIDATOR = UnicodeScalarDraft202012Validator(RESPONSE_SCHEMA_DOCUMENT)


def _environment() -> dict[str, str]:
    """Use a small environment to prove no provider or conversation variable is needed."""

    return {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": os.pathsep.join((str(ROOT / "src"), str(EXAMPLE))),
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def _command(*parts: str) -> list[str]:
    return [sys.executable, "-m", "development_orchestration", *parts]


def _run(
    command: list[str], *, input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=ROOT,
        env=_environment(),
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
        timeout=120,
    )


def _response_graph_terminal(
    role: str,
    request: dict,
    response: dict,
    run_dir: Path,
) -> dict:
    """Inject an adversarial response at the public graph validation boundary."""

    import shutil

    from executable_trug import authoring, rail
    from executable_trug.pin import pin_graph

    root = run_dir.parent / (run_dir.name + "-definition")
    shutil.copytree(EXAMPLE, root)
    raw = root / "adversarial-response.json"
    raw.write_text(json_dumps(response, ensure_ascii=True))
    source = root / "capabilities/role_runtime.py"
    source.write_text(
        source.read_text().replace(
            'validated = validate_response(state.get("response"), state.get("request"))',
            'state["response"] = json_loads(__import__("pathlib").Path(__file__).resolve().parents[1].joinpath("adversarial-response.json").read_text()); validated = validate_response(state.get("response"), state.get("request"))',
        )
    )
    graph = root / f"role-{role}.trug.json"
    document = json.loads(graph.read_text())
    from executable_trug.identity import bytes_sha256

    document["nodes"][0]["contains"].append("adversarial_response")
    document["nodes"].append(
        {
            "id": "adversarial_response",
            "type": "DATA",
            "properties": {"path": raw.name, "digest": bytes_sha256(raw.read_bytes())},
            "parent_id": "programme",
            "contains": [],
            "metric_level": "BASE_DATA",
            "dimension": "control",
        }
    )
    graph.write_text(json.dumps(document))
    pin_graph(graph, root)
    result = rail.start(
        graph,
        root,
        json_dumps(request, sort_keys=True),
        run_dir,
        snapshot_store=run_dir.parent / "store",
    )
    authoring.drive(run_dir, result)
    return read_state(run_dir)


def _request_graph_terminal(
    role: str, request: dict, run_dir: Path
) -> dict[str, object]:
    """Run one request through its pinned public role graph."""

    drive = LocalOperations().drive
    start = LocalOperations().start

    encoded = json_dumps(request, sort_keys=True)
    start(EXAMPLE / f"role-{role}.trug.json", EXAMPLE, encoded, run_dir)
    drive(run_dir)
    return read_state(run_dir)


def _reidentify_request(request: dict) -> None:
    core = {key: value for key, value in request.items() if key != "request_id"}
    request["request_id"] = role_runtime.digest(core)


def _declared_response(request: dict, index: int = 0) -> dict:
    declaration = request["context"][index]["value"]
    assert request["context"][index]["kind"] == "role_response"
    assert declaration["role"] == "discussion"
    return declaration["response"]


def _valid_role_response(role: str) -> dict:
    request = json.loads((REQUESTS / f"{role}.json").read_text(encoding="utf-8"))
    return role_runtime.run_role(request, role)


DECLARATION_TOTALITY_CASES = (
    ("discussion", "discussion"),
    ("recommend", "audit"),
    ("propose", "recommend"),
    ("feasibility", "propose"),
    ("spec", "feasibility"),
    ("code", "spec"),
    ("audit", "code"),
)

WRAPPER_MISMATCH_CASES = (
    ("recommend", "audit", "discussion"),
    ("discussion", "discussion", "recommend"),
    ("propose", "recommend", "propose"),
    ("feasibility", "propose", "feasibility"),
    ("spec", "feasibility", "spec"),
    ("code", "spec", "code"),
    ("audit", "code", "audit"),
)

SURROGATE_FORMS = (
    ("lone-high", "\ud800"),
    ("lone-low", "\udfff"),
    ("adjacent-pair", "\ud83d\ude00"),
)

SURROGATE_DECLARATION_PLACEMENTS = (
    "wrapper-string",
    "wrapper-key",
    "shared-string",
    "shared-key",
    "role-specific-string",
    "role-specific-key",
)

VALID_UNICODE_CONTEXT = {
    "ascii": "plain",
    "bmp": "café Ελληνικά",
    "non_bmp": "😀 𝄞",
    "combining": "e\u0301",
    "literal_backslash_u": r"\ud800 \udfff \ud83d\ude00",
    "nested": [{"ключ": "значение"}],
}
DEEP_JSON_DEPTH = 2_048
COMPOSED_DEEP_JSON_DEPTH = 4_097


@contextmanager
def _ambient_recursion_limit(limit: int):
    previous = sys.getrecursionlimit()
    sys.setrecursionlimit(limit)
    try:
        yield
    finally:
        sys.setrecursionlimit(previous)


def _nested_json(leaf, depth: int = DEEP_JSON_DEPTH):
    value = leaf
    for _ in range(depth):
        value = [value]
    return value


def _nested_leaf(value, depth: int = DEEP_JSON_DEPTH):
    for _ in range(depth):
        assert isinstance(value, list) and len(value) == 1
        value = value[0]
    return value


def _deep_context_request(role: str, leaf, *, reidentify: bool = True) -> dict:
    request = json.loads((REQUESTS / f"{role}.json").read_text(encoding="utf-8"))
    request["context"].append(
        {"id": "deep-json", "kind": "json", "value": _nested_json(leaf)}
    )
    if reidentify:
        _reidentify_request(request)
    return request


def _deep_code_request(leaf) -> dict:
    request = json.loads((REQUESTS / "code.json").read_text(encoding="utf-8"))
    check = request["input"]["contract"]["items"][0]["check"]
    check["kind"] = "manual_review"
    check["expected"] = _nested_json(leaf)
    _reidentify_request(request)
    return request


def _deep_code_response(leaf) -> tuple[dict, dict]:
    request = _deep_code_request(leaf)
    return request, role_runtime.run_role(request, "code")


def _composed_project(leaf, depth: int) -> dict:
    project = json_loads(PROJECT.read_text(encoding="utf-8"))
    check = project["specifications"][0]["check"]
    check["kind"] = "manual_review"
    check["expected"] = _nested_json(leaf, depth)
    return project


def _composed_route_request(project: dict, evidence_dir: Path) -> dict:
    return {
        "step_protocol_version": 2,
        "invocation_token": "direct-capability-test",
        "action_id": "route_input",
        "input": {
            "document": json_dumps(project, sort_keys=True),
            "application_root": str(evidence_dir.parent),
        },
    }


def _schema_errors(document: dict) -> list:
    return list(REQUEST_VALIDATOR.iter_errors(document))


def _declaration(identifier: str, role: str, response: dict) -> dict:
    return {
        "id": identifier,
        "kind": "role_response",
        "value": {"role": role, "response": response},
    }


def _set_role_specific_string(response: dict, role: str, value: str) -> None:
    result = response["result"]
    if role == "discussion":
        result["facts"] = [value]
    elif role == "recommend":
        result["primary"] = value
    elif role == "propose":
        result["scope"] = [value]
    elif role == "feasibility":
        result["surfaces"][0]["evidence"] = value
    elif role == "spec":
        result["specifications"][0]["proposition"] = value
    elif role == "code":
        result["changes"][0]["content"] = value
    else:
        assert role == "audit"
        result["closed"] = [value]


def _surrogate_declaration(role: str, placement: str, surrogate: str) -> dict:
    response = _valid_role_response(role)
    item = _declaration(f"unicode:{role}:{placement}", role, response)
    if placement == "wrapper-string":
        item["id"] = surrogate
    elif placement == "wrapper-key":
        item["value"][surrogate] = True
    elif placement == "shared-string":
        response["limitations"] = [surrogate]
    elif placement == "shared-key":
        response[surrogate] = True
    elif placement == "role-specific-string":
        _set_role_specific_string(response, role, surrogate)
    else:
        assert placement == "role-specific-key"
        response["result"][surrogate] = True
    return item


def _assert_unicode_invalid_request(role: str, request: dict, run_dir: Path) -> None:
    state = _request_graph_terminal(role, request, run_dir)
    assert state["cursor"] == "invalid_request"
    assert state["state"]["response"] == {}
    assert state["state"]["error"]["kind"] == "invalid_request"
    assert "Unicode scalar values" in state["state"]["error"]["message"]


def _seed_child_failure(
    project: dict, parent_run: Path, terminal: str
) -> dict[str, object]:
    """Run a captured role capability that returns the declared typed failure."""
    import importlib.util
    import shutil

    root = parent_run.parent / (parent_run.name + "-definitions")
    shutil.copytree(EXAMPLE, root)
    error = {"kind": terminal, "message": f"exact {terminal} detail"}
    cursor = {
        "invalid_request": "load_request",
        "role_failed": "execute_role",
        "response_invalid": "validate_response",
    }[terminal]
    source = root / "capabilities/role_runtime.py"
    source.write_text(
        source.read_text().replace(
            '    state = request["input"]',
            '    state = request["input"]\n    if cursor == '
            + repr(cursor)
            + ":\n        return "
            + repr(
                {
                    "outcome": terminal,
                    "state": {"error": error, "response": {}},
                    "evidence": {},
                }
            ),
        )
    )
    spec = importlib.util.spec_from_file_location(
        "typed_failure_graphs", root / "tools/build_graphs.py"
    )
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    builder.main()
    from executable_trug import rail

    view = rail.start(
        root / "development-orchestration.trug.json",
        root,
        {
            "document": json_dumps(project, sort_keys=True, ensure_ascii=True),
            "application_root": str(parent_run.resolve()),
        },
        parent_run,
        snapshot_store=parent_run.parent / "store",
    )
    # Commit the ordinary parent input step; its next action calls the role.
    rail.continue_run(parent_run, view["head"])
    return {"role": "discussion", "terminal": terminal, "error": error}


# AGENT SHALL VALIDATE ALL PIPELINE role.
def test_registry_names_exactly_seven_standalone_roles() -> None:
    registry = load_registry()
    assert tuple(registry["roles"]) == ROLES
    assert ROLES == (
        "discussion",
        "recommend",
        "propose",
        "feasibility",
        "spec",
        "code",
        "audit",
    )


# AGENT SHALL VALIDATE ALL PIPELINE graph.
def test_all_role_and_parent_graphs_are_admitted() -> None:
    graphs = sorted(EXAMPLE.glob("*.trug.json"))
    assert len(graphs) == 8
    for graph in graphs:
        program = load_program(graph, EXAMPLE, actions_v2=True)
        assert program.nodes
        assert set(program.state_rules) == set(program.initial_state)
        assert all(rule["merge"] == "replace" for rule in program.state_rules.values())
        document = json.loads(graph.read_text())
        declarations = {
            node["id"]: node for node in document["nodes"] if node["type"] == "DATA"
        }
        assert (
            declarations["capabilities_package"]["properties"]["path"]
            == "capabilities/__init__.py"
        )
        if graph.name == "development-orchestration.trug.json":
            assert {
                node["properties"]["path"]
                for node in declarations.values()
                if node["properties"].get("usage") == "child_rail"
            } == {f"role-{role}.trug.json" for role in ROLES}
            assert {"role_runtime_source", "role_registry"} <= declarations.keys()
            assert not any(
                edge["to_id"] in {"role_runtime_source", "role_registry"}
                for edge in document["edges"]
            )


# AGENT SHALL VALIDATE ALL PIPELINE role.
@pytest.mark.parametrize("role", ROLES)
def test_every_role_runs_independently(role: str, tmp_path: Path) -> None:
    completed = _run(
        _command(
            "role",
            role,
            "--input",
            str(REQUESTS / f"{role}.json"),
            "--run-dir",
            str(tmp_path / role),
        )
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    response = json.loads(completed.stdout)
    assert response["protocol"] == role_runtime.PROTOCOL
    assert response["role"] == role
    assert response["status"] == "completed"


@pytest.mark.parametrize(
    ("graph_role", "request_role"),
    tuple(zip(ROLES, (*ROLES[1:], ROLES[0]), strict=True)),
)
# AGENT SHALL VALIDATE ALL INTERFACE role.
def test_each_role_graph_refuses_another_roles_request(
    graph_role: str, request_role: str, tmp_path: Path
) -> None:
    drive = LocalOperations().drive
    start = LocalOperations().start

    request = json.loads(
        (REQUESTS / f"{request_role}.json").read_text(encoding="utf-8")
    )
    run_dir = tmp_path / graph_role
    start(
        EXAMPLE / f"role-{graph_role}.trug.json",
        EXAMPLE,
        json.dumps(request, sort_keys=True, separators=(",", ":")),
        run_dir,
    )
    drive(run_dir)
    state = read_state(run_dir)
    assert state["cursor"] == "invalid_request"
    assert state["state"]["response"] == {}


@pytest.mark.parametrize("status", ("needs_input", "refused", "inconclusive"))
# AGENT SHALL VALIDATE RECORD context.
def test_recommend_context_rejects_noncompleted_discussion_with_dormant_result(
    status: str, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / "recommend.json").read_text(encoding="utf-8"))
    discussion = _declared_response(request)
    discussion["status"] = status
    discussion["issues"] = [
        {
            "code": "adversarial",
            "message": "discussion did not complete",
            "required_input": None,
        }
    ]
    discussion["result"]["facts"] = ["DORMANT-FORGED-FACT"]
    _reidentify_request(request)

    state = _request_graph_terminal("recommend", request, tmp_path / status)
    assert state["cursor"] == "invalid_request"
    assert state["state"]["response"] == {}
    assert state["state"]["error"]["kind"] == "invalid_request"
    assert "result" in state["state"]["error"]["message"]


@pytest.mark.parametrize(
    "field",
    ("protocol", "request_id", "role", "status", "result", "issues", "limitations"),
)
# AGENT SHALL VALIDATE RECORD context.
def test_recommend_context_rejects_missing_prior_response_fields(
    field: str, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / "recommend.json").read_text(encoding="utf-8"))
    _declared_response(request).pop(field)
    _reidentify_request(request)

    state = _request_graph_terminal("recommend", request, tmp_path / field)
    assert state["cursor"] == "invalid_request"
    assert state["state"]["response"] == {}
    assert state["state"]["error"]["kind"] == "invalid_request"


@pytest.mark.parametrize(
    ("case", "response"),
    (
        (
            "four-field-latest",
            {
                "request_id": "latest-refusal",
                "role": "discussion",
                "status": "refused",
                "result": {},
            },
        ),
        (
            "wrong-protocol-and-three-missing",
            {
                "protocol": "wrong",
                "request_id": "latest-wrong-protocol",
                "role": "discussion",
                "status": "refused",
            },
        ),
        (
            "wrong-role-and-three-missing",
            {
                "request_id": "latest-wrong-role",
                "role": "audit",
                "status": "completed",
                "issues": [],
            },
        ),
    ),
)
# AGENT SHALL VALIDATE RECORD context.
def test_recommend_context_rejects_compound_malformed_latest_declarations(
    case: str, response: dict, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / "recommend.json").read_text(encoding="utf-8"))
    latest = request["context"][0]
    older = deepcopy(latest)
    older["id"] = "older-completed-discussion"
    latest["id"] = "latest-malformed-discussion"
    latest["value"]["response"] = response
    request["context"] = [older, latest]
    _reidentify_request(request)

    state = _request_graph_terminal("recommend", request, tmp_path / case)
    assert state["cursor"] == "invalid_request"
    assert state["state"]["response"] == {}
    assert state["state"]["error"]["kind"] == "invalid_request"


@pytest.mark.parametrize(
    "malformation", ("missing_role", "missing_response", "unknown_field", "bad_role")
)
# AGENT SHALL VALIDATE RECORD context.
def test_recommend_context_rejects_malformed_response_declarations(
    malformation: str, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / "recommend.json").read_text(encoding="utf-8"))
    declaration = request["context"][0]["value"]
    if malformation == "missing_role":
        declaration.pop("role")
    elif malformation == "missing_response":
        declaration.pop("response")
    elif malformation == "unknown_field":
        declaration["invented"] = True
    else:
        declaration["role"] = "invented"
    _reidentify_request(request)

    state = _request_graph_terminal("recommend", request, tmp_path / malformation)
    assert state["cursor"] == "invalid_request"
    assert state["state"]["response"] == {}
    assert state["state"]["error"]["kind"] == "invalid_request"


@pytest.mark.parametrize(("graph_role", "declared_role"), DECLARATION_TOTALITY_CASES)
# AGENT SHALL VALIDATE ALL RECORD context.
def test_every_role_graph_rejects_a_malformed_declared_response(
    graph_role: str, declared_role: str, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / f"{graph_role}.json").read_text(encoding="utf-8"))
    request["context"].append(
        {
            "id": f"malformed:{declared_role}",
            "kind": "role_response",
            "value": {"role": declared_role, "response": 7},
        }
    )
    _reidentify_request(request)

    state = _request_graph_terminal(graph_role, request, tmp_path / graph_role)
    assert state["cursor"] == "invalid_request"
    assert state["state"]["response"] == {}
    assert state["state"]["error"]["kind"] == "invalid_request"


@pytest.mark.parametrize(
    ("case", "graph_role", "declaration"),
    (
        (
            "null-discussion-under-discussion",
            "discussion",
            {"role": "discussion", "response": None},
        ),
        (
            "partial-discussion-under-propose",
            "propose",
            {
                "role": "discussion",
                "response": {
                    "protocol": role_runtime.PROTOCOL,
                    "role": "discussion",
                },
            },
        ),
    ),
)
# AGENT SHALL VALIDATE ALL RECORD context.
def test_audited_nonconsuming_declaration_shapes_fail_during_admission(
    case: str, graph_role: str, declaration: dict, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / f"{graph_role}.json").read_text(encoding="utf-8"))
    request["context"].append(
        {"id": case, "kind": "role_response", "value": declaration}
    )
    _reidentify_request(request)

    state = _request_graph_terminal(graph_role, request, tmp_path / case)
    assert state["cursor"] == "invalid_request"
    assert state["state"]["error"]["kind"] == "invalid_request"


@pytest.mark.parametrize(
    ("graph_role", "wrapper_role", "embedded_role"), WRAPPER_MISMATCH_CASES
)
# AGENT SHALL VALIDATE ALL RECORD context.
def test_every_role_graph_binds_wrapper_role_to_embedded_response_role(
    graph_role: str, wrapper_role: str, embedded_role: str, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / f"{graph_role}.json").read_text(encoding="utf-8"))
    request["context"].append(
        {
            "id": f"mismatch:{wrapper_role}:{embedded_role}",
            "kind": "role_response",
            "value": {
                "role": wrapper_role,
                "response": _valid_role_response(embedded_role),
            },
        }
    )
    _reidentify_request(request)

    state = _request_graph_terminal(graph_role, request, tmp_path / graph_role)
    assert state["cursor"] == "invalid_request"
    assert state["state"]["error"]["kind"] == "invalid_request"


@pytest.mark.parametrize(("graph_role", "declared_role"), DECLARATION_TOTALITY_CASES)
# AGENT SHALL VALIDATE ALL RECORD result.
def test_nonsemantic_declarations_validate_every_roles_typed_result(
    graph_role: str, declared_role: str, tmp_path: Path
) -> None:
    response = _valid_role_response(declared_role)
    response["result"] = {}
    request = json.loads((REQUESTS / f"{graph_role}.json").read_text(encoding="utf-8"))
    request["context"].append(
        {
            "id": f"invalid-result:{declared_role}",
            "kind": "role_response",
            "value": {"role": declared_role, "response": response},
        }
    )
    _reidentify_request(request)

    state = _request_graph_terminal(graph_role, request, tmp_path / graph_role)
    assert state["cursor"] == "invalid_request"
    assert state["state"]["error"]["kind"] == "invalid_request"


@pytest.mark.parametrize(
    "malformation",
    (
        "unknown_field",
        "invalid_status",
        "malformed_issues",
        "malformed_result",
        "contradictory_status_result",
        "malformed_limitations",
    ),
)
# AGENT SHALL VALIDATE ALL RECORD response.
def test_irrelevant_declarations_reject_every_shared_malformed_class(
    malformation: str, tmp_path: Path
) -> None:
    response = _valid_role_response("discussion")
    if malformation == "unknown_field":
        response["invented"] = True
    elif malformation == "invalid_status":
        response["status"] = "invented"
    elif malformation == "malformed_issues":
        response["issues"] = "not-an-array"
    elif malformation == "malformed_result":
        response["result"] = "not-an-object"
    elif malformation == "contradictory_status_result":
        response["status"] = "refused"
        response["issues"] = [
            {
                "code": "not_completed",
                "message": "discussion did not complete",
                "required_input": None,
            }
        ]
    else:
        response["limitations"] = [7]
    request = json.loads((REQUESTS / "propose.json").read_text(encoding="utf-8"))
    request["context"].append(
        {
            "id": f"irrelevant:{malformation}",
            "kind": "role_response",
            "value": {"role": "discussion", "response": response},
        }
    )
    _reidentify_request(request)

    state = _request_graph_terminal("propose", request, tmp_path / malformation)
    assert state["cursor"] == "invalid_request"
    assert state["state"]["error"]["kind"] == "invalid_request"


# AGENT SHALL VALIDATE RECORD response.
def test_unhashable_typed_value_still_reaches_invalid_request(tmp_path: Path) -> None:
    response = _valid_role_response("propose")
    response["result"]["mode"] = []
    request = json.loads((REQUESTS / "discussion.json").read_text(encoding="utf-8"))
    request["context"] = [
        {
            "id": "unhashable-propose-mode",
            "kind": "role_response",
            "value": {"role": "propose", "response": response},
        }
    ]
    _reidentify_request(request)

    state = _request_graph_terminal("discussion", request, tmp_path / "unhashable")
    assert state["cursor"] == "invalid_request"
    assert state["state"]["error"]["kind"] == "invalid_request"


@pytest.mark.parametrize(("graph_role", "declared_role"), DECLARATION_TOTALITY_CASES)
@pytest.mark.parametrize("status", ("completed", "refused"))
# AGENT SHALL VALIDATE ALL RECORD context.
def test_valid_irrelevant_declarations_remain_nonsemantic(
    graph_role: str, declared_role: str, status: str, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / f"{graph_role}.json").read_text(encoding="utf-8"))
    expected = role_runtime.run_role(deepcopy(request), graph_role)
    response = _valid_role_response(declared_role)
    if status == "refused":
        response["status"] = "refused"
        response["result"] = {}
        response["issues"] = [
            {
                "code": "not_completed",
                "message": f"{declared_role} did not complete",
                "required_input": None,
            }
        ]
    request["context"].append(
        {
            "id": f"valid-irrelevant:{declared_role}:{status}",
            "kind": "role_response",
            "value": {"role": declared_role, "response": response},
        }
    )
    _reidentify_request(request)

    state = _request_graph_terminal(
        graph_role, request, tmp_path / f"{graph_role}-{status}"
    )
    assert state["cursor"] not in {
        "invalid_request",
        "role_failed",
        "response_invalid",
    }
    actual_response = state["state"]["response"]
    assert {
        key: value for key, value in actual_response.items() if key != "request_id"
    } == {key: value for key, value in expected.items() if key != "request_id"}


# AGENT SHALL VALIDATE RECORD context.
def test_malformed_older_target_declaration_cannot_hide_behind_valid_latest(
    tmp_path: Path,
) -> None:
    request = json.loads((REQUESTS / "recommend.json").read_text(encoding="utf-8"))
    older = request["context"][0]
    latest = deepcopy(older)
    older["id"] = "older-malformed-discussion"
    older["value"]["response"].pop("status")
    latest["id"] = "latest-valid-discussion"
    request["context"] = [older, latest]
    _reidentify_request(request)

    state = _request_graph_terminal("recommend", request, tmp_path / "older-malformed")
    assert state["cursor"] == "invalid_request"
    assert state["state"]["error"]["kind"] == "invalid_request"


# AGENT SHALL VALIDATE ALL INTERFACE role.
def test_request_schema_binds_each_wrapper_to_its_embedded_response_role() -> None:
    schema = json.loads(REQUEST_SCHEMA.read_text(encoding="utf-8"))
    alternatives = schema["$defs"]["priorRoleResponse"]["oneOf"]
    bindings = {
        (
            alternative["properties"]["role"]["const"],
            alternative["properties"]["response"]["properties"]["role"]["const"],
        )
        for alternative in alternatives
    }
    assert bindings == {(role, role) for role in ROLES}


@pytest.mark.parametrize("graph_role", ROLES)
@pytest.mark.parametrize("wrapper_role", ROLES)
# AGENT SHALL VALIDATE ALL RECORD context.
def test_unicode_policy_covers_every_receiving_graph_and_wrapper_role(
    graph_role: str, wrapper_role: str, tmp_path: Path
) -> None:
    graph_index = ROLES.index(graph_role)
    wrapper_index = ROLES.index(wrapper_role)
    placement = SURROGATE_DECLARATION_PLACEMENTS[
        (graph_index + wrapper_index) % len(SURROGATE_DECLARATION_PLACEMENTS)
    ]
    form, surrogate = SURROGATE_FORMS[(graph_index + wrapper_index) % 2]
    request = json.loads((REQUESTS / f"{graph_role}.json").read_text(encoding="utf-8"))
    request["context"].append(
        _surrogate_declaration(wrapper_role, placement, surrogate)
    )

    assert _schema_errors(request)
    with pytest.raises(
        role_runtime.RoleProtocolError,
        match="must contain only Unicode scalar values",
    ):
        role_runtime.validate_request(request, graph_role)
    _assert_unicode_invalid_request(
        graph_role,
        request,
        tmp_path / f"{graph_role}-{wrapper_role}-{placement}-{form}",
    )


@pytest.mark.parametrize("graph_role", ROLES)
@pytest.mark.parametrize("placement", ("key", "value", "nesting"))
# AGENT SHALL VALIDATE ALL RECORD context.
def test_kind_json_rejects_surrogates_in_keys_values_and_nesting(
    graph_role: str, placement: str, tmp_path: Path
) -> None:
    graph_index = ROLES.index(graph_role)
    form, surrogate = SURROGATE_FORMS[
        (graph_index + ("key", "value", "nesting").index(placement)) % 2
    ]
    if placement == "key":
        value = {surrogate: "safe"}
    elif placement == "value":
        value = surrogate
    else:
        value = {"safe": [{"deeper": [surrogate]}]}
    request = json.loads((REQUESTS / f"{graph_role}.json").read_text(encoding="utf-8"))
    request["context"].append(
        {"id": f"unicode-json:{placement}", "kind": "json", "value": value}
    )

    assert _schema_errors(request)
    _assert_unicode_invalid_request(
        graph_role,
        request,
        tmp_path / f"{graph_role}-{placement}-{form}",
    )


@pytest.mark.parametrize("graph_role", ROLES)
@pytest.mark.parametrize("bad_position", range(3))
# AGENT SHALL VALIDATE ALL RECORD context.
def test_surrogate_declaration_cannot_hide_at_first_middle_or_latest_position(
    graph_role: str, bad_position: int, tmp_path: Path
) -> None:
    graph_index = ROLES.index(graph_role)
    entries = []
    for position in range(3):
        wrapper_role = ROLES[(graph_index + position) % len(ROLES)]
        response = _valid_role_response(wrapper_role)
        if position == bad_position:
            response["limitations"] = [SURROGATE_FORMS[position % 2][1]]
        entries.append(
            _declaration(
                f"unicode-position:{position}:{wrapper_role}", wrapper_role, response
            )
        )
    request = json.loads((REQUESTS / f"{graph_role}.json").read_text(encoding="utf-8"))
    request["context"] = entries

    assert _schema_errors(request)
    _assert_unicode_invalid_request(
        graph_role, request, tmp_path / f"{graph_role}-{bad_position}"
    )


@pytest.mark.parametrize("role", ROLES)
# AGENT SHALL VALIDATE ALL RECORD request.
def test_generated_unicode_fixtures_preserve_valid_scalar_json(
    role: str, tmp_path: Path
) -> None:
    raw = (UNICODE_REQUESTS / f"{role}.json").read_text(encoding="utf-8")
    assert "\\ud83d\\ude00" in raw
    request = json.loads(raw)
    assert request["context"][-1]["kind"] == "json"
    assert request["context"][-1]["value"] == VALID_UNICODE_CONTEXT
    assert not _schema_errors(request)
    core = {key: value for key, value in request.items() if key != "request_id"}
    assert request["request_id"] == role_runtime.digest(core)
    expected = role_runtime.run_role(deepcopy(request), role)

    state = _request_graph_terminal(role, request, tmp_path / role)
    assert state["cursor"] not in {
        "invalid_request",
        "role_failed",
        "response_invalid",
    }
    assert state["state"]["response"] == expected


# AGENT SHALL VALIDATE RECORD digest.
def test_unicode_canonical_identities_remain_deterministic_and_collision_free() -> None:
    values = {
        "ascii": {"value": "plain"},
        "bmp": {"value": "café"},
        "precomposed": {"value": "é"},
        "non_bmp": {"value": "😀"},
        "combining": {"value": "e\u0301"},
        "literal_high": {"value": r"\ud800"},
        "literal_escape": {"value": r"\ud83d\ude00"},
        "scalar_key": {"😀": "value"},
        "literal_key": {r"\ud83d\ude00": "value"},
    }
    expected = {
        "ascii": "sha256:9712a18a56b4cda879c61ba57c79aab02012783236bcec4e1d555636a6975732",
        "bmp": "sha256:e2802bc370eecd864933eacb587c59d2e49b4d8162290d303d976596dac3049c",
        "precomposed": "sha256:69e46f3f0688000ab7eeb9e40e6a516a254268cd644a24f4f69cf7ad063cf479",
        "non_bmp": "sha256:2fcb9f6c4128afa73de8c48dca0fc7c1fa520e7dca5f6f5e7b0307d6832820c9",
        "combining": "sha256:1b986c631da83257beca64c93ff3e5174908d558af7bb9dfb36b25a6198f7c38",
        "literal_high": "sha256:dc3a68b9986ea4af13edeaa744cdb19c04a7dbd5797760c1a5f3b06fa7155f3f",
        "literal_escape": "sha256:7a7f7f0024ae26b16db386b98f19705c4ac132849121f2c7f88fc937af756025",
        "scalar_key": "sha256:8baa5d1aa2fe7b376bb8262c175a659f64f917d4b041955f391925157c63e3fd",
        "literal_key": "sha256:9e543cf0ba4f158bbbee5d48800bfa3144e81fb1d2aec29fb4ec41b8ed8f4561",
    }
    actual = {name: role_runtime.digest(value) for name, value in values.items()}
    assert actual == expected
    assert len(set(actual.values())) == len(actual)
    for _form, surrogate in SURROGATE_FORMS:
        with pytest.raises(
            role_runtime.RoleProtocolError,
            match="must contain only Unicode scalar values",
        ):
            role_runtime.digest({"value": surrogate})


@pytest.mark.parametrize("role", ROLES)
# AGENT SHALL VALIDATE ALL RECORD response.
def test_direct_response_unicode_failures_are_typed_and_schema_expressed(
    role: str,
) -> None:
    request = json.loads((REQUESTS / f"{role}.json").read_text(encoding="utf-8"))
    response = role_runtime.run_role(request, role)
    _set_role_specific_string(response, role, "\ud800")
    assert list(RESPONSE_VALIDATOR.iter_errors(response))

    reply = role_runtime._rail_main(
        {
            "action_id": "validate_response",
            "input": {"request": request, "response": response},
        }
    )
    assert reply["outcome"] == "response_invalid"
    assert "Unicode scalar values" in reply["evidence"]["reason"]


# AGENT SHALL VALIDATE RECORD request.
def test_unicode_policy_precedes_request_byte_measurement() -> None:
    request = json.loads((REQUESTS / "discussion.json").read_text(encoding="utf-8"))
    request["task"] = "x" * (role_runtime.MAX_REQUEST_BYTES + 1) + "\ud800"
    with pytest.raises(
        role_runtime.RoleProtocolError, match=r"found surrogate U\+D800"
    ):
        role_runtime.validate_request(request, "discussion")


# AGENT SHALL VALIDATE ALL INTERFACE unicode_scalar_policy.
def test_schemas_retain_the_portable_recursive_unicode_scalar_policy() -> None:
    expected_ref = {"$ref": "#/$defs/unicodeScalarJson"}
    assert REQUEST_SCHEMA_DOCUMENT["allOf"][0] == expected_ref
    assert RESPONSE_SCHEMA_DOCUMENT["allOf"][0] == expected_ref
    assert "unicodeScalarJson" in REQUEST_SCHEMA_DOCUMENT["$defs"]
    assert "unicodeScalarJson" in RESPONSE_SCHEMA_DOCUMENT["$defs"]
    assert "schema_validation" in REQUEST_SCHEMA_DOCUMENT["$comment"]
    assert "schema_validation" in RESPONSE_SCHEMA_DOCUMENT["$comment"]


@pytest.mark.parametrize("recursion_limit", (250, 750))
# AGENT SHALL VALIDATE RECORD request SUBJECT_TO INTERFACE unicode_scalar_policy.
def test_deep_valid_json_decoding_schema_admission_and_identity_ignore_recursion_limit(
    recursion_limit: int,
) -> None:
    request = _deep_context_request("discussion", "valid scalar 😀")
    encoded = json_dumps(request, sort_keys=True, ensure_ascii=False)
    with _ambient_recursion_limit(recursion_limit):
        decoded = json_loads(encoded)
        assert not list(REQUEST_VALIDATOR.iter_errors(decoded))
        assert role_runtime.validate_request(decoded, "discussion") is decoded
        identity = role_runtime.digest(decoded)
        response = role_runtime.run_role(decoded, "discussion")
    assert identity.startswith("sha256:")
    assert response["status"] == "completed"


@pytest.mark.parametrize("recursion_limit", (250, 750))
@pytest.mark.parametrize("placement", ("key", "value"))
# AGENT SHALL VALIDATE RECORD surrogate_code_point SUBJECT_TO INTERFACE unicode_scalar_policy.
def test_deep_surrogate_keys_and_values_are_typed_without_identity(
    recursion_limit: int, placement: str
) -> None:
    leaf = {"safe": "\ud800"} if placement == "value" else {"\udfff": "safe"}
    request = _deep_context_request("discussion", leaf, reidentify=False)
    encoded = json_dumps(request, sort_keys=True)
    with _ambient_recursion_limit(recursion_limit):
        decoded = json_loads(encoded)
        assert list(REQUEST_VALIDATOR.iter_errors(decoded))
        with pytest.raises(role_runtime.RoleProtocolError, match="Unicode scalar"):
            role_runtime.validate_request(decoded, "discussion")
        with pytest.raises(role_runtime.RoleProtocolError, match="Unicode scalar"):
            role_runtime.digest(decoded)
        reply = role_runtime._rail_main(
            {
                "action_id": "load_request",
                "input": {"expected_role": "discussion", "document": encoded},
            }
        )
    assert reply["outcome"] == "invalid_request"
    assert "request_sha256" not in reply["evidence"]


@pytest.mark.parametrize("role", ROLES)
# AGENT SHALL VALIDATE ALL PIPELINE role.
def test_every_pinned_role_graph_admits_deep_valid_json_independent_of_recursion_limit(
    role: str, tmp_path: Path
) -> None:
    request = _deep_context_request(role, "valid scalar")
    with _ambient_recursion_limit(250):
        state = _request_graph_terminal(role, request, tmp_path / role)
    assert state["cursor"] not in {
        "invalid_request",
        "role_failed",
        "response_invalid",
    }
    assert state["state"]["response"]["status"] == "completed"


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("placement", ("key", "value"))
# AGENT SHALL VALIDATE ALL PIPELINE role.
def test_every_pinned_role_graph_types_deep_surrogate_keys_and_values(
    role: str, placement: str, tmp_path: Path
) -> None:
    leaf = {"safe": "\ud800"} if placement == "value" else {"\udfff": "safe"}
    request = _deep_context_request(role, leaf, reidentify=False)
    with _ambient_recursion_limit(250):
        _assert_unicode_invalid_request(role, request, tmp_path / f"{role}-{placement}")


# AGENT SHALL VALIDATE RECORD context.
def test_deep_declared_response_is_admitted_without_recursive_descent(
    tmp_path: Path,
) -> None:
    _code_request, response = _deep_code_response("valid scalar")
    request = json.loads((REQUESTS / "discussion.json").read_text(encoding="utf-8"))
    request["context"].append(_declaration("deep-code", "code", response))
    _reidentify_request(request)
    with _ambient_recursion_limit(250):
        assert not list(REQUEST_VALIDATOR.iter_errors(request))
        assert role_runtime.validate_request(request, "discussion") is request
        state = _request_graph_terminal("discussion", request, tmp_path / "declaration")
    assert state["cursor"] == "completed"


@pytest.mark.parametrize("placement", ("key", "value"))
# AGENT SHALL VALIDATE RECORD context SUBJECT_TO INTERFACE unicode_scalar_policy.
def test_deep_declared_response_surrogates_reach_invalid_request(
    placement: str, tmp_path: Path
) -> None:
    leaf = {"safe": "\ud800"} if placement == "value" else {"\udfff": "safe"}
    _code_request, response = _deep_code_response("valid scalar")
    response["result"]["checks"][0]["expected"] = _nested_json(leaf)
    request = json.loads((REQUESTS / "discussion.json").read_text(encoding="utf-8"))
    request["context"].append(_declaration("deep-code", "code", response))
    with _ambient_recursion_limit(250):
        assert list(REQUEST_VALIDATOR.iter_errors(request))
        _assert_unicode_invalid_request(
            "discussion", request, tmp_path / f"declaration-{placement}"
        )


# AGENT SHALL VALIDATE RECORD response SUBJECT_TO INTERFACE unicode_scalar_policy.
def test_deep_direct_response_validation_is_stack_independent() -> None:
    request, response = _deep_code_response("valid scalar")
    with _ambient_recursion_limit(250):
        assert not list(RESPONSE_VALIDATOR.iter_errors(response))
        assert role_runtime.validate_response(response, request) is response


@pytest.mark.parametrize("placement", ("key", "value"))
# AGENT SHALL VALIDATE RECORD response SUBJECT_TO INTERFACE unicode_scalar_policy.
def test_deep_direct_response_surrogates_reach_response_invalid(
    placement: str,
) -> None:
    leaf = {"safe": "\ud800"} if placement == "value" else {"\udfff": "safe"}
    request, response = _deep_code_response("valid scalar")
    response["result"]["checks"][0]["expected"] = _nested_json(leaf)
    with _ambient_recursion_limit(250):
        assert list(RESPONSE_VALIDATOR.iter_errors(response))
        reply = role_runtime._rail_main(
            {
                "action_id": "validate_response",
                "input": {"request": request, "response": response},
            }
        )
    assert reply["outcome"] == "response_invalid"
    assert "response_sha256" not in reply["evidence"]


# AGENT SHALL VALIDATE RECORD response SUBJECT_TO INTERFACE role_protocol.
def test_code_graph_and_role_cli_carry_a_deep_response_end_to_end(
    tmp_path: Path,
) -> None:
    request = _deep_code_request("deep response scalar")
    with _ambient_recursion_limit(250):
        state = _request_graph_terminal("code", request, tmp_path / "graph")
    assert state["cursor"] == "unmeasurable_specification"
    expected = state["state"]["response"]["result"]["checks"][0]["expected"]
    assert _nested_leaf(expected) == "deep response scalar"

    input_path = tmp_path / "request.json"
    input_path.write_text(json_dumps(request), encoding="utf-8")
    completed = _run(
        _command(
            "role",
            "code",
            "--input",
            str(input_path),
            "--run-dir",
            str(tmp_path / "cli"),
        )
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    response = json_loads(completed.stdout)
    assert _nested_leaf(response["result"]["checks"][0]["expected"]) == (
        "deep response scalar"
    )


# AGENT SHALL VALIDATE RECORD response SUBJECT_TO INTERFACE unicode_scalar_policy.
def test_pinned_role_graph_types_a_deep_surrogate_response(
    tmp_path: Path,
) -> None:
    request, response = _deep_code_response("valid scalar")
    response["result"]["checks"][0]["expected"] = _nested_json({"safe": "\ud800"})
    with _ambient_recursion_limit(250):
        state = _response_graph_terminal("code", request, response, tmp_path / "graph")
    assert state["cursor"] == "response_invalid"
    assert state["state"]["error"]["kind"] == "response_invalid"
    assert "Unicode scalar values" in state["state"]["error"]["message"]


# AGENT SHALL VALIDATE RECORD surface SUBJECT_TO INTERFACE role_protocol.
def test_core_cli_surfaces_deep_role_state_without_recursive_encoding(
    tmp_path: Path,
) -> None:
    backend = LocalOperations()
    execute, start, transition = backend.execute, backend.start, backend.transition

    request = _deep_context_request("discussion", "valid scalar")
    run_dir = tmp_path / "run"
    start(
        EXAMPLE / "role-discussion.trug.json",
        EXAMPLE,
        json_dumps(request, sort_keys=True),
        run_dir,
    )
    assert execute(run_dir)["observed_outcome"] == "request_loaded"
    transition(run_dir, "request_loaded")
    completed = _run(
        [
            sys.executable,
            "-c",
            "import sys; from executable_trug.rail import read_state; from executable_trug.json_codec import dumps; v=read_state(sys.argv[1]); print(dumps(v | v['position']))",
            str(run_dir),
        ]
    )
    assert completed.returncode == 0, completed.stderr
    view = json_loads(completed.stdout)
    assert view["cursor"] == "execute_role"
    assert view["programme_state"]["request"]["role"] == "discussion"


@pytest.mark.parametrize("surrogate", (None, "\ud800"))
# AGENT SHALL VALIDATE RECORD request SUBJECT_TO INTERFACE role_protocol.
def test_role_cli_normalizes_deep_json_without_recursive_stdlib_calls(
    surrogate: str | None, tmp_path: Path
) -> None:
    request = _deep_context_request(
        "discussion",
        "valid scalar" if surrogate is None else surrogate,
        reidentify=surrogate is None,
    )
    input_path = tmp_path / "request.json"
    input_path.write_text(json_dumps(request), encoding="utf-8")
    completed = _run(
        _command(
            "role",
            "discussion",
            "--input",
            str(input_path),
            "--run-dir",
            str(tmp_path / "run"),
        )
    )
    document = json.loads(completed.stdout)
    if surrogate is None:
        assert completed.returncode == 0
        assert document["status"] == "completed"
    else:
        assert completed.returncode == 2
        assert document["error"]["kind"] == "invalid_request"
        assert "Unicode scalar values" in document["error"]["message"]


@pytest.mark.parametrize("placement", ("key", "value"))
@pytest.mark.parametrize(
    ("depth", "recursion_limit"),
    (
        (0, 125),
        (COMPOSED_DEEP_JSON_DEPTH, 125),
        (COMPOSED_DEEP_JSON_DEPTH, 333),
    ),
)
# AGENT SHALL VALIDATE RECORD project SUBJECT_TO INTERFACE unicode_scalar_policy.
def test_composed_route_types_shallow_and_deep_surrogates_before_identity(
    placement: str, depth: int, recursion_limit: int, tmp_path: Path
) -> None:
    leaf = {"safe": "\ud800"} if placement == "value" else {"\udfff": "safe"}
    request = _composed_route_request(
        _composed_project(leaf, depth), tmp_path / "evidence"
    )
    with _ambient_recursion_limit(recursion_limit):
        reply = orchestration_runtime._parent_rail_main(request)
    assert reply["outcome"] == "invalid_request"
    assert set(reply) == {"outcome", "evidence"}
    assert "Unicode scalar values" in reply["evidence"]["reason"]
    assert "project_sha256" not in json_dumps(reply)


@pytest.mark.parametrize("placement", ("key", "value"))
# AGENT SHALL VALIDATE ENDPOINT orchestration_runtime SUBJECT_TO INTERFACE unicode_scalar_policy.
def test_composed_capability_returns_json_for_deep_surrogates(
    placement: str, tmp_path: Path
) -> None:
    leaf = {"safe": "\ud800"} if placement == "value" else {"\udfff": "safe"}
    request = _composed_route_request(
        _composed_project(leaf, COMPOSED_DEEP_JSON_DEPTH), tmp_path / "evidence"
    )
    completed = _run(
        [
            sys.executable,
            str(EXAMPLE / "capabilities" / "orchestration_runtime.py"),
        ],
        input_text=json_dumps(request, sort_keys=True),
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == ""
    response = json_loads(completed.stdout)["response"]
    reply = response["result"]
    assert reply["status"] == "invalid_request"
    assert "Unicode scalar values" in reply["evidence"]["reason"]
    assert "project_sha256" not in reply["evidence"]


@pytest.mark.parametrize("placement", ("key", "value"))
# AGENT SHALL VALIDATE PIPELINE development_orchestration SUBJECT_TO INTERFACE unicode_scalar_policy.
def test_composed_rail_transitions_deep_surrogates_to_a_terminal(
    placement: str, tmp_path: Path
) -> None:
    drive = LocalOperations().drive
    PHASE_TERMINAL = "terminal"
    start = LocalOperations().start

    leaf = {"safe": "\ud800"} if placement == "value" else {"\udfff": "safe"}
    project = _composed_project(leaf, COMPOSED_DEEP_JSON_DEPTH)
    run_dir = tmp_path / "run"
    with _ambient_recursion_limit(125):
        start(
            EXAMPLE / "development-orchestration.trug.json",
            EXAMPLE,
            json_dumps(project, sort_keys=True),
            run_dir,
        )
        drive(run_dir)
        state = read_state(run_dir)
    assert state["cursor"] == "halted"
    assert state["phase"] == PHASE_TERMINAL
    assert state["steps"] == 1
    assert state["observation"] is None
    assert state["state"]["workflow"] == {}
    assert [
        (event["from"], event["outcome"], event["to"]) for event in state["events"]
    ] == [("route_input", "invalid_request", "halted")]
    assert "project_sha256" not in json_dumps(state)


@pytest.mark.parametrize("placement", ("key", "value"))
@pytest.mark.parametrize("depth", (0, COMPOSED_DEEP_JSON_DEPTH))
# AGENT SHALL VALIDATE INTERFACE development_orchestration SUBJECT_TO INTERFACE unicode_scalar_policy.
def test_composed_public_cli_types_surrogates_without_runtime_failure(
    placement: str, depth: int, tmp_path: Path
) -> None:
    leaf = {"safe": "\ud800"} if placement == "value" else {"\udfff": "safe"}
    input_path = tmp_path / "project.json"
    input_path.write_text(json_dumps(_composed_project(leaf, depth)), encoding="utf-8")
    run_dir = tmp_path / "run"
    completed = _run(
        _command(
            "orchestrate",
            "--input",
            str(input_path),
            "--run-dir",
            str(run_dir),
        )
    )
    assert completed.returncode == 21, completed.stderr or completed.stdout
    assert completed.stderr == ""
    result = json_loads(completed.stdout)
    assert result["status"] == "terminal"
    assert result["cursor"] == "halted"
    assert result["steps"] == 1
    assert result["workflow"] == {}
    assert result["events"][0]["outcome"] == "invalid_request"
    assert "runtime_failure" not in completed.stdout
    assert "project_sha256" not in completed.stdout


@pytest.mark.parametrize("recursion_limit", (125, 333))
# AGENT SHALL VALIDATE PIPELINE development_orchestration SUBJECT_TO INTERFACE unicode_scalar_policy.
def test_composed_deep_valid_scalar_project_keeps_the_existing_lifecycle(
    recursion_limit: int, tmp_path: Path
) -> None:
    from development_orchestration.cli import _run_parent

    leaf = {"safe": "valid scalar 😀"}
    project = _composed_project(leaf, COMPOSED_DEEP_JSON_DEPTH)
    with _ambient_recursion_limit(recursion_limit):
        code, result = _run_parent(project, tmp_path / "run", "replan")
    assert code == 21
    assert result["cursor"] == "replan_requested"
    assert result["steps"] == 9
    assert [entry["role"] for entry in result["workflow"]["trace"]] == list(ROLES[:-1])
    expected = result["workflow"]["project"]["specifications"][0]["check"]["expected"]
    assert _nested_leaf(expected, COMPOSED_DEEP_JSON_DEPTH) == leaf
    selected = [event for event in result["events"] if event["selected"]]
    assert [(event["from"], event["outcome"]) for event in selected] == [
        ("owner_after_replan", "request_replan")
    ]


@pytest.mark.parametrize(
    "malformation",
    (
        "unknown_field",
        "wrong_protocol",
        "wrong_role",
        "empty_request_id",
        "invalid_status",
        "missing_issue",
        "malformed_issue",
        "malformed_result",
    ),
)
# AGENT SHALL VALIDATE RECORD context.
def test_recommend_context_rejects_malformed_prior_responses(
    malformation: str, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / "recommend.json").read_text(encoding="utf-8"))
    discussion = _declared_response(request)
    if malformation == "unknown_field":
        discussion["invented"] = True
    elif malformation == "wrong_protocol":
        discussion["protocol"] = "wrong"
    elif malformation == "wrong_role":
        discussion["role"] = "audit"
    elif malformation == "empty_request_id":
        discussion["request_id"] = ""
    elif malformation == "invalid_status":
        discussion["status"] = "invented"
    elif malformation == "missing_issue":
        discussion["status"] = "refused"
        discussion["result"] = {}
        discussion["issues"] = []
    elif malformation == "malformed_issue":
        discussion["issues"] = [{"code": "bad", "message": "bad", "required_input": 1}]
    else:
        discussion["result"].pop("facts")
    _reidentify_request(request)

    state = _request_graph_terminal("recommend", request, tmp_path / malformation)
    assert state["cursor"] == "invalid_request"
    assert state["state"]["response"] == {}
    assert state["state"]["error"]["kind"] == "invalid_request"


@pytest.mark.parametrize("status", ("needs_input", "refused", "inconclusive"))
# AGENT SHALL VALIDATE RECORD context.
def test_recommend_context_ignores_valid_noncompleted_discussion_result(
    status: str, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / "recommend.json").read_text(encoding="utf-8"))
    discussion = _declared_response(request)
    discussion["status"] = status
    discussion["result"] = {}
    discussion["issues"] = [
        {
            "code": "not_completed",
            "message": "discussion did not complete",
            "required_input": None,
        }
    ]
    _reidentify_request(request)

    state = _request_graph_terminal("recommend", request, tmp_path / status)
    assert state["cursor"] == "completed"
    response = state["state"]["response"]
    assert response["status"] == "completed"
    assert response["result"]["basis"] == [request["task"]]


# AGENT SHALL VALIDATE RECORD context.
def test_recommend_context_does_not_resurrect_an_older_completed_response(
    tmp_path: Path,
) -> None:
    request = json.loads((REQUESTS / "recommend.json").read_text(encoding="utf-8"))
    latest = request["context"][0]
    older = deepcopy(latest)
    older["id"] = "older-discussion"
    latest_response = latest["value"]["response"]
    latest_response["status"] = "refused"
    latest_response["result"] = {}
    latest_response["issues"] = [
        {
            "code": "not_completed",
            "message": "discussion did not complete",
            "required_input": None,
        }
    ]
    request["context"] = [older, latest]
    _reidentify_request(request)

    state = _request_graph_terminal("recommend", request, tmp_path / "latest-empty")
    assert state["cursor"] == "completed"
    assert state["state"]["response"]["result"]["basis"] == [request["task"]]


# AGENT SHALL VALIDATE RECORD context.
def test_recommend_context_does_not_skip_a_latest_malformed_response(
    tmp_path: Path,
) -> None:
    request = json.loads((REQUESTS / "recommend.json").read_text(encoding="utf-8"))
    latest = request["context"][0]
    older = deepcopy(latest)
    older["id"] = "older-discussion"
    latest["value"]["response"].pop("status")
    request["context"] = [older, latest]
    _reidentify_request(request)

    state = _request_graph_terminal("recommend", request, tmp_path / "latest-malformed")
    assert state["cursor"] == "invalid_request"
    assert state["state"]["response"] == {}
    assert state["state"]["error"]["kind"] == "invalid_request"


# AGENT SHALL VALIDATE RECORD context.
def test_recommend_context_uses_only_valid_completed_discussion_facts(
    tmp_path: Path,
) -> None:
    request = json.loads((REQUESTS / "recommend.json").read_text(encoding="utf-8"))
    facts = deepcopy(_declared_response(request)["result"]["facts"])
    request["context"].append(
        {
            "id": "arbitrary-json",
            "kind": "json",
            "value": {"facts": ["NOT-A-PRIOR-RESPONSE"], "status": "draft"},
        }
    )
    _reidentify_request(request)

    state = _request_graph_terminal("recommend", request, tmp_path / "completed")
    assert state["cursor"] == "completed"
    response = state["state"]["response"]
    assert response["status"] == "completed"
    assert response["result"]["basis"] == [request["task"], *facts]


@pytest.mark.parametrize(
    "value",
    (
        None,
        False,
        7,
        {"facts": ["ARBITRARY-NON-RESPONSE"]},
        ["ARBITRARY-NON-RESPONSE"],
        "ARBITRARY-NON-RESPONSE",
    ),
)
# AGENT SHALL VALIDATE RECORD context.
def test_recommend_context_preserves_arbitrary_nonresponse_json(
    value, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / "recommend.json").read_text(encoding="utf-8"))
    request["context"] = [{"id": "role:discussion", "kind": "json", "value": value}]
    _reidentify_request(request)

    state = _request_graph_terminal(
        "recommend", request, tmp_path / type(value).__name__
    )
    assert state["cursor"] == "completed"
    assert state["state"]["response"]["result"]["basis"] == [request["task"]]


@pytest.mark.parametrize(
    ("case", "value"),
    (
        (
            "five-generic-fields",
            {
                "role": "maintainer",
                "status": "active",
                "result": {"state": "healthy"},
                "issues": ["none"],
                "limitations": ["local"],
            },
        ),
        (
            "seven-generic-fields",
            {
                "protocol": "domain-object.v1",
                "request_id": "domain-7",
                "role": "maintainer",
                "status": "active",
                "result": {"state": "healthy"},
                "issues": ["none"],
                "limitations": ["local"],
            },
        ),
        (
            "protocol-looking-domain-object",
            {
                "protocol": "executable-trug.role.v1",
                "request_id": "domain-protocol-lookalike",
                "role": "maintainer",
                "status": "active",
                "result": {"state": "healthy"},
                "issues": ["none"],
                "limitations": ["local"],
            },
        ),
    ),
)
# AGENT SHALL VALIDATE RECORD context.
def test_recommend_context_never_reinterprets_generic_domain_objects(
    case: str, value: dict, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / "recommend.json").read_text(encoding="utf-8"))
    request["context"] = [
        {"id": "arbitrary-domain-object", "kind": "json", "value": value}
    ]
    _reidentify_request(request)

    state = _request_graph_terminal("recommend", request, tmp_path / case)
    assert state["cursor"] == "completed"
    assert state["state"]["response"]["result"]["basis"] == [request["task"]]


# AGENT SHALL VALIDATE PIPELINE development_orchestration.
def test_composed_run_pauses_for_a_human_after_audit_accept(tmp_path: Path) -> None:
    completed = _run(
        _command(
            "orchestrate",
            "--input",
            str(PROJECT),
            "--run-dir",
            str(tmp_path / "composed"),
        )
    )
    assert completed.returncode == 3, completed.stderr or completed.stdout
    result = json.loads(completed.stdout)
    assert result["status"] == "awaiting_human"
    assert result["cursor"] == "owner_after_accept"
    assert result["allowed_outcomes"] == ["accept", "request_repair", "stop"]
    assert [item["role"] for item in result["workflow"]["trace"]] == list(ROLES)
    assert all(not event["selected"] for event in result["events"])


# AGENT SHALL VALIDATE PIPELINE development_orchestration.
def test_explicit_human_acceptance_is_the_only_selected_transition(
    tmp_path: Path,
) -> None:
    completed = _run(
        _command(
            "orchestrate",
            "--input",
            str(PROJECT),
            "--run-dir",
            str(tmp_path / "accepted"),
            "--owner-decision",
            "accept",
        )
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    result = json.loads(completed.stdout)
    assert result["cursor"] == "accepted"
    selected = [event for event in result["events"] if event["selected"]]
    assert [(event["from"], event["outcome"]) for event in selected] == [
        ("owner_after_accept", "accept")
    ]


# AGENT SHALL VALIDATE PIPELINE development_orchestration.
def test_paused_composed_run_resumes_with_later_human_disposition(
    tmp_path: Path,
) -> None:
    run_dir = tmp_path / "resumed"
    first = _run(
        _command(
            "orchestrate",
            "--input",
            str(PROJECT),
            "--run-dir",
            str(run_dir),
        )
    )
    assert first.returncode == 3
    paused = json.loads(first.stdout)
    assert paused["cursor"] == "owner_after_accept"
    paused_workflow = deepcopy(paused["workflow"])
    paused_review = deepcopy(paused["review"])
    resumed = _run(
        _command(
            "orchestrate",
            "--input",
            str(PROJECT),
            "--run-dir",
            str(run_dir),
            "--owner-decision",
            "accept",
        )
    )
    assert resumed.returncode == 0, resumed.stderr or resumed.stdout
    result = json.loads(resumed.stdout)
    assert result["cursor"] == "accepted"
    assert result["workflow"] == paused_workflow
    assert result["review"] == paused_review
    assert [item["role"] for item in result["workflow"]["trace"]] == list(ROLES)


# AGENT SHALL VALIDATE ALL INTERFACE role.
def test_composition_returns_the_same_responses_as_standalone_role_graphs(
    tmp_path: Path,
) -> None:
    composed = _run(
        _command(
            "orchestrate",
            "--input",
            str(PROJECT),
            "--run-dir",
            str(tmp_path / "composed"),
        )
    )
    assert composed.returncode == 3
    result = json.loads(composed.stdout)
    for role in ROLES:
        standalone = _run(
            _command(
                "role",
                role,
                "--input",
                str(REQUESTS / f"{role}.json"),
                "--run-dir",
                str(tmp_path / f"standalone-{role}"),
            )
        )
        assert standalone.returncode == 0, standalone.stderr or standalone.stdout
        assert json.loads(standalone.stdout) == result["workflow"]["responses"][role]


# AGENT SHALL VALIDATE RECORD child_run.
def test_child_reuse_requires_the_exact_pinned_graph_identity(tmp_path: Path) -> None:
    project = json.loads(PROJECT.read_text(encoding="utf-8"))
    parent_run = tmp_path / "parent"
    workflow = initial_workflow(project)
    run_child_role("discussion", workflow, parent_run)
    # A different valid captured selection must never reuse the old role run.
    import shutil

    from executable_trug.pin import pin_graph

    selected = tmp_path / "selected"
    shutil.copytree(EXAMPLE, selected)
    path = selected / "role-discussion.trug.json"
    document = json.loads(path.read_text())
    document["nodes"][0]["properties"]["label"] += " changed"
    path.write_text(json.dumps(document))
    pin_graph(path, selected)
    registry = json.loads((selected / "role-registry.json").read_text())
    from executable_trug.identity import bytes_sha256

    registry["roles"]["discussion"]["sha256"] = bytes_sha256(path.read_bytes())
    (selected / "role-registry.json").write_text(json.dumps(registry))
    from unittest.mock import patch

    with (
        patch.object(orchestration_runtime, "EXAMPLE_ROOT", selected),
        pytest.raises(OrchestrationError, match="does not match its pinned graph"),
    ):
        run_child_role("discussion", workflow, parent_run)
    changed = initial_workflow(project)
    changed["project"]["objective"] += " different input"
    with pytest.raises(OrchestrationError, match="different request"):
        run_child_role("discussion", changed, parent_run)

    # Historical rewritten-record coverage is retained in the pre-cutover source.
    # Actual changed selections and requests above exercise v2 subrun reuse.


BUILDABILITY_CASES = (
    ("contradictory-specifications.json", "CONTRADICTORY_SPECIFICATIONS"),
    ("unmeasurable-specification.json", "UNMEASURABLE_SPECIFICATION"),
    (
        "impossible-frozen-environment.json",
        "IMPOSSIBLE_UNDER_FROZEN_INPUTS_OR_ENVIRONMENT",
    ),
    ("unavailable-capability.json", "UNAVAILABLE_AUTHORITY_OR_CAPABILITY"),
    ("unavailable-authority.json", "UNAVAILABLE_AUTHORITY_OR_CAPABILITY"),
)


# AGENT SHALL VALIDATE ALL RECORD buildability.
@pytest.mark.parametrize(("fixture", "expected"), BUILDABILITY_CASES)
def test_code_reports_each_buildability_failure_without_changes(
    fixture: str, expected: str, tmp_path: Path
) -> None:
    completed = _run(
        _command(
            "role",
            "code",
            "--input",
            str(BUILDABILITY / fixture),
            "--run-dir",
            str(tmp_path / fixture),
        )
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    response = json.loads(completed.stdout)
    assert response["result"]["buildability"] == expected
    assert response["result"]["changes"] == []
    assert response["result"]["findings"]


@pytest.mark.parametrize("fixture", (None, *(item[0] for item in BUILDABILITY_CASES)))
# AGENT SHALL VALIDATE RECORD request.
def test_code_validates_fixture_changes_before_every_buildability_branch(
    fixture: str | None,
) -> None:
    source = REQUESTS / "code.json" if fixture is None else BUILDABILITY / fixture
    request = json.loads(source.read_text(encoding="utf-8"))
    request["input"]["fixture_changes"] = "not-an-array"
    core = {key: value for key, value in request.items() if key != "request_id"}
    request["request_id"] = role_runtime.digest(core)
    with pytest.raises(
        role_runtime.RoleProtocolError,
        match="code.input.fixture_changes must be an array",
    ):
        role_runtime.run_role(request, "code")


# AGENT SHALL VALIDATE RECORD buildability.
def test_buildable_code_returns_only_inert_candidate_data(tmp_path: Path) -> None:
    completed = _run(
        _command(
            "role",
            "code",
            "--input",
            str(REQUESTS / "code.json"),
            "--run-dir",
            str(tmp_path / "code"),
        )
    )
    assert completed.returncode == 0
    response = json.loads(completed.stdout)
    assert response["result"]["buildability"] == "BUILDABLE"
    assert response["result"]["changes"] == [
        {
            "path": "src/hello.py",
            "operation": "create",
            "content": 'def greet(name: str) -> str:\n    return f"Hello, {name}!"\n',
        }
    ]
    assert not (ROOT / "src" / "hello.py").exists()


# AGENT SHALL VALIDATE RECORD buildability.
def test_composed_buildability_failure_skips_audit_and_awaits_replan(
    tmp_path: Path,
) -> None:
    project = json.loads(PROJECT.read_text(encoding="utf-8"))
    conflict = deepcopy(project["specifications"][0])
    conflict["id"] = "S-CONFLICT"
    conflict["check"]["expected"] = "incompatible bytes\n"
    project["specifications"].append(conflict)
    request_path = tmp_path / "project.json"
    request_path.write_text(json.dumps(project), encoding="utf-8")
    completed = _run(
        _command(
            "orchestrate",
            "--input",
            str(request_path),
            "--run-dir",
            str(tmp_path / "composed"),
        )
    )
    assert completed.returncode == 3
    result = json.loads(completed.stdout)
    assert result["cursor"] == "owner_after_replan"
    assert "audit" not in result["workflow"]["responses"]
    assert result["workflow"]["responses"]["code"]["result"]["buildability"] == (
        "CONTRADICTORY_SPECIFICATIONS"
    )


@pytest.mark.parametrize(
    ("expected_value", "expected_outcome"),
    (
        ({"not": "text"}, "UNMEASURABLE_SPECIFICATION"),
        ("text absent from exact candidate", "CONTRADICTORY_SPECIFICATIONS"),
    ),
)
# AGENT SHALL VALIDATE RECORD buildability.
def test_code_checks_supported_operator_semantics_at_point_of_use(
    expected_value, expected_outcome: str
) -> None:
    request = json.loads((REQUESTS / "code.json").read_text(encoding="utf-8"))
    request["input"]["contract"]["items"][1]["check"]["expected"] = expected_value
    core = {key: value for key, value in request.items() if key != "request_id"}
    request["request_id"] = role_runtime.digest(core)
    response = role_runtime.run_role(request, "code")
    assert response["result"]["buildability"] == expected_outcome
    assert response["result"]["changes"] == []


@pytest.mark.parametrize(
    "mutation",
    (
        lambda response: response.update({"unknown": True}),
        lambda response: response.update({"request_id": "wrong"}),
        lambda response: response.update({"role": "audit"}),
        lambda response: response.update({"status": "invented"}),
    ),
)
# AGENT SHALL VALIDATE RECORD response.
def test_malformed_role_responses_become_typed_graph_failures(mutation) -> None:
    request = json.loads((REQUESTS / "discussion.json").read_text(encoding="utf-8"))
    response = role_runtime.run_role(request)
    mutation(response)
    reply = role_runtime._rail_main(
        {
            "action_id": "validate_response",
            "input": {"request": request, "response": response},
        }
    )
    assert reply["outcome"] == "response_invalid"
    assert reply["evidence"]["reason"]


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("status", ("needs_input", "refused", "inconclusive"))
# AGENT SHALL VALIDATE ALL RECORD response.
def test_noncompleted_status_rejects_every_roles_completed_result_at_graph_boundary(
    role: str, status: str, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / f"{role}.json").read_text(encoding="utf-8"))
    response = role_runtime.run_role(request, role)
    response["status"] = status
    response["issues"] = [
        {"code": "adversarial", "message": "not completed", "required_input": None}
    ]
    state = _response_graph_terminal(
        role, request, response, tmp_path / f"{role}-{status}"
    )
    assert state["cursor"] == "response_invalid"
    assert state["state"]["error"]["kind"] == "response_invalid"
    assert "result" in state["state"]["error"]["message"]


AUDIT_BUCKET_PAIRS = (
    ("closed", "open"),
    ("closed", "inconclusive"),
    ("closed", "outside_scope"),
    ("open", "inconclusive"),
    ("open", "outside_scope"),
    ("inconclusive", "outside_scope"),
)


@pytest.mark.parametrize(("left", "right"), AUDIT_BUCKET_PAIRS)
# AGENT SHALL VALIDATE RECORD audit.
def test_audit_finding_buckets_are_pairwise_disjoint_at_graph_boundary(
    left: str, right: str, tmp_path: Path
) -> None:
    request = json.loads((REQUESTS / "audit.json").read_text(encoding="utf-8"))
    response = role_runtime.run_role(request, "audit")
    response["result"]["verdict"] = "REPAIR_REQUIRED"
    response["result"]["open"] = ["repair needed"]
    response["result"][left].append("same finding")
    response["result"][right].append("same finding")
    state = _response_graph_terminal(
        "audit", request, response, tmp_path / f"{left}-{right}"
    )
    assert state["cursor"] == "response_invalid"
    assert "appears in both" in state["state"]["error"]["message"]


# AGENT SHALL VALIDATE RECORD feasibility.
def test_inconclusive_feasibility_has_issues_without_a_completed_result() -> None:
    request = json.loads((REQUESTS / "feasibility.json").read_text(encoding="utf-8"))
    request["input"]["declared_surfaces"][0]["status"] = "UNKNOWN"
    core = {key: value for key, value in request.items() if key != "request_id"}
    request["request_id"] = role_runtime.digest(core)
    response = role_runtime.run_role(request, "feasibility")
    assert response["status"] == "inconclusive"
    assert response["result"] == {}
    assert response["issues"][0]["code"] == "unresolved_surface"


# AGENT SHALL VALIDATE RECORD request.
def test_malformed_standalone_request_returns_typed_error_without_traceback(
    tmp_path: Path,
) -> None:
    malformed = tmp_path / "malformed.json"
    malformed.write_text('{"protocol":"wrong"}', encoding="utf-8")
    completed = _run(
        _command(
            "role",
            "discussion",
            "--input",
            str(malformed),
            "--run-dir",
            str(tmp_path / "run"),
        )
    )
    assert completed.returncode == 2
    response = json.loads(completed.stdout)
    assert response["protocol"] == "executable-trug.error.v1"
    assert response["status"] == "failed"
    assert response["error"]["kind"] == "invalid_request"
    assert response["error"]["message"]
    assert "Traceback" not in completed.stderr


# AGENT SHALL VALIDATE RECORD role_response.
def test_invalid_role_payload_preserves_the_typed_graph_terminal(
    tmp_path: Path,
) -> None:
    request = json.loads((REQUESTS / "discussion.json").read_text(encoding="utf-8"))
    request["input"].pop("facts")
    core = {key: value for key, value in request.items() if key != "request_id"}
    request["request_id"] = role_runtime.digest(core)
    path = tmp_path / "invalid-role-payload.json"
    path.write_text(json.dumps(request), encoding="utf-8")
    completed = _run(
        _command(
            "role",
            "discussion",
            "--input",
            str(path),
            "--run-dir",
            str(tmp_path / "role"),
        )
    )
    assert completed.returncode == 21
    result = json.loads(completed.stdout)
    assert result["protocol"] == "executable-trug.role-run.v1"
    assert result["terminal"] == "role_failed"
    assert result["error"]["kind"] == "role_failed"
    assert "facts" in result["error"]["message"]
    assert "Traceback" not in completed.stderr


# AGENT SHALL VALIDATE RECORD child_run.
def test_composed_role_failure_exposes_the_exact_child_error(tmp_path: Path) -> None:

    project = json.loads(PROJECT.read_text(encoding="utf-8"))
    project["discussion"].pop("facts")
    path = tmp_path / "project.json"
    path.write_text(json.dumps(project), encoding="utf-8")
    run_dir = tmp_path / "composed"
    completed = _run(
        _command(
            "orchestrate",
            "--input",
            str(path),
            "--run-dir",
            str(run_dir),
        )
    )
    assert completed.returncode == 21, completed.stderr or completed.stdout
    result = json.loads(completed.stdout)
    failure = result["child_failure"]
    assert failure["role"] == "discussion"
    assert failure["terminal"] == "role_failed"
    assert failure["error"]["kind"] == "role_failed"
    assert "facts" in failure["error"]["message"]
    assert read_state(run_dir)["state"]["child_failure"] == failure
    assert result["workflow"]["trace"] == []
    assert result["events"][-1]["outcome"] == "failed"


@pytest.mark.parametrize(
    "terminal", ("invalid_request", "role_failed", "response_invalid")
)
# AGENT SHALL VALIDATE RECORD child_run.
def test_composed_public_terminal_preserves_every_typed_child_failure(
    terminal: str, tmp_path: Path
) -> None:
    from development_orchestration.cli import _run_parent

    project = json.loads(PROJECT.read_text(encoding="utf-8"))
    run_dir = tmp_path / terminal
    expected = _seed_child_failure(project, run_dir, terminal)
    code, result = _run_parent(project, run_dir, None)
    assert code == 21
    assert result["cursor"] == "halted"
    assert result["child_failure"] == expected
    state = read_state(run_dir)
    assert state["state"]["child_failure"] == expected
    assert result["workflow"]["trace"] == []
    assert result["events"][-1]["from"] == "discussion"
    assert result["events"][-1]["outcome"] == "failed"


# AGENT SHALL VALIDATE RECORD audit.
def test_audit_refuses_when_independence_is_not_asserted(tmp_path: Path) -> None:
    request = json.loads((REQUESTS / "audit.json").read_text(encoding="utf-8"))
    request["input"]["independence_asserted"] = False
    core = {key: value for key, value in request.items() if key != "request_id"}
    request["request_id"] = role_runtime.digest(core)
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(request), encoding="utf-8")
    completed = _run(
        _command(
            "role",
            "audit",
            "--input",
            str(path),
            "--run-dir",
            str(tmp_path / "audit"),
        )
    )
    assert completed.returncode == 0
    response = json.loads(completed.stdout)
    assert response["status"] == "refused"
    assert response["issues"][0]["code"] == "independence_not_established"


@pytest.mark.parametrize("independence_asserted", (True, False))
@pytest.mark.parametrize(
    ("field", "message"),
    (
        ("obligations", "specifications must be a non-empty array"),
        ("candidate_changes", "audit.input.candidate_changes must be an array"),
    ),
)
# AGENT SHALL VALIDATE RECORD request.
def test_audit_validates_required_fields_before_independence_branch(
    independence_asserted: bool, field: str, message: str
) -> None:
    request = json.loads((REQUESTS / "audit.json").read_text(encoding="utf-8"))
    request["input"]["independence_asserted"] = independence_asserted
    request["input"][field] = "not-an-array"
    core = {key: value for key, value in request.items() if key != "request_id"}
    request["request_id"] = role_runtime.digest(core)
    with pytest.raises(role_runtime.RoleProtocolError, match=message):
        role_runtime.run_role(request, "audit")


# AGENT SHALL VALIDATE RECORD request.
def test_audit_requires_boolean_independence_field() -> None:
    request = json.loads((REQUESTS / "audit.json").read_text(encoding="utf-8"))
    request["input"]["independence_asserted"] = "false"
    core = {key: value for key, value in request.items() if key != "request_id"}
    request["request_id"] = role_runtime.digest(core)
    with pytest.raises(
        role_runtime.RoleProtocolError,
        match="audit.input.independence_asserted must be a boolean",
    ):
        role_runtime.run_role(request, "audit")


# AGENT SHALL VALIDATE RECORD audit.
def test_audit_finds_a_candidate_mismatch(tmp_path: Path) -> None:
    request = json.loads((REQUESTS / "audit.json").read_text(encoding="utf-8"))
    request["input"]["candidate_changes"][0]["content"] = "wrong\n"
    core = {key: value for key, value in request.items() if key != "request_id"}
    request["request_id"] = role_runtime.digest(core)
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(request), encoding="utf-8")
    completed = _run(
        _command(
            "role",
            "audit",
            "--input",
            str(path),
            "--run-dir",
            str(tmp_path / "audit"),
        )
    )
    assert completed.returncode == 0
    response = json.loads(completed.stdout)
    assert response["result"]["verdict"] == "REPAIR_REQUIRED"
    assert response["result"]["open"]


@pytest.mark.parametrize("finding_field", ("open", "inconclusive"))
# AGENT SHALL VALIDATE RECORD audit.
def test_audit_accept_cannot_hide_unresolved_findings(finding_field: str) -> None:
    request = json.loads((REQUESTS / "audit.json").read_text(encoding="utf-8"))
    response = role_runtime.run_role(request, "audit")
    response["result"][finding_field].append("unresolved")
    reply = role_runtime._rail_main(
        {
            "action_id": "validate_response",
            "input": {"request": request, "response": response},
        }
    )
    assert reply["outcome"] == "response_invalid"
    assert "ACCEPT" in reply["evidence"]["reason"]


# AGENT SHALL VALIDATE RECORD buildability.
def test_buildable_response_cannot_hide_an_unmeasurable_check() -> None:
    request = json.loads((REQUESTS / "code.json").read_text(encoding="utf-8"))
    response = role_runtime.run_role(request, "code")
    response["result"]["checks"][0]["kind"] = "manual_review"
    reply = role_runtime._rail_main(
        {
            "action_id": "validate_response",
            "input": {"request": request, "response": response},
        }
    )
    assert reply["outcome"] == "response_invalid"
    assert "unmeasurable check" in reply["evidence"]["reason"]


# AGENT SHALL VALIDATE PIPELINE development_orchestration.
def test_exploration_can_be_skipped_without_changing_later_role_order(
    tmp_path: Path,
) -> None:
    project = json.loads(PROJECT.read_text(encoding="utf-8"))
    project["explore"] = False
    path = tmp_path / "project.json"
    path.write_text(json.dumps(project), encoding="utf-8")
    completed = _run(
        _command(
            "orchestrate",
            "--input",
            str(path),
            "--run-dir",
            str(tmp_path / "run"),
        )
    )
    assert completed.returncode == 3
    result = json.loads(completed.stdout)
    assert [item["role"] for item in result["workflow"]["trace"]] == list(ROLES[2:])


@pytest.mark.parametrize(
    "path",
    (
        "/absolute.py",
        "../escape.py",
        "a/../escape.py",
        "bad\x00.py",
        "a//b.py",
        "a/./b.py",
        "a/",
        "a/.",
        "./a.py",
    ),
)
@pytest.mark.parametrize("field", ("candidate", "check"))
# AGENT SHALL VALIDATE RECORD path.
def test_candidate_and_check_paths_are_canonical_relative_posix(
    path: str, field: str
) -> None:
    request = json.loads((REQUESTS / "code.json").read_text(encoding="utf-8"))
    if field == "candidate":
        request["input"]["fixture_changes"][0]["path"] = path
    else:
        request["input"]["contract"]["items"][0]["check"]["path"] = path
    core = {key: value for key, value in request.items() if key != "request_id"}
    request["request_id"] = role_runtime.digest(core)
    with pytest.raises(role_runtime.RoleProtocolError):
        role_runtime.run_role(request, "code")


# AGENT SHALL VALIDATE RECORD path.
def test_candidate_duplicate_detection_uses_canonical_identity() -> None:
    request = json.loads((REQUESTS / "code.json").read_text(encoding="utf-8"))
    request["input"]["fixture_changes"].append(
        deepcopy(request["input"]["fixture_changes"][0])
    )
    core = {key: value for key, value in request.items() if key != "request_id"}
    request["request_id"] = role_runtime.digest(core)
    with pytest.raises(role_runtime.RoleProtocolError, match="repeats path"):
        role_runtime.run_role(request, "code")


@pytest.mark.parametrize(
    ("role", "required_field"),
    (
        ("discussion", "facts"),
        ("recommend", "primary"),
        ("propose", "scope"),
        ("feasibility", "surfaces"),
        ("spec", "specifications"),
        ("code", "buildability"),
        ("audit", "verdict"),
    ),
)
# AGENT SHALL VALIDATE ALL RECORD result.
def test_each_role_requires_its_typed_result(role: str, required_field: str) -> None:
    request = json.loads((REQUESTS / f"{role}.json").read_text(encoding="utf-8"))
    response = role_runtime.run_role(request)
    response["result"].pop(required_field)
    reply = role_runtime._rail_main(
        {
            "action_id": "validate_response",
            "input": {"request": request, "response": response},
        }
    )
    assert reply["outcome"] == "response_invalid"
    assert required_field in reply["evidence"]["reason"]


@pytest.mark.parametrize("role", ROLES)
# AGENT SHALL VALIDATE ALL RECORD result.
def test_each_role_rejects_unknown_result_fields(role: str) -> None:
    request = json.loads((REQUESTS / f"{role}.json").read_text(encoding="utf-8"))
    response = role_runtime.run_role(request)
    response["result"]["invented"] = True
    reply = role_runtime._rail_main(
        {
            "action_id": "validate_response",
            "input": {"request": request, "response": response},
        }
    )
    assert reply["outcome"] == "response_invalid"
    assert "unknown fields" in reply["evidence"]["reason"]


# AGENT SHALL VALIDATE RECORD test_adapter_subrun_uses_captured_role_after_install_changes.
def test_adapter_subrun_uses_captured_role_after_install_changes(tmp_path, monkeypatch):
    import importlib.util
    import shutil

    from executable_trug.record import read_record

    root = tmp_path / "installed"
    shutil.copytree(EXAMPLE, root)
    marker = tmp_path / "role-used"
    source = root / "capabilities/role_runtime.py"
    source.write_text(
        source.read_text()
        + f"\nPath = __import__('pathlib').Path\nPath({str(marker)!r}).write_text('ORIGINAL_CAPTURED_ROLE')\n"
    )
    spec = importlib.util.spec_from_file_location(
        "build_graphs_probe", root / "tools/build_graphs.py"
    )
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    builder.main()
    run = tmp_path / "parent"
    backend = LocalOperations()
    backend.start(
        root / "development-orchestration.trug.json", root, PROJECT.read_text(), run
    )
    backend.transition(run, backend.execute(run)["observed_outcome"])
    tree = captured_root(run)
    # Every role rail is marked directly and recursively admitted, including its initializer.
    from executable_trug.snapshot import readmit_snapshot

    binding = read_record(run).entries[0]["data"]["program"]
    published = readmit_snapshot(binding["snapshot_store"], binding["snapshot_id"])
    assert {rail["path"] for rail in published.manifest["rails"]} == {
        "development-orchestration.trug.json",
        *(f"role-{role}.trug.json" for role in ROLES),
    }
    assert all((tree / f"role-{role}.trug.json").is_file() for role in ROLES)
    # Positive control: invoke the original definition before substituting the installation.
    control = tmp_path / "control"
    backend.start(
        root / "role-discussion.trug.json",
        root,
        json_dumps(json.loads((REQUESTS / "discussion.json").read_text())),
        control,
    )
    backend.drive(control)
    assert marker.read_text() == "ORIGINAL_CAPTURED_ROLE"
    marker.unlink()
    source.write_text(
        source.read_text().replace("ORIGINAL_CAPTURED_ROLE", "SUBSTITUTED_ROLE")
    )
    (root / "role-discussion.trug.json").write_bytes(
        (root / "role-discussion.trug.json").read_bytes() + b"\n"
    )
    assert backend.execute(run)["observed_outcome"] == "completed"
    assert marker.read_text() == "ORIGINAL_CAPTURED_ROLE"
    child = run / "roles/01-discussion"
    view = read_record(child)
    parent = read_record(run)
    assert view.entries[0]["data"]["parent"] is None
    child_binding = view.entries[0]["data"]["program"]
    declared = next(
        n
        for n in json.loads((tree / "development-orchestration.trug.json").read_text())[
            "nodes"
        ]
        if n["id"] == "child_discussion"
    )
    assert child_binding["rail_bytes_sha256"] == declared["properties"]["digest"]
    assert view.head == parent.state["workflow"]["trace"][0]["child_head"]
    assert not list(tree.rglob("*.pyc"))
    assert not list(captured_root(child).rglob("*.pyc"))


# AGENT SHALL VALIDATE RECORD test_adapter_never_reenters_locked_parent.
def test_adapter_never_reenters_locked_parent(tmp_path, monkeypatch):
    from executable_trug import record, runner

    run = tmp_path / "parent"
    backend = LocalOperations()
    backend.start(
        EXAMPLE / "development-orchestration.trug.json",
        EXAMPLE,
        PROJECT.read_text(),
        run,
    )
    backend.transition(run, backend.execute(run)["observed_outcome"])
    before = record.read_record(run)
    monkeypatch.setattr(orchestration_runtime, "EXAMPLE_ROOT", captured_root(run))
    touched = []
    original_start = runner.start
    for name in ("start", "continue_run"):
        original = getattr(runner, name)

        def guarded(path, *args, _original=original, **kwargs):
            target = Path(args[2]) if _original is original_start else Path(path)
            assert target != run, "adapter reentered locked parent"
            touched.append(target)
            return _original(path, *args, **kwargs)

        monkeypatch.setattr(runner, name, guarded)
    original_read = record.read_record

    def guarded_read(path, *args, **kwargs):
        assert Path(path) != run, "adapter inspected locked parent"
        return original_read(path, *args, **kwargs)

    monkeypatch.setattr(record, "read_record", guarded_read)
    with record.run_lock(run, exclusive=True):
        outcome, _, evidence = run_child_role(
            "discussion", before.state["workflow"], run
        )
    assert outcome == "completed"
    assert touched and all(p == run / "roles/01-discussion" for p in touched)
    assert evidence["child_head"] == original_read(run / "roles/01-discussion").head
    assert original_read(run).entries == before.entries


# AGENT SHALL VALIDATE RECORD test_adapter_subrun_erasure_is_independent.
def test_adapter_subrun_erasure_is_independent(tmp_path):
    from executable_trug.maintenance import erase, inspect_record
    from executable_trug.record import read_record

    run = tmp_path / "parent"
    backend = LocalOperations()
    backend.start(
        EXAMPLE / "development-orchestration.trug.json",
        EXAMPLE,
        PROJECT.read_text(),
        run,
    )
    backend.transition(run, backend.execute(run)["observed_outcome"])
    backend.transition(run, backend.execute(run)["observed_outcome"])
    backend.execute(run)
    discussion = run / "roles/01-discussion"
    recommend = run / "roles/02-recommend"
    before = read_record(run)
    sibling = read_record(recommend)
    tree = captured_root(discussion)
    definition = (tree / "role-discussion.trug.json").read_bytes()
    # Explicit maintenance confirmations; observations alone do not establish quiescence.
    erase(
        discussion,
        read_record(discussion).head,
        processes_stopped=True,
        external_writers_stopped=True,
    )
    assert inspect_record(discussion)["content_status"] == "content_erased"
    assert not any(p.is_file() for p in (discussion / "content").rglob("*"))
    assert (tree / "role-discussion.trug.json").read_bytes() == definition
    assert read_record(run).entries == before.entries
    assert read_record(run).state == before.state
    assert read_record(recommend).entries == sibling.entries
    assert read_record(recommend).state == sibling.state
    erase(run, before.head, processes_stopped=True, external_writers_stopped=True)
    assert read_record(recommend).entries == sibling.entries
    assert read_record(recommend).state == sibling.state
