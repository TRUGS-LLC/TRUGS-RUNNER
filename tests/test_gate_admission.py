# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR3 static case proof, capture integration and mutation controls."""

from dataclasses import replace

import pytest
from test_actions_v2 import action_fixture, write_action
from test_route_gates import equal, gate_action, operand

from executable_trug import snapshot
from executable_trug.admission import AdmissionError
from executable_trug.gate_admission import validate_gate
from executable_trug.identity import bytes_sha256
from executable_trug.program import ProgramError, load_program


# AGENT SHALL VALIDATE RECORD test_gate_static_case_and_otherwise_constraints.
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "duplicate-id",
        "duplicate-outcome",
        "duplicate-edge",
        "unknown-source",
        "unknown-form",
        "unknown-path",
        "unbound-input",
        "person-source",
        "runner-source",
        "overlap",
        "unproved",
        "nonfinal",
        "nested-otherwise",
        "empty-all",
        "bad-shape",
        "bad-path",
        "bad-set",
        "coverage",
        "edge-outcome",
        "missing-definition",
        "missing-reference-path",
        "invalid-reference-json",
        "referenced-set-type",
        "referenced-schema-type",
        "empty-field-name",
        "legacy-constant",
        "legacy-set",
        "legacy-schema",
    ],
)
def test_gate_static_case_and_otherwise_constraints(tmp_path, fault):
    action = gate_action(tmp_path, [equal(1), equal(True), {"otherwise": True}])
    cases = action.gate["cases"]
    routes = [{"id": c["edge"], "properties": {"on": c["outcome"]}} for c in cases]
    if fault and fault.startswith("duplicate-"):
        key = fault.removeprefix("duplicate-")
        cases[1][key] = cases[0][key]
    elif fault == "unknown-source":
        cases[0]["predicate"]["equals"]["field"]["source"] = "clock"
    elif fault == "unknown-form":
        cases[0]["predicate"] = {"execute": "file"}
    elif fault == "unknown-path":
        cases[0]["predicate"] = {"present": operand("pre_state", ["undeclared"])}
    elif fault == "unbound-input":
        cases[0]["predicate"] = {"present": operand("input", ["undeclared"])}
    elif fault == "person-source":
        action = replace(action, kind="program")
        cases[0]["predicate"] = {"present": operand("person_input")}
    elif fault == "runner-source":
        cases[0]["predicate"] = {"present": operand("runner_evidence", ["clock"])}
    elif fault == "overlap":
        cases[1]["predicate"] = equal(1)
    elif fault == "unproved":
        cases[1]["predicate"] = {"present": operand()}
    elif fault == "nonfinal":
        cases.reverse()
    elif fault == "nested-otherwise":
        cases[0]["predicate"] = {"all": [{"otherwise": True}]}
    elif fault == "empty-all":
        cases[0]["predicate"] = {"all": []}
    elif fault == "bad-shape":
        cases[0]["predicate"]["equals"]["extra"] = 1
    elif fault == "bad-path":
        cases[0]["predicate"]["equals"]["field"]["path"] = [True]
    elif fault == "bad-set":
        cases[0]["predicate"] = {"in": {"field": operand(), "set": {"value": "bad"}}}
    elif fault == "coverage":
        routes.pop()
    elif fault == "missing-definition":
        cases[0]["predicate"] = {
            "equals": {
                "field": operand(),
                "constant": {"definition": "absent", "path": []},
            }
        }
    elif fault == "missing-reference-path":
        cases[0]["predicate"] = {
            "equals": {
                "field": operand(),
                "constant": {"definition": "file", "path": ["absent"]},
            }
        }
    elif fault == "invalid-reference-json":
        cases[0]["predicate"] = {
            "equals": {
                "field": operand(),
                "constant": {"definition": "skill", "path": []},
            }
        }
    elif fault in {"referenced-set-type", "referenced-schema-type"}:
        operator, key = (
            ("in", "set")
            if fault == "referenced-set-type"
            else ("schema_valid", "schema")
        )
        cases[0]["predicate"] = {
            operator: {
                "field": operand(),
                key: {"definition": "file", "path": ["value"]},
            }
        }
    elif fault == "empty-field-name":
        cases[0]["predicate"] = {"present": operand("result", [""])}
    elif fault == "legacy-constant":
        cases[0]["predicate"] = {"equals": {"field": operand(), "value": 7}}
    elif fault == "legacy-set":
        cases[0]["predicate"] = {"in": {"field": operand(), "values": [7]}}
    elif fault == "legacy-schema":
        cases[0]["predicate"] = {"schema_valid": {"field": operand(), "schema": "file"}}
    elif fault == "edge-outcome":
        routes[0]["properties"]["on"] = "wrong"
    if fault and fault not in {
        "duplicate-id",
        "duplicate-outcome",
        "duplicate-edge",
        "overlap",
        "unproved",
        "nonfinal",
        "coverage",
        "edge-outcome",
    }:
        # Isolate syntax/source refusals from otherwise disjointness so one
        # mechanism cannot hide another disabled admission check.
        cases[:] = cases[:1]
        routes[:] = routes[:1]
    if fault:
        with pytest.raises(AdmissionError) as caught:
            validate_gate(
                action, {"count"}, None if fault.startswith("duplicate-") else routes
            )
        evidence = caught.value.evidence
        assert evidence.check == "gate_definition_invalid"
        assert evidence.relative_path == "nodes/gate/route_gate"
        assert evidence.expected is not None and evidence.observed is not None
        assert evidence.citations
    else:
        validate_gate(action, {"count"}, routes)
        # Finite set intersections and nested conjunctions prove separation.
        cases[0]["predicate"] = {
            "all": [{"in": {"field": operand(), "set": {"value": [1, 2]}}}, equal(1)]
        }
        validate_gate(action, {"count"}, routes)
        # Referenced finite partitions and empty sets use the frozen VALUE form.
        action = replace(
            action,
            definitions=action.definitions | {"partition": b'{"groups":[[1], [true]]}'},
        )
        for i in (0, 1):
            cases[i]["predicate"] = {
                "in": {
                    "field": operand(),
                    "set": {"definition": "partition", "path": ["groups", i]},
                }
            }
        validate_gate(action, {"count"}, routes)
        cases[0]["predicate"] = {"in": {"field": operand(), "set": {"value": []}}}
        validate_gate(action, {"count"}, routes)


