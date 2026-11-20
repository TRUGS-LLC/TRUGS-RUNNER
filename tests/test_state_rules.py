# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Unconditional state admission and stack-independent dialect checks."""

import json
import sys
from pathlib import Path

import pytest

from executable_trug.admission import check_admission
from executable_trug.identity import bytes_sha256
from executable_trug.json_codec import dumps, loads
from executable_trug.program import ProgramError, compile_program, load_program
from executable_trug.state import StateError, validate_rules, validate_value

GRAPH = (
    Path(__file__).resolve().parents[1]
    / "examples/letter-classification/letter-classification.trug.json"
)


def compiled(initial, rules):
    graph = json.loads(GRAPH.read_bytes())
    root = next(n for n in graph["nodes"] if n["parent_id"] is None)
    root["properties"]["state"] = initial
    root["properties"]["state_rules"] = rules
    graph["edges"] = [e for e in graph["edges"] if e["relation"] != "SUBJECT_TO"]
    raw = dumps(graph).encode()
    return compile_program(graph, GRAPH, bytes_sha256(raw))


def rule(schema, merge="replace"):
    return {"schema": schema, "merge": merge}


# AGENT developer SHALL VALIDATE RECORD state_rules SUBJECT_TO INTERFACE admission.
def test_state_rule_keys_dialect_and_initial_values(pinned_graph):
    path, root = pinned_graph
    document = loads(path.read_text())
    props = next(n["properties"] for n in document["nodes"] if n["parent_id"] is None)
    # Missing rules refuse at the ordinary admission entry point.
    props.pop("state_rules")
    path.write_text(dumps(document))
    with pytest.raises(ProgramError) as caught:
        load_program(path, root)
    assert caught.value.evidence.check == "state_rules_invalid"
    props["state_rules"] = {
        key: rule({"type": ["null", "string"]}) for key in props["state"]
    }
    # Use explicit authored types for this fixture's other initial values.
    for key, value in props["state"].items():
        if type(value) is int:
            props["state_rules"][key] = rule({"type": "integer"})
    path.write_text(dumps(document))
    admitted = load_program(path, root)
    assert admitted.state_rules == props["state_rules"]
    assert not check_admission(document, root)
    invalid = [
        ({"y": rule({"type": "integer"})}, 1),
        ({"x": {"schema": {"type": "integer"}}}, 1),
        ({"x": rule({"type": "integer"}, "add")}, 1),
        ({"x": rule({"type": "integer"}, "append")}, 1),
        ({"x": rule({"type": "integer", "$ref": "https://invalid"})}, 1),
        ({"x": rule({"type": []})}, 1),
        ({"x": rule({"type": ["integer", "integer"]})}, 1),
        ({"x": rule({"type": "unknown"})}, 1),
        ({"x": rule({"type": "integer", "items": {"type": "integer"}})}, 1),
        ({"x": rule({"type": ["array"], "maxItems": 1})}, []),
        ({"x": rule({"type": "array", "minItems": True})}, []),
        ({"x": rule({"type": "array", "minItems": -1})}, []),
        ({"x": rule({"type": "array", "maxItems": 0, "minItems": 1})}, []),
        ({"x": rule({"type": "string", "enum": []})}, ""),
        ({"x": rule({"type": "object", "enum": [{}]})}, {}),
        ({"x": rule({"type": "number", "enum": [float("nan")]})}, 1),
        ({"x": rule({"type": "integer"})}, True),
        ({"x": rule({"type": ["boolean", "integer"], "enum": [1]})}, True),
        ({"x": rule({"type": "array", "items": {"type": "integer"}})}, [False]),
    ]
    for rules, value in invalid:
        with pytest.raises(StateError) as caught:
            validate_rules({"x": value}, rules)
        assert caught.value.reason == "state_rules_invalid"
        assert set(caught.value.detail) == {
            "key",
            "schema_location",
            "failing_value",
            "diagnostics",
        }
        props["state"] = {"x": value}
        props["state_rules"] = rules
        assert any(
            getattr(v, "check", None) == "state_rules_invalid"
            for v in check_admission(document)
        )
        with pytest.raises(ProgramError):
            compile_program(document, path, bytes_sha256(path.read_bytes()))
    for schema, merge in [
        ({"type": "integer"}, "replace"),
        ({"type": "array"}, "append"),
    ]:
        value = (
            []
            if schema["type"] == "array"
            else 0
            if schema["type"] == "integer"
            else ""
        )
        with pytest.raises(StateError):
            validate_rules({"x": value}, {"x": rule(schema, merge)}, {"x"})
    validate_rules({"x": "ok"}, {"x": rule({"type": ["string"]})}, {"x"})
    validate_rules(
        {"x": 1}, {"x": rule({"type": ["boolean", "number"], "enum": [1.0]})}
    )


# AGENT developer SHALL VALIDATE RECORD schema SUBJECT_TO INTERFACE stack.
def test_state_schema_stack_independence():
    schema = {"type": "integer"}
    value = 4
    for _ in range(1600):
        schema = {"type": "array", "items": schema}
        value = [value]
    validate_rules({"x": value}, {"x": rule(schema)})
    bad = False
    for _ in range(1600):
        bad = [bad]
    with pytest.raises(StateError) as caught:
        validate_value(bad, schema, "x", "state_invalid")
    assert caught.value.detail["failing_value"] is False
    deep = loads('{"nested":' * 1600 + "null" + "}" * 1600)
    validate_rules({"x": deep}, {"x": rule({"type": "object"})})
    previous = sys.getrecursionlimit()
    try:
        sys.setrecursionlimit(300)
        validate_value(value, schema, "x", "state_invalid")
        with pytest.raises(StateError) as caught:
            validate_value(deep, {"type": "integer"}, "x", "state_invalid")
        assert caught.value.detail["schema_location"][-1] == "type"
    finally:
        sys.setrecursionlimit(previous)
