# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR3 interpreter checks; no runner/protocol cutover is claimed."""

from dataclasses import replace

import pytest
from test_actions_v2 import action_fixture

from executable_trug.gates import GateError, GateSelection, evaluate_gate
from executable_trug.json_codec import clone, dumps
from executable_trug.program import load_program


# AGENT developer SHALL IMPLEMENT FUNCTION gate_action.
def gate_action(tmp_path, predicates, kind="person", definitions=None):
    entry, root, _ = action_fixture(tmp_path, kind)
    action = load_program(entry, root, actions_v2=True).nodes["act"].action
    cases = [
        {"id": f"c{i}", "outcome": f"o{i}", "edge": f"e{i}", "predicate": p}
        for i, p in enumerate(predicates)
    ]
    return replace(
        action,
        gate={"cases": cases},
        definitions=action.definitions | (definitions or {}),
    )


def operand(source="result", path=None):
    return {"source": source, "path": ["value"] if path is None else path}


def equal(value, source="result"):
    return {"equals": {"field": operand(source), "constant": {"value": value}}}


def select(action, sources, available=None, authored=None):
    edges = {c["edge"] for c in action.gate["cases"]}
    return evaluate_gate(
        action,
        sources,
        edges if available is None else available,
        edges if authored is None else authored,
    )


# AGENT SHALL VALIDATE RECORD test_all_predicates_resolve_typed_sources.
@pytest.mark.parametrize("captured", ["inline", "reference"])
@pytest.mark.parametrize(
    "source,path",
    [
        ("result", ["value"]),
        ("pre_state", ["count"]),
        ("post_state", ["count"]),
        ("input", ["data"]),
        ("person_input", ["value"]),
        ("runner_evidence", ["completed_rounds"]),
    ],
)
@pytest.mark.parametrize(
    "operator", ["equals", "field_equals", "in", "present", "schema_valid", "all"]
)
def test_all_predicates_resolve_typed_sources(
    tmp_path, source, path, operator, captured
):
    field = operand(source, path)
    rule = {
        "equals": {"equals": {"field": field, "constant": {"value": 7}}},
        "field_equals": {
            "field_equals": {"left": field, "right": operand("result", ["expected"])}
        },
        "in": {"in": {"field": field, "set": {"value": [7, 8]}}},
        "present": {"present": field},
        "schema_valid": {
            "schema_valid": {
                "field": field,
                "schema": {"definition": "schema", "path": []},
            }
        },
        "all": {
            "all": [
                {"present": field},
                {"equals": {"field": field, "constant": {"value": 7}}},
            ]
        },
    }[operator]
    definitions = {"schema": b'{"type":"integer","minimum":7}'}
    if captured == "reference":
        definitions["values"] = dumps({"payload": [7, [7, 8]]}).encode()
        target = rule["all"][1] if operator == "all" else rule
        if operator in {"equals", "all"}:
            target["equals"]["constant"] = {
                "definition": "values",
                "path": ["payload", 0],
            }
        elif operator == "in":
            target["in"]["set"] = {"definition": "values", "path": ["payload", 1]}
    elif operator == "schema_valid":
        rule["schema_valid"]["schema"] = {"value": {"type": "integer", "minimum": 7}}
    action = gate_action(
        tmp_path,
        [rule, {"otherwise": True}],
        definitions=definitions,
    )
    sources = {
        "result": {"value": 7, "expected": 7},
        "pre_state": {"count": 1},
        "post_state": {"count": 2},
        "input": {"data": 3},
        "person_input": {"value": 4},
        "runner_evidence": {"completed_rounds": 5},
    }
    sources[source][path[0]] = 7
    assert select(action, sources) == GateSelection("c0", "o0", "e0")
    sources[source][path[0]] = 0
    if operator == "present":
        sources[source].pop(path[0])
    assert select(action, sources) == GateSelection("c1", "o1", "e1")
    if operator == "field_equals":
        sources[source][path[0]] = 7
        sources["result"]["expected"] = 9
        assert select(action, sources).matched_case == "c1"
    if operator in {"equals", "in", "all"}:
        sources[source][path[0]] = True
        assert select(action, sources).matched_case == "c1"


# AGENT SHALL VALIDATE RECORD test_gate_requires_one_match_and_authored_available_edge.
@pytest.mark.parametrize(
    "fault", [None, "multiple", "none", "unavailable", "unauthored", "missing"]
)
def test_gate_requires_one_match_and_authored_available_edge(tmp_path, fault):
    action = gate_action(tmp_path, [equal(7), equal(7 if fault == "multiple" else 8)])
    sources = {
        "result": {} if fault == "missing" else {"value": 0 if fault == "none" else 7}
    }
    if fault is None:
        assert select(action, sources).selected_edge == "e0"
    else:
        with pytest.raises(GateError) as caught:
            select(
                action,
                sources,
                available=set() if fault == "unavailable" else None,
                authored=set() if fault == "unauthored" else None,
            )
        assert caught.value.reason == (
            "gate_evaluation_failed" if fault == "missing" else "gate_result_invalid"
        )
        evidence = caught.value.evidence
        if fault in {"multiple", "none"}:
            assert evidence["matches"] == (["c0", "c1"] if fault == "multiple" else [])
        elif fault == "missing":
            assert evidence == {"operand": operand(), "missing": True}
        else:
            assert evidence["selected_edge"] == "e0"
            assert (
                evidence[
                    "available_routes" if fault == "unavailable" else "authored_routes"
                ]
                == []
            )