# AGENT SHALL VALIDATE RECORD captured_gate SUBJECT_TO INTERFACE admission.
def test_gate_admission_runs_on_load_and_snapshot(tmp_path):
    entry, root, doc = action_fixture(tmp_path)
    gate = next(n for n in doc["nodes"] if n["id"] == "gate")["properties"][
        "route_gate"
    ]
    gate["cases"][0]["predicate"] = {
        "schema_valid": {
            "field": operand(),
            "schema": {"definition": "schema", "path": []},
        }
    }
    raw = b'{"type":"integer"}'
    (root / "schema.json").write_bytes(raw)
    schema = dict(next(n for n in doc["nodes"] if n["id"] == "file"))
    schema.update(
        id="schema", properties={"path": "schema.json", "digest": bytes_sha256(raw)}
    )
    doc["nodes"].append(schema)
    doc["nodes"][0]["contains"].append("schema")
    write_action(entry, doc)
    action = load_program(entry, root, actions_v2=True).nodes["act"].action
    assert action.definitions["schema"] == raw
    candidate = snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
    published = snapshot.publish_snapshot(candidate)
    (root / "schema.json").write_bytes(b'{"type":"string"}')
    captured = (
        snapshot.readmit_snapshot(
            published.snapshot_store, published.snapshot_id, actions_v2=True
        )
        .programs["rail.json"]
        .nodes["act"]
        .action
    )
    assert captured.definitions["schema"] == raw
    (published.tree / "schema.json").chmod(0o644)
    (published.tree / "schema.json").write_bytes(b'{"type":"string"}')
    (published.tree / "schema.json").chmod(0o444)
    with pytest.raises(snapshot.SnapshotError) as changed:
        snapshot.readmit_snapshot(
            published.snapshot_store, published.snapshot_id, actions_v2=True
        )
    assert changed.value.check in {"file_size", "file_sha256"}
    assert changed.value.relative_path == "tree/schema.json"
    assert changed.value.expected is not None
    assert changed.value.observed is not None
    # Actual load must run semantic gate admission, beyond PR2 syntax/pins.
    remote = b'{"$ref":"https://example.invalid/schema"}'
    (root / "schema.json").write_bytes(remote)
    schema["properties"]["digest"] = bytes_sha256(remote)
    write_action(entry, doc)
    with pytest.raises(ProgramError) as unsafe:
        load_program(entry, root, actions_v2=True)
    assert unsafe.value.evidence.check == "gate_definition_invalid"
    assert unsafe.value.evidence.citations
    gate["cases"][0]["predicate"] = {"execute": "schema"}
    write_action(entry, doc)
    with pytest.raises(ProgramError) as malformed:
        load_program(entry, root, actions_v2=True)
    assert malformed.value.evidence.check == "action_gate"
    assert malformed.value.evidence.citations


