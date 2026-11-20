# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR10 whole-content/path proofs; expectations come from Actions §4."""

import copy
import json

import pytest
from test_actions_v2 import action_fixture, action_properties, write_action

from executable_trug import snapshot
from executable_trug.admission import AdmissionError
from executable_trug.identity import bytes_sha256
from executable_trug.model_admission import scan_model_output
from executable_trug.program import ProgramError, load_program


def field(source, path=()):
    return {"source": source, "path": list(path)}


def comparison(left, right):
    return {"field_equals": {"left": left, "right": right}}


def full_check():
    return {
        "all": [
            comparison(field("result"), field("input", ["data"])),
            comparison(field("post_state"), field("pre_state")),
        ]
    }


def props(doc, identity):
    return next(n["properties"] for n in doc["nodes"] if n["id"] == identity)


def add_action(root, doc, identity, kind="program", *, state=True):
    template = next(n for n in doc["nodes"] if n["id"] == "act")
    node = copy.deepcopy(template)
    node["id"] = identity
    node["properties"].update(
        action_kind=kind,
        gate_id=identity + "-gate",
        kind="decision" if kind == "person" else "observation",
    )
    surface = node["properties"]["command_surface"]
    surface["model"] = "offline-model" if kind == "model" else None
    bindings = [
        e for e in doc["edges"] if e.get("relation") == "BINDS" and e["to_id"] == "act"
    ]
    surface["bindings"] = []
    for binding in bindings:
        if not state and binding["properties"]["source"] == "state":
            continue
        b = copy.deepcopy(binding)
        b.update(id=identity + "-" + b["id"], to_id=identity)
        surface["bindings"].append(b["id"])
        doc["edges"].append(b)
    raw = (
        json.dumps({"action_id": identity, "action_kind": kind}).encode()
        if kind in {"model", "person"}
        else b'print("inert fixture")\n'
    )
    path = identity + ".json"
    (root / path).write_bytes(raw)
    endpoint = copy.deepcopy(next(n for n in doc["nodes"] if n["id"] == "endpoint"))
    endpoint.update(
        id=identity + "-endpoint",
        properties={"path": path, "digest": bytes_sha256(raw)},
    )
    gate = copy.deepcopy(next(n for n in doc["nodes"] if n["id"] == "gate"))
    gate["id"] = identity + "-gate"
    doc["nodes"].extend([node, endpoint, gate])
    doc["edges"].extend(
        [
            {"from_id": identity, "to_id": endpoint["id"], "relation": "TO"},
            {"from_id": "actor", "to_id": endpoint["id"], "relation": "MAY"},
        ]
    )
    props(doc, "root")["max_steps"] = 20
    doc["nodes"][0]["contains"] = [n["id"] for n in doc["nodes"][1:]]
    return node


def routes(doc, identity, cases):
    doc["edges"] = [
        e
        for e in doc["edges"]
        if not (e["from_id"] == identity and e["relation"] in {"ROUTES", "RETURNS_TO"})
    ]
    gate_id = props(doc, identity)["gate_id"]
    gate = props(doc, gate_id)["route_gate"]
    gate["cases"] = []
    for index, (target, predicate, returning) in enumerate(cases):
        edge = f"{identity}-edge-{index}"
        outcome = f"{identity}-outcome-{index}"
        gate["cases"].append(
            {
                "id": f"c{index}",
                "outcome": outcome,
                "edge": edge,
                "predicate": predicate,
            }
        )
        doc["edges"].append(
            {
                "id": edge,
                "from_id": identity,
                "to_id": target,
                "relation": "RETURNS_TO" if returning else "ROUTES",
                "properties": {"on": outcome},
            }
        )


def admit(entry, root, doc):
    write_action(entry, doc)
    return load_program(entry, root, actions_v2=True)


def refused(entry, root, doc, check=None):
    with pytest.raises(ProgramError) as caught:
        admit(entry, root, doc)
    evidence = caught.value.evidence
    assert evidence is not None
    if check:
        assert evidence.check == check
    assert any("SPEC-261005" in c for c in evidence.citations)


