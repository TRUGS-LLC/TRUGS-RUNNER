# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Complete candidate state, refusal detail and captured gate intersection."""

from dataclasses import replace

import pytest
from test_state_rules import compiled, rule

from executable_trug.identity import bytes_sha256
from executable_trug.json_codec import dumps, loads
from executable_trug.program import Capability, Gate
from executable_trug.state import StateError, merge_state


def merge(program, current, response, tmp_path, node=None):
    return merge_state(
        program, node or program.nodes[program.entry], current, response, tmp_path
    )


def detail(error, reason, key, value):
    assert error.reason == reason
    assert error.detail["key"] == key
    assert error.detail["failing_value"] == value
    assert error.detail["schema_location"]
    assert error.detail["diagnostics"]


# AGENT developer SHALL VALIDATE DATA patch SUBJECT_TO INTERFACE replace.
def test_replace_null_and_missing_patch(tmp_path):
    initial = {"x": {"old": 1}, "y": [1]}
    program = compiled(
        initial, {"x": rule({"type": ["object", "null"]}), "y": rule({"type": "array"})}
    )
    assert merge(program, initial, {}, tmp_path) == initial
    assert merge(program, initial, {"state": {}}, tmp_path) == initial
    assert merge(program, initial, {"state": {"x": None}}, tmp_path) == {
        "x": None,
        "y": [1],
    }
    result = merge(program, initial, {"state": {"x": {"new": 2}, "y": [2]}}, tmp_path)
    assert result == {"x": {"new": 2}, "y": [2]}
    result["y"].append(3)
    assert initial == {"x": {"old": 1}, "y": [1]}
    deep = loads('{"a":' * 1500 + "null" + "}" * 1500)
    result = merge(program, initial, {"state": {"x": deep}}, tmp_path)
    assert dumps(result["x"]) == dumps(deep)


# AGENT developer SHALL VALIDATE DATA patch SUBJECT_TO INTERFACE object.
def test_false_zero_null_patch_refused(tmp_path):
    program = compiled({"x": 1}, {"x": rule({"type": "integer"})})
    for value in (False, 0, None, [], "", "bad"):
        with pytest.raises(StateError) as caught:
            merge(program, {"x": 1}, {"state": value}, tmp_path)
        detail(caught.value, "state_result_invalid", None, value)
    with pytest.raises(StateError) as caught:
        merge(program, {"x": 1}, {"state": {"unknown": 2}}, tmp_path)
    detail(caught.value, "state_result_invalid", "unknown", 2)


# AGENT developer SHALL VALIDATE DATA candidate SUBJECT_TO INTERFACE atomic.
def test_append_bounds_atomic_multikey(tmp_path):
    initial = {"x": 1, "log": [2]}
    program = compiled(
        initial,
        {
            "x": rule({"type": "integer"}),
            "log": rule(
                {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 2,
                    "items": {"type": "integer"},
                },
                "append",
            ),
        },
    )
    assert merge(program, initial, {"state": {"log": []}}, tmp_path) == initial
    assert merge(program, initial, {"state": {"log": [3]}}, tmp_path)["log"] == [2, 3]
    for value in ([3, 4], [False], None):
        with pytest.raises(StateError) as caught:
            merge(program, initial, {"state": {"x": 7, "log": value}}, tmp_path)
        assert caught.value.reason == "state_result_invalid"
        assert caught.value.detail["key"] == "log"
        assert initial == {"x": 1, "log": [2]}
    with pytest.raises(StateError):
        merge(program, initial, {"state": {"log": [3], "x": False}}, tmp_path)
    assert initial == {"x": 1, "log": [2]}


# AGENT developer SHALL VALIDATE DATA choice SUBJECT_TO INTERFACE gate.
def test_gate_schema_intersection_and_writer_authority(tmp_path):
    initial = {"x": None}
    program = compiled(
        initial,
        {"x": rule({"type": ["string", "null"], "enum": [None, "both", "schema"]})},
    )
    raw = dumps(
        {
            "nodes": [
                {"id": x, "type": "DATA", "properties": {"allowed": True}}
                for x in ("both", "gate")
            ]
        }
    ).encode()
    (tmp_path / "choices.json").write_bytes(raw)
    program = replace(
        program,
        gated_keys=frozenset({"x"}),
        data={"choices": Capability("choices", "choices.json", bytes_sha256(raw))},
    )
    node = replace(
        program.nodes[program.entry], gates={"x": Gate("choices", "allowed", "DATA")}
    )
    assert (
        merge(program, initial, {"state": {"x": "both"}}, tmp_path, node)["x"] == "both"
    )
    for value in ("schema", "gate", None, 0):
        with pytest.raises(StateError) as caught:
            merge(program, initial, {"state": {"x": value}}, tmp_path, node)
        detail(caught.value, "state_result_invalid", "x", value)
    with pytest.raises(StateError) as caught:
        merge(program, initial, {"state": {"x": "both"}}, tmp_path)
    detail(caught.value, "state_result_invalid", "x", "both")
    # A second call never trusts a path or descriptor verified across a time gap.
    (tmp_path / "choices.json").write_bytes(raw + b" ")
    with pytest.raises(StateError) as caught:
        merge(program, initial, {"state": {"x": "both"}}, tmp_path, node)
    assert "pin" in str(caught.value)
    malformed = b"\xff"
    (tmp_path / "choices.json").write_bytes(malformed)
    program = replace(
        program,
        data={
            "choices": Capability("choices", "choices.json", bytes_sha256(malformed))
        },
    )
    with pytest.raises(StateError) as caught:
        merge(program, initial, {"state": {"x": "both"}}, tmp_path, node)
    assert caught.value.reason == "state_result_invalid"
    assert "UTF-8" in str(caught.value)
    (tmp_path / "choices.json").unlink()
    with pytest.raises(StateError):
        merge(program, initial, {"state": {"x": "both"}}, tmp_path, node)


# AGENT developer SHALL VALIDATE RECORD state SUBJECT_TO INTERFACE position.
def test_invalid_recorded_state_preserves_position(tmp_path):
    program = compiled({"x": 1}, {"x": rule({"type": "integer"})})
    position = {
        "cursor": program.entry,
        "state": {"x": False},
        "intent": None,
        "observation": {"outcome": "old"},
        "phase": "running",
    }
    before = dumps(position)
    # Even a patch that could repair x must not bypass the pre-action check.
    with pytest.raises(StateError) as caught:
        merge(program, position["state"], {"state": {"x": 1}}, tmp_path)
    detail(caught.value, "state_invalid", "x", False)
    assert dumps(position) == before
    for current in ({}, {"x": 1, "extra": 2}, None):
        with pytest.raises(StateError) as caught:
            merge(program, current, {}, tmp_path)
        assert caught.value.reason == "state_invalid"