# AGENT SHALL VALIDATE RECORD statically_resolvable_operand_paths.
@pytest.mark.parametrize("boundary", ["load", "capture", "readmit"])
@pytest.mark.parametrize(
    "source,path",
    [
        ("pre_state", ["count", "absent"]),
        ("post_state", ["count", 0]),
        ("pre_state", [0]),
        ("input", ["state", "absent"]),
        ("input", ["data", "absent"]),
        ("input", ["data", 0]),
        ("input", [0]),
    ],
)
def test_gate_rejects_unresolved_operand_paths(
    tmp_path, monkeypatch, boundary, source, path
):
    entry, root, doc = action_fixture(tmp_path)
    gate = next(n for n in doc["nodes"] if n["id"] == "gate")["properties"][
        "route_gate"
    ]
    gate["cases"][0]["predicate"] = {
        "equals": {"field": operand(source, path), "constant": {"value": 7}}
    }
    write_action(entry, doc)
    if boundary == "readmit":
        # Publish a correctly hashed snapshot containing the pre-repair defect;
        # readmission must itself apply semantic admission to its captured rail.
        with monkeypatch.context() as patch:
            patch.setattr(
                "executable_trug.gate_admission.validate_gate", lambda *a, **k: None
            )
            candidate = snapshot.capture_snapshot(
                entry, root, root / "store", actions_v2=True
            )
            published = snapshot.publish_snapshot(candidate)
        invoke = lambda: snapshot.readmit_snapshot(
            published.snapshot_store, published.snapshot_id, actions_v2=True
        )
    elif boundary == "capture":
        invoke = lambda: snapshot.capture_snapshot(
            entry, root, root / "store", actions_v2=True
        )
    else:
        invoke = lambda: load_program(entry, root, actions_v2=True)
    with pytest.raises((ProgramError, snapshot.SnapshotError)) as caught:
        invoke()
    evidence = (
        caught.value.evidence
        if isinstance(caught.value, ProgramError)
        else caught.value
    )
    assert evidence.check == "gate_definition_invalid"


# AGENT SHALL VALIDATE RECORD valid_nested_operand_paths.
def test_gate_accepts_resolvable_nested_operand_paths(tmp_path):
    import json

    entry, root, doc = action_fixture(tmp_path)
    raw = b'{"value":{"rows":[{"leaf":7}]}}'
    (root / "file.txt").write_bytes(raw)
    next(n for n in doc["nodes"] if n["id"] == "file")["properties"]["digest"] = (
        bytes_sha256(raw)
    )
    props = doc["nodes"][0]["properties"]
    props["state"]["count"] = [7]
    props["state_rules"]["count"]["schema"] = {
        "type": "array",
        "items": {"type": "integer"},
        "maxItems": 2,
    }
    gate = next(n for n in doc["nodes"] if n["id"] == "gate")["properties"][
        "route_gate"
    ]
    for source, path in [
        ("input", ["data", "rows", 0, "leaf"]),
        ("input", ["state", 0]),
        ("pre_state", ["count", 1]),  # permitted by type, absent initially
        ("post_state", ["count", 0]),
        ("input", ["run_input", "runtime", 0]),
        ("result", ["runtime", 0]),
    ]:
        gate["cases"][0]["predicate"] = {"present": operand(source, path)}
        write_action(entry, doc)
        load_program(entry, root, actions_v2=True)
    for source, path in [
        ("input", ["data", "rows", 1]),
        ("input", ["data", "rows", "leaf"]),
        ("input", ["data", "rows", 0, "missing"]),
        ("input", ["state", 0, "missing"]),
        ("pre_state", ["count", 2]),
        ("post_state", ["count", "leaf"]),
    ]:
        gate["cases"][0]["predicate"] = {"present": operand(source, path)}
        entry.write_text(json.dumps(doc))
        with pytest.raises(ProgramError) as caught:
            load_program(entry, root, actions_v2=True)
        assert caught.value.evidence.check == "gate_definition_invalid"