# AGENT SHALL VALIDATE RECORD model_paths_and_returns.
@pytest.mark.parametrize("fault", [None, "alternate", "return", "bridge"])
def test_every_model_path_and_return_has_a_check_or_review(tmp_path, fault):
    entry, root, doc = action_fixture(tmp_path, "model")
    add_action(root, doc, "bridge")
    add_action(root, doc, "second", "model", state=False)
    # A non-model branch decision must not hide an unchecked return or model joint.
    routes(doc, "act", [("bridge", full_check(), False)])
    label = field("input", ["data"])
    choose = {"equals": {"field": label, "constant": {"value": 7}}}
    routes(
        doc, "bridge", [("second", choose, False), ("done", {"otherwise": True}, False)]
    )
    routes(doc, "second", [("done", full_check(), False)])
    if fault == "alternate":
        routes(doc, "second", [("done", {"otherwise": True}, False)])
    elif fault == "return":
        from test_action_cycles import count_case

        # The cycle guard is valid; only raw forwarding on the RETURN is wrong.
        add_action(root, doc, "review", "person")
        props(doc, "review")["bound"] = 2
        routes(doc, "act", [("review", {"otherwise": True}, False)])
        routes(
            doc,
            "review",
            [
                ("act", count_case("review", [0, 1]), True),
                ("bridge", count_case("review", [2]), False),
            ],
        )
    elif fault == "bridge":
        # Shape-only code cannot make a model's fact independently true.
        routes(doc, "act", [("bridge", {"present": field("result")}, False)])
    if fault:
        refused(entry, root, doc)
    else:
        admit(entry, root, doc)


# AGENT SHALL VALIDATE RECORD independent_proceeding_content.
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "one-field",
        "self",
        "post-state",
        "two-model-fields",
        "unchecked-state",
        "state-binding",
    ],
)
def test_entire_proceeding_content_has_independent_operand_provenance(tmp_path, fault):
    entry, root, doc = action_fixture(tmp_path, "model")
    predicate = full_check()
    operands = predicate["all"][0]["field_equals"]
    if fault == "one-field":
        operands["left"] = field("result", ["echo"])
    elif fault == "self":
        operands["right"] = field("result")
    elif fault == "post-state":
        operands["right"] = field("post_state", ["count"])
    elif fault == "two-model-fields":
        operands.update(
            left=field("result", ["value"]), right=field("result", ["expected"])
        )
    elif fault == "unchecked-state":
        predicate["all"].pop()
    elif fault == "state-binding":
        # A bound pre-state value is independent of this call (positive case).
        operands["right"] = field("input", ["state"])
    routes(doc, "act", [("done", predicate, False)])
    if fault not in {None, "state-binding"}:
        refused(
            entry,
            root,
            doc,
            "model_route_invalid"
            if fault in {"self", "post-state", "two-model-fields"}
            else "model_adjacency_invalid",
        )
    else:
        admit(entry, root, doc)


# AGENT SHALL VALIDATE RECORD weak_checks.
@pytest.mark.parametrize(
    "predicate",
    [
        {"present": field("result")},
        {
            "schema_valid": {
                "field": field("result"),
                "schema": {"value": {"type": "object"}},
            }
        },
        {"in": {"field": field("result"), "set": {"value": [7]}}},
        {"equals": {"field": field("result"), "constant": {"value": 7}}},
        comparison(field("result"), field("result")),
        {"otherwise": True},
    ],
)
def test_shape_constant_membership_and_self_assertion_do_not_verify_fact(
    tmp_path, predicate
):
    entry, root, doc = action_fixture(tmp_path, "model")
    if "otherwise" not in predicate:
        predicate = {
            "all": [predicate, comparison(field("post_state"), field("pre_state"))]
        }
    routes(doc, "act", [("done", predicate, False)])
    refused(entry, root, doc)