# AGENT SHALL VALIDATE RECORD test_gate_is_pure_and_equal_inputs_replay_equally.
def test_gate_is_pure_and_equal_inputs_replay_equally(tmp_path, monkeypatch):
    import builtins
    import random
    import socket
    import time

    action = gate_action(tmp_path, [equal({"nested": [1, True]}), {"otherwise": True}])
    sources = {"result": {"value": {"nested": [1, True]}}, "pre_state": {"count": 0}}
    before = dumps(sources)

    def forbidden(*a, **kw):
        raise AssertionError("effectful gate")

    for module, name in [
        (builtins, "open"),
        (socket, "socket"),
        (time, "time"),
        (random, "random"),
    ]:
        monkeypatch.setattr(module, name, forbidden)
    first = select(action, sources)
    assert select(action, clone(sources)) == first == GateSelection("c0", "o0", "e0")
    assert dumps(sources) == before
    # PR2's empty PATH selects the entire declared source, for all six sources.
    for source in (
        "result",
        "pre_state",
        "post_state",
        "input",
        "person_input",
        "runner_evidence",
    ):
        whole = replace(
            action,
            gate={
                "cases": [
                    {
                        "id": "whole",
                        "outcome": "whole",
                        "edge": "whole",
                        "predicate": {"present": operand(source, [])},
                    },
                    {
                        "id": "absent",
                        "outcome": "absent",
                        "edge": "absent",
                        "predicate": {"otherwise": True},
                    },
                ]
            },
        )
        assert select(whole, {source: {"nested": [1, True]}}).matched_case == "whole"
        assert select(whole, {}).matched_case == "absent"
    # Deep operands and equality do not use Python's recursive comparison.
    value = 7
    for _ in range(1500):
        value = [value]
    deep = replace(
        action,
        gate={
            "cases": [
                {
                    "id": "deep",
                    "outcome": "deep",
                    "edge": "deep",
                    "predicate": equal(value),
                }
            ]
        },
    )
    assert select(deep, {"result": {"value": clone(value)}}).matched_case == "deep"
    field = operand("result", ["value"] + [0] * 1500)
    deep = replace(
        deep,
        gate={
            "cases": [
                {
                    "id": "deep",
                    "outcome": "deep",
                    "edge": "deep",
                    "predicate": {"equals": {"field": field, "constant": {"value": 7}}},
                }
            ]
        },
    )
    assert select(deep, {"result": {"value": value}}).matched_case == "deep"


# AGENT SHALL VALIDATE RECORD test_gate_schema_validation_uses_only_captured_local_definitions.
def test_gate_schema_validation_uses_only_captured_local_definitions(
    tmp_path, monkeypatch
):
    import builtins
    import urllib.request

    action = gate_action(
        tmp_path,
        [
            {
                "schema_valid": {
                    "field": operand(),
                    "schema": {"definition": "schema", "path": []},
                }
            },
            {"otherwise": True},
        ],
        definitions={
            "schema": b'{"$defs":{"n":{"type":"integer"}},"$ref":"#/$defs/n"}'
        },
    )

    def forbidden(*a, **kw):
        raise AssertionError("schema performed I/O")

    monkeypatch.setattr(builtins, "open", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    assert select(action, {"result": {"value": 7}}).matched_case == "c0"
    assert select(action, {"result": {"value": "7"}}).matched_case == "c1"
    literal = replace(
        action,
        definitions={
            "schema": b'{"type":"object","properties":{"$ref":{"const":"literal"}},"required":["$ref"]}'
        },
    )
    assert (
        select(literal, {"result": {"value": {"$ref": "literal"}}}).matched_case == "c0"
    )
    for raw in [
        b'{"$ref":"https://example.invalid/schema"}',
        b'{"$ref":"file:///tmp/schema"}',
        b'{"$ref":"missing.json"}',
    ]:
        unsafe = replace(action, definitions={"schema": raw})
        from executable_trug.admission import AdmissionError
        from executable_trug.gate_admission import validate_gate

        with pytest.raises(AdmissionError) as admission:
            validate_gate(unsafe)
        assert admission.value.evidence.expected == "local fragment reference only"
        with pytest.raises(GateError) as caught:
            select(unsafe, {"result": {"value": 7}})
        assert caught.value.reason == "gate_evaluation_failed"


# AGENT SHALL VALIDATE RECORD test_reported_status_needs_declared_mapping_or_independent_check.
def test_reported_status_needs_declared_mapping_or_independent_check(tmp_path):
    action = gate_action(tmp_path, [equal("ok"), equal("error"), {"otherwise": True}])
    assert (
        select(
            action, {"result": {"value": "ok", "status": "e1", "outcome": "o1"}}
        ).selected_edge
        == "e0"
    )
    assert (
        select(action, {"result": {"value": "e0", "status": "e0"}}).selected_edge
        == "e2"
    )
    checked = gate_action(
        tmp_path / "checked",
        [
            {"field_equals": {"left": operand(), "right": operand("input", ["data"])}},
            {"otherwise": True},
        ],
    )
    assert (
        select(
            checked,
            {"result": {"value": "ok", "status": "e0"}, "input": {"data": "different"}},
        ).selected_edge
        == "e1"
    )
    with pytest.raises(GateError) as caught:
        select(action, {"result": {"status": "e0"}})
    assert caught.value.reason == "gate_evaluation_failed"