# AGENT SHALL VALIDATE RECORD all_operand_sources_against_permitted_values.
@pytest.mark.parametrize("boundary", ["load", "capture", "readmit"])
@pytest.mark.parametrize(
    "case",
    [
        "whole-state",
        "whole-state-root",
        "enum-pre",
        "enum-post",
        "enum-bound",
        "enum-whole",
        "enum-items",
        "whole-data",
        "whole-data-root",
        "whole-data-selection",
        "runner-tail",
        "runner-root",
        "input-root",
    ],
)
def test_gate_permitted_value_paths(tmp_path, monkeypatch, boundary, case):
    entry, root, doc = action_fixture(tmp_path)
    props = doc["nodes"][0]["properties"]
    bindings = {e.get("id"): e for e in doc["edges"]}
    source, path = "input", []
    if case.startswith("enum-"):
        props["state_rules"]["count"]["schema"] = {
            "type": ["integer", "object"],
            "enum": [0],
        }
        if case == "enum-items":
            props["state"]["count"] = [0]
            props["state_rules"]["count"]["schema"] = {
                "type": "array",
                "items": {"type": ["integer", "object"], "enum": [0]},
            }
            source, path = "pre_state", ["count", 0, "absent"]
        elif case in {"enum-pre", "enum-post"}:
            source = "pre_state" if case == "enum-pre" else "post_state"
            path = ["count", "absent"]
        elif case == "enum-bound":
            path = ["state", "absent"]
        else:
            bindings["bind-state"]["properties"]["path"] = ["count", "absent"]
    elif case == "whole-state":
        bindings["bind-state"]["properties"]["path"] = ["count", "absent"]
    elif case == "whole-state-root":
        bindings["bind-state"]["properties"]["path"] = [0]
    elif case == "whole-data":
        bindings["bind-data"]["properties"]["path"] = ["value", "absent"]
    elif case == "whole-data-root":
        bindings["bind-data"]["properties"]["path"] = [0]
    elif case == "whole-data-selection":
        bindings["bind-data"]["properties"]["path"] = ["missing"]
        path = ["data"]
    elif case == "runner-tail":
        source, path = "runner_evidence", ["completed_rounds", "absent"]
    elif case == "runner-root":
        source, path = "runner_evidence", [0]
    elif case == "input-root":
        path = [0]
    gate = next(n for n in doc["nodes"] if n["id"] == "gate")["properties"][
        "route_gate"
    ]
    gate["cases"][0]["predicate"] = {"present": operand(source, path)}
    write_action(entry, doc)
    if boundary == "readmit":
        with monkeypatch.context() as patch:
            patch.setattr(
                "executable_trug.gate_admission.validate_gate", lambda *a, **k: None
            )
            published = snapshot.publish_snapshot(
                snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
            )
        invoke = lambda: snapshot.readmit_snapshot(
            published.snapshot_store, published.snapshot_id, actions_v2=True
        )
    elif boundary == "capture":
        invoke = lambda: snapshot.capture_snapshot(
            entry, root, root / "store", actions_v2=True
        )
    else:
        invoke = lambda: load_program(entry, root, actions_v2=True)
    with pytest.raises((ProgramError, snapshot.SnapshotError)) as caught:
        invoke()
    evidence = (
        caught.value.evidence
        if isinstance(caught.value, ProgramError)
        else caught.value
    )
    assert evidence.check == "gate_definition_invalid"


# AGENT SHALL VALIDATE RECORD runtime_dependent_operand_paths.
@pytest.mark.parametrize(
    "source,path",
    [
        ("result", []),
        ("result", [0, "future", 2]),
        ("person_input", []),
        ("person_input", ["future", 0]),
        ("input", ["run_input", 0, "future"]),
        ("runner_evidence", ["return_counts", "future"]),
        ("runner_evidence", ["independent_checks", "future", 0]),
    ],
)
def test_gate_runtime_permitted_paths(tmp_path, source, path):
    entry, root, doc = action_fixture(tmp_path, kind="person")
    next(n for n in doc["nodes"] if n["id"] == "gate")["properties"]["route_gate"][
        "cases"
    ][0]["predicate"] = {"present": operand(source, path)}
    write_action(entry, doc)
    load_program(entry, root, actions_v2=True)