# AGENT SHALL VALIDATE RECORD reviewed_person_joint.
@pytest.mark.parametrize(
    "fault", [None, "raw-forwarding", "missing-review", "partial-review"]
)
def test_reviewed_person_input_proceeds_without_independent_model_forwarding(
    tmp_path, fault
):
    entry, root, doc = action_fixture(tmp_path, "model")
    add_action(root, doc, "review", "person", state=fault != "missing-review")
    add_action(root, doc, "second", "model", state=fault == "raw-forwarding")
    if fault == "partial-review":
        next(e for e in doc["edges"] if e.get("id") == "review-bind-state")[
            "properties"
        ]["path"] = ["count", "nested"]
        # Nested path must exist for static admission; still cannot review a whole field.
        props(doc, "root")["state"] = {"count": {"nested": 0, "other": 1}}
        props(doc, "root")["state_rules"]["count"]["schema"] = {"type": "object"}
    routes(doc, "act", [("review", {"otherwise": True}, False)])
    # Person gate reads fresh input; it is not a model-controlled route label.
    routes(
        doc,
        "review",
        [
            (
                "second",
                {
                    "equals": {
                        "field": field("person_input"),
                        "constant": {"value": "ACCEPT"},
                    }
                },
                False,
            ),
            ("done", {"otherwise": True}, False),
        ],
    )
    routes(doc, "second", [("done", full_check(), False)])
    # Even the formerly positive no-state-binding case has no declared
    # transport for the reviewed person's value. PR12 must supply that proof.
    refused(entry, root, doc, "model_provenance_invalid")


# AGENT SHALL VALIDATE RECORD model_discriminator.
@pytest.mark.parametrize("path", [["label"], ["other", "unchecked"], []])
def test_model_field_cannot_select_continuing_edge(tmp_path, path):
    entry, root, doc = action_fixture(tmp_path, "model")
    predicate = full_check()
    predicate["all"].append(
        {"equals": {"field": field("result", path), "constant": {"value": "done"}}}
    )
    routes(doc, "act", [("done", predicate, False)])
    refused(entry, root, doc, "model_route_invalid")


@pytest.mark.parametrize("boundary", ["load", "capture", "publish", "readmit"])
def test_model_admission_on_every_definition_boundary(tmp_path, boundary):
    entry, root, doc = action_fixture(tmp_path, "model")
    if boundary in {"publish", "readmit"}:
        candidate = snapshot.capture_snapshot(
            entry, root, root / "store", actions_v2=True
        )
        if boundary == "readmit":
            candidate = snapshot.publish_snapshot(candidate)
        # Frozen definition edit is an identity refusal, never reinterpreted.
        rail_path = candidate.tree / "rail.json"
        rail_path.chmod(0o600)
        rail_path.write_bytes(rail_path.read_bytes() + b" ")
    else:
        routes(doc, "act", [("done", {"otherwise": True}, False)])
        write_action(entry, doc)
    with pytest.raises((ProgramError, snapshot.SnapshotError)):
        if boundary == "load":
            load_program(entry, root, actions_v2=True)
        elif boundary == "capture":
            snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
        elif boundary == "publish":
            snapshot.publish_snapshot(candidate)
        else:
            snapshot.readmit_snapshot(
                candidate.snapshot_store, candidate.snapshot_id, actions_v2=True
            )


@pytest.mark.parametrize(
    "key",
    [
        "route",
        "destination",
        "outcome",
        "next_step",
        "control_command",
        "selected_edge",
        "Route",
        "nextStep",
        "destinationId",
        "route_id",
        "edgeId",
        "transition",
        "next_node",
    ],
)
def test_nested_model_route_disobedience_scan(key):
    scan_model_output(
        {"content": "the next step mentions a route", "values": [1, {"fact": 7}]}
    )
    with pytest.raises(AdmissionError) as caught:
        scan_model_output({"content": [{"nested": {key: "done"}}]})
    assert caught.value.evidence.check == "model_route_disobedience"
    assert caught.value.evidence.citations


@pytest.mark.parametrize("kind", ["child", "fan_out", "agent_program"])
def test_opaque_paths_are_explicitly_refused(tmp_path, kind):
    entry, root, doc = action_fixture(tmp_path, "model")
    action_properties(doc)["action_kind"] = kind
    refused(entry, root, doc, "unsupported_feature")


@pytest.mark.parametrize("kind", ["child", "fan_out", "agent_program"])
def test_path_analyzer_explicitly_refuses_opaque_interiors(tmp_path, kind):
    from executable_trug.actions import compile_actions
    from executable_trug.model_admission import validate_model_admission

    _, root, doc = action_fixture(tmp_path, "model")
    actions = compile_actions(doc, root)
    action_properties(doc)["action_kind"] = kind
    with pytest.raises(AdmissionError) as caught:
        validate_model_admission(doc, actions)
    assert caught.value.evidence.check == "unsupported_feature"
    assert any(
        "Only tool, program, model and person actions are supported" in c
        for c in caught.value.evidence.citations
    )