# AGENT SHALL VALIDATE RECORD schema_path_existence.
@pytest.mark.parametrize(
    "schema,path,allowed",
    [
        ({"type": ["integer", "object"], "enum": [0]}, ["absent"], False),
        ({"type": "object", "const": {"leaf": 7}}, ["leaf"], True),
        ({"type": "object", "const": {"leaf": 7}}, ["missing"], False),
        (
            {"type": "object", "const": {"leaf": 7}, "required": ["missing"]},
            ["leaf"],
            False,
        ),
        (
            {
                "type": "object",
                "enum": [{"leaf": 7}],
                "properties": {"leaf": {"type": "string"}},
            },
            ["leaf"],
            False,
        ),
        (
            {"type": "object", "properties": {"leaf": {"type": "integer"}}},
            ["leaf", "absent"],
            False,
        ),
        (
            {"type": "object", "properties": {"leaf": {"type": "integer"}}},
            ["leaf"],
            True,
        ),
        (
            {"type": "object", "properties": {"leaf": False}, "required": ["leaf"]},
            [],
            False,
        ),
        ({"type": "object", "properties": {"leaf": False}}, [], True),
        ({"type": "object", "additionalProperties": False}, ["leaf"], False),
        ({"type": "object"}, ["future", 0, "leaf"], True),
        ({"type": "array", "items": {"type": "integer"}, "maxItems": 2}, [2], False),
        ({"type": "array", "items": {"type": "integer"}, "maxItems": 2}, [1], True),
        (
            {"type": "array", "items": {"type": ["integer", "object"], "enum": [0]}},
            [0, "leaf"],
            False,
        ),
        ({"type": "array", "items": False, "minItems": 1}, [], False),
        ({"type": "array", "items": False}, [], True),
        ({"type": "object", "const": {}, "enum": [0]}, [], False),
        (False, [], False),
        (True, ["future", 0], True),
    ],
)
def test_gate_schema_path_existence(schema, path, allowed):
    from executable_trug.gate_admission import _permitted_path

    assert _permitted_path(schema, path) is allowed