def test_unverified_terminal_is_an_explicit_escape_not_generic_success(tmp_path):
    entry, root, doc = action_fixture(tmp_path, "model")
    next(n for n in doc["nodes"] if n["id"] == "done")["id"] = "unverified"
    doc["nodes"][0]["contains"] = [n["id"] for n in doc["nodes"][1:]]
    routes(doc, "act", [("unverified", {"present": field("result")}, False)])
    admit(entry, root, doc)
    # Authored name, not a task string or assumed terminal correctness.
    next(n for n in doc["nodes"] if n["id"] == "unverified")["id"] = "done"
    doc["nodes"][0]["contains"] = [n["id"] for n in doc["nodes"][1:]]
    routes(doc, "act", [("done", {"present": field("result")}, False)])
    refused(entry, root, doc)


def test_retained_runner_operand_is_independent_not_model_self_report(tmp_path):
    entry, root, doc = action_fixture(tmp_path, "model")
    predicate = full_check()
    predicate["all"][0]["field_equals"]["right"] = field(
        "runner_evidence", ["independent_checks", "measured"]
    )
    routes(doc, "act", [("done", predicate, False)])
    admit(entry, root, doc)


@pytest.mark.parametrize("tag", ["type", "kind", "operation", "action"])
def test_structured_model_control_values_are_scanned(tag):
    with pytest.raises(AdmissionError) as caught:
        scan_model_output({"payload": [{tag: "route", "value": "done"}]})
    assert caught.value.evidence.check == "model_route_disobedience"
    scan_model_output({tag: "incidental route prose"})


# AGENT developer SHALL IMPLEMENT FUNCTION run_pr10_mutations.
def run_pr10_mutations():
    """Disposable positive controls and permissive mechanism mutations."""
    import tempfile
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="pr10-mutations-") as directory:
        return _run_mutation_cases(repo, Path(directory))