# AGENT developer SHALL IMPLEMENT FUNCTION run_pr3_mutations.
def run_pr3_mutations():
    """Disposable controls/mutations: python tests/test_gate_admission.py --mutations."""
    import json
    import os
    import shutil
    import subprocess
    import sys
    import tempfile
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    scratch = Path(tempfile.mkdtemp(prefix="pr3-mutations-"))
    predicates = "test_all_predicates_resolve_typed_sources"
    static = "test_gate_static_case_and_otherwise_constraints"
    selection = "test_gate_requires_one_match_and_authored_available_edge"
    pure = "test_gate_is_pure_and_equal_inputs_replay_equally"
    schema = "test_gate_schema_validation_uses_only_captured_local_definitions"
    status = "test_reported_status_needs_declared_mapping_or_independent_check"
    mutations = [
        (
            "complete-operand-path",
            "unresolved_operand_paths or resolvable_nested_operand_paths",
            "gate_admission.py",
            "    _static_operand_path(value, location, action, state_rules, require_definitions)",
            "    pass",
        ),
        (
            "compiler-admission",
            "test_gate_admission_runs_on_load_and_snapshot",
            "actions.py",
            '        validate_gate(\n            result[node["id"]],\n            state_keys,\n            routes,\n            require_definitions=root is not None,\n            state_rules=roots[0]["properties"].get("state_rules"),\n        )',
            "        pass",
        ),
        (
            "captured-path",
            predicates,
            "gates.py",
            'value = resolve_operand(\n        {"source": "definition", "path": operand["path"]}, {"definition": value}\n    )',
            "value = 7",
        ),
        (
            "swap-pre-post",
            predicates,
            "gates.py",
            'sources.get(operand["source"], MISSING)',
            'sources.get({"pre_state":"post_state", "post_state":"pre_state"}.get(operand["source"], operand["source"]), MISSING)',
        ),
        (
            "equals",
            predicates,
            "gates.py",
            'matched = json_equal(value, resolve_captured(arg["constant"], schemas))',
            "matched = True",
        ),
        (
            "field-equals",
            predicates,
            "gates.py",
            "matched = json_equal(value, other)",
            "matched = True",
        ),
        (
            "in",
            predicates,
            "gates.py",
            'matched = any(\n                json_equal(value, item)\n                for item in resolve_captured(arg["set"], schemas)\n            )',
            "matched = True",
        ),
        (
            "present",
            predicates,
            "gates.py",
            "matched = value is not MISSING",
            "matched = True",
        ),
        (
            "schema-valid",
            predicates,
            "gates.py",
            "matched = Draft202012Validator(schema, registry=Registry()).is_valid(value)",
            "matched = True",
        ),
        ("all", predicates, "gates.py", "pending.extend(arg)", "pass"),
        (
            "otherwise",
            predicates,
            "gates.py",
            'matches = [action.gate["cases"][-1]]',
            'matches = [action.gate["cases"][0]]',
        ),
        *[
            (
                "duplicate-" + key,
                static,
                "gate_admission.py",
                "if len({c[key] for c in cases}) != len(cases):",
                'if key != "'
                + key
                + '" and len({c[key] for c in cases}) != len(cases):',
            )
            for key in ("id", "outcome", "edge")
        ],
        (
            "unknown-source",
            static,
            "gate_admission.py",
            'or value["source"] not in SOURCES',
            "or False",
        ),
        (
            "unknown-form",
            static,
            "gate_admission.py",
            'refuse_gate(location, "closed fixed predicate form", rule)',
            "continue",
        ),
        (
            "otherwise-proof",
            static,
            "gate_admission.py",
            'not disjoint(a["predicate"], b["predicate"], action.definitions)',
            "False",
        ),
        (
            "first-match",
            selection,
            "gates.py",
            "if len(matches) != 1:",
            "if not matches:",
        ),
        (
            "no-match-fallback",
            selection,
            "gates.py",
            "if len(matches) != 1:",
            'if not matches:\n            matches = [action.gate["cases"][0]]\n        if len(matches) != 1:',
        ),
        (
            "availability",
            selection,
            "gates.py",
            'case["edge"] not in available_edges',
            "False",
        ),
        (
            "authored",
            selection,
            "gates.py",
            'case["edge"] not in authored_edges',
            "False",
        ),
        (
            "clock-read",
            pure,
            "gates.py",
            "validate_gate(action)",
            'validate_gate(action)\n        __import__("time").time()',
        ),
        (
            "external-read",
            pure,
            "gates.py",
            "validate_gate(action)",
            'validate_gate(action)\n        open("/tmp/external-evidence").read()',
        ),
        (
            "state-write",
            pure,
            "gates.py",
            "validate_gate(action)",
            'validate_gate(action)\n        sources["pre_state"]["count"] = 99',
        ),
        (
            "live-schema",
            schema,
            "gates.py",
            'schema = resolve_captured(arg["schema"], schemas)',
            'schema = __import__("pathlib").Path("schema.json").read_text()',
        ),
        (
            "remote-schema",
            schema,
            "gate_admission.py",
            'refuse_gate(location, "local fragment reference only", value)',
            "pass",
        ),
        (
            "status-route",
            status,
            "gates.py",
            "case = matches[0]",
            'case = matches[0]\n        if "status" in sources["result"]:\n            case = next((c for c in action.gate["cases"] if c["edge"] == sources["result"]["status"]), case)',
        ),
    ]
    mutations.extend(
        [
            (
                "whole-state-selection",
                "permitted_value_paths",
                "gate_admission.py",
                'if props["source"] == "state":',
                "if False:",
            ),
            (
                "whole-input-selections",
                "permitted_value_paths",
                "gate_admission.py",
                "list(bindings.values()) if not path else [bindings.get(path[0])]",
                "[] if not path else [bindings.get(path[0])]",
            ),
            (
                "enum-narrowing",
                "permitted_value_paths or schema_path_existence",
                "gate_admission.py",
                'if "const" in schema or "enum" in schema:',
                'if "const" in schema:',
            ),
            (
                "const-narrowing",
                "permitted_value_paths or schema_path_existence",
                "gate_admission.py",
                'if "const" in schema or "enum" in schema:',
                'if "enum" in schema:',
            ),
            (
                "finite-schema-validation",
                "schema_path_existence",
                "gate_admission.py",
                "validator.is_valid(candidate)",
                "True",
            ),
            (
                "schema-types",
                "schema_path_existence or permitted_value_paths",
                "gate_admission.py",
                "types = [types] if isinstance(types, str) else types",
                'types = ["object", "array"]',
            ),
            (
                "schema-properties",
                "schema_path_existence",
                "gate_admission.py",
                'properties = schema.get("properties", {})',
                "properties = {}",
            ),
            (
                "schema-required",
                "schema_path_existence",
                "gate_admission.py",
                'required = set(schema.get("required", []))',
                "required = set()",
            ),
            (
                "pre-state-analysis",
                "permitted_value_paths",
                "gate_admission.py",
                'if source in {"pre_state", "post_state"}:',
                'if source == "post_state":',
            ),
            (
                "post-state-analysis",
                "permitted_value_paths",
                "gate_admission.py",
                'if source in {"pre_state", "post_state"}:',
                'if source == "pre_state":',
            ),
            (
                "runner-evidence-analysis",
                "permitted_value_paths",
                "gate_admission.py",
                'elif source == "runner_evidence":',
                "elif False:",
            ),
            (
                "run-input-contract",
                "runtime_permitted_paths",
                "gate_admission.py",
                "binding_schema = True  # Run input has no captured value contract.",
                "binding_schema = False",
            ),
            (
                "result-contract",
                "runtime_permitted_paths",
                "gate_admission.py",
                "schema = True\n    if source",
                'schema = source != "result"\n    if source',
            ),
            (
                "person-input-contract",
                "runtime_permitted_paths",
                "gate_admission.py",
                "schema = True\n    if source",
                'schema = source != "person_input"\n    if source',
            ),
        ]
    )
    mutations.extend(
        [
            (
                "captured-data-analysis",
                "permitted_value_paths",
                "gate_admission.py",
                'elif props["source"] == "data" and require_definitions:',
                "elif False:",
            ),
            (
                "bound-input-analysis",
                "permitted_value_paths",
                "gate_admission.py",
                'elif source == "input":',
                "elif False:",
            ),
        ]
    )
    results = []
    for name, test, file, before, after in mutations:
        copy = scratch / name
        shutil.copytree(
            repo / "src", copy / "src", ignore=shutil.ignore_patterns("__pycache__")
        )
        (copy / "tests").mkdir()
        for testfile in (
            "test_actions_v2.py",
            "test_route_gates.py",
            "test_gate_admission.py",
        ):
            shutil.copyfile(repo / "tests" / testfile, copy / "tests" / testfile)
        env = dict(
            os.environ, PYTHONPATH=str(copy / "src"), PYTHONDONTWRITEBYTECODE="1"
        )
        command = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "tests/test_route_gates.py",
            "tests/test_gate_admission.py",
            "-k",
            test,
            "--basetemp=" + str(copy / "temp"),
        ]
        control = subprocess.run(
            command, cwd=copy, env=env, capture_output=True, text=True, check=False
        )
        (scratch / (name + ".control.log")).write_text(control.stdout + control.stderr)
        if control.returncode != 0:
            raise RuntimeError(f"positive control failed: {name}; {scratch}")
        path = copy / "src/executable_trug" / file
        text = path.read_text()
        if text.count(before) != 1:
            raise RuntimeError(f"mutation target not unique: {name}; {scratch}")
        path.write_text(text.replace(before, after))
        mutant = subprocess.run(
            command, cwd=copy, env=env, capture_output=True, text=True, check=False
        )
        output = mutant.stdout + mutant.stderr
        (scratch / (name + ".mutant.log")).write_text(output)
        killed = (
            mutant.returncode == 1
            and "FAILED tests/" in output
            and "ERROR collecting" not in output
        )
        results.append(
            {
                "mutation": name,
                "test": test,
                "control_exit": control.returncode,
                "mutant_exit": mutant.returncode,
                "killed": killed,
            }
        )
        print(json.dumps(results[-1]), flush=True)
    (scratch / "report.json").write_text(
        json.dumps({"logs": str(scratch), "results": results}, indent=2)
    )
    print("Mutation logs: " + str(scratch), flush=True)
    return 0 if all(r["killed"] for r in results) else 1


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["--mutations"]:
        raise SystemExit("usage: python tests/test_gate_admission.py --mutations")
    raise SystemExit(run_pr3_mutations())