def _run_mutation_cases(repo, scratch):
    import os
    import shutil
    import subprocess
    import sys

    mutations = [
        (
            "missing-result-receipt",
            "test_review_requires_result_transport",
            "model_admission.py",
            "if unchecked_result:",
            "if False:",
        ),
        (
            "result-debt-erased",
            "test_review_requires_result_transport",
            "model_admission.py",
            "next_unchecked_result = not result_checked",
            "next_unchecked_result = False",
        ),
        (
            "result-equals-state",
            "test_review_requires_result_transport",
            "model_admission.py",
            "if unchecked_result:",
            "if unchecked_result and dirty:",
        ),
        (
            "skip-alternate-gate",
            "test_every_model_path_and_return_has_a_check_or_review",
            "model_admission.py",
            'for case in action.gate["cases"]:',
            'for case in ([] if current == "second" else action.gate["cases"]):',
        ),
        (
            "partial-content",
            "test_entire_proceeding_content_has_independent_operand_provenance",
            "model_admission.py",
            'and path[: len(f["path"])] == f["path"]',
            "and True",
        ),
        (
            "self-provenance",
            "test_entire_proceeding_content_has_independent_operand_provenance",
            "model_admission.py",
            'if source != "input":\n        return False',
            'if source != "input":\n        return True',
        ),
        (
            "weak-check",
            "test_shape_constant_membership_and_self_assertion_do_not_verify_fact",
            "model_admission.py",
            'for rule in _rules(predicate):\n        if "field_equals" in rule:',
            'for rule in _rules(predicate):\n        checked.extend(_fields(rule))\n        if "field_equals" in rule:',
        ),
        (
            "reviewed-transport",
            "test_reviewed_transport_cannot_be_invented",
            "model_admission.py",
            "if review_required:\n                    refuse_model(",
            "if False:\n                    refuse_model(",
        ),
        (
            "stop-at-return",
            "test_reviewed_transport_cannot_be_invented",
            "model_admission.py",
            "                else:\n                    pending.append(",
            '                elif target["id"] != origin:\n                    pending.append(',
        ),
        (
            "stale-review",
            "test_review_does_not_cover_a_subsequent_unchecked_writer",
            "model_admission.py",
            'elif action.kind != "person":',
            "elif False:",
        ),
        (
            "missing-review",
            "test_person_terminal_receives_whole_model_state",
            "model_admission.py",
            "if not set(dirty) <= selected:",
            "if False:",
        ),
        (
            "count-enum-intersection",
            "test_count_schema_constraints_intersect",
            "gate_admission.py",
            'for constraint in ("const", "enum"):',
            'for constraint in ("const",):',
        ),
        (
            "discriminator-case",
            "test_mixed_case_control_discriminators_at_every_depth",
            "model_admission.py",
            'normalized_key in {"type", "kind", "operation", "action"}',
            'key in {"type", "kind", "operation", "action"}',
        ),
        (
            "model-route-label",
            "test_model_field_cannot_select_continuing_edge",
            "model_admission.py",
            'and field["source"] in {"result", "post_state"}',
            "and False",
        ),
        (
            "no-cycle-proof",
            "test_every_model_person_cycle_has_positive_bound_and_limit_edge",
            "model_admission.py",
            "validate_action_cycles(\n        nodes, actions, routes, require_definitions=require_definitions\n    )",
            "pass",
        ),
        (
            "no-count-partition",
            "test_every_model_person_cycle_has_positive_bound_and_limit_edge",
            "model_admission.py",
            "validate_count_partition(\n                actions[source],\n                edge,\n                edges,\n                bound,\n                require_definitions=require_definitions,\n            )",
            "pass",
        ),
        (
            "opaque-interior",
            "test_path_analyzer_explicitly_refuses_opaque_interiors",
            "model_admission.py",
            'if properties.get("action_kind") in {"child", "fan_out", "agent_program"}:',
            "if False:",
        ),
        (
            "no-disobedience",
            "test_nested_model_route_disobedience_scan",
            "model_admission.py",
            "if normalized_key in CONTROL_KEYS:",
            "if False:",
        ),
    ]
    results = []
    for name, test, file, before, after in mutations:
        copy = scratch / name
        shutil.copytree(
            repo / "src", copy / "src", ignore=shutil.ignore_patterns("__pycache__")
        )
        (copy / "tests").mkdir()
        for f in [
            "test_actions_v2.py",
            "test_model_admission.py",
            "test_action_cycles.py",
            "test_pr10_repairs.py",
            "test_pr10_result_review.py",
        ]:
            shutil.copyfile(repo / "tests" / f, copy / "tests" / f)
        env = dict(
            os.environ,
            PYTHONPATH=str(copy / "src"),
            PYTHONDONTWRITEBYTECODE="1",
            TMPDIR=str(copy),
        )
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "tests/test_model_admission.py",
            "tests/test_action_cycles.py",
            "tests/test_pr10_repairs.py",
            "tests/test_pr10_result_review.py",
            "-k",
            test,
            "--basetemp=" + str(copy / "pytest"),
        ]
        control = subprocess.run(
            cmd, cwd=copy, env=env, capture_output=True, text=True, check=False
        )
        (scratch / (name + ".control.log")).write_text(control.stdout + control.stderr)
        if control.returncode:
            raise RuntimeError(
                "failed control " + name + " " + control.stdout + control.stderr
            )
        path = copy / "src/executable_trug" / file
        text = path.read_text()
        if text.count(before) != 1:
            raise RuntimeError("target count " + name + " " + str(text.count(before)))
        path.write_text(text.replace(before, after))
        mutant = subprocess.run(
            cmd, cwd=copy, env=env, capture_output=True, text=True, check=False
        )
        output = mutant.stdout + mutant.stderr
        (scratch / (name + ".mutant.log")).write_text(output)
        killed = (
            mutant.returncode == 1
            and "FAILED tests/" in output
            and "ERROR collecting" not in output
        )
        row = {
            "mutation": name,
            "test": test,
            "control_exit": control.returncode,
            "mutant_exit": mutant.returncode,
            "killed": killed,
        }
        results.append(row)
        print(json.dumps(row), flush=True)
        shutil.rmtree(copy)
    (scratch / "results.json").write_text(json.dumps(results, indent=2))
    return 0 if all(row["killed"] for row in results) else 1


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["--mutations"]:
        raise SystemExit("usage: python tests/test_model_admission.py --mutations")
    raise SystemExit(run_pr10_mutations())
