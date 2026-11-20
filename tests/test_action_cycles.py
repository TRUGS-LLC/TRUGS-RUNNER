# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR10: sensitive cycles must cross a fixed, count-selected bounded return."""

import pytest
from test_actions_v2 import action_fixture, action_properties
from test_model_admission import (
    add_action,
    admit,
    field,
    full_check,
    props,
    refused,
    routes,
)

from executable_trug.program import available_routes


def count_case(identity, values):
    return {
        "in": {
            "field": field("runner_evidence", ["return_counts", identity]),
            "set": {"value": values},
        }
    }


def cycle_fixture(tmp_path, kind, bound=2):
    entry, root, doc = action_fixture(tmp_path, kind)
    action_properties(doc)["bound"] = bound
    before = count_case("act", [0, 1])
    limit = count_case("act", [2])
    if kind == "model":
        before = {"all": [before, full_check()]}
        limit = {"all": [limit, full_check()]}
    routes(doc, "act", [("act", before, True), ("done", limit, False)])
    return entry, root, doc


# AGENT SHALL VALIDATE RECORD sensitive_cycle_partition.
@pytest.mark.parametrize("kind", ["person", "model"])
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "zero",
        "boolean",
        "unbounded",
        "missing-limit",
        "same-destination",
        "same-count",
        "gap",
        "state-counter",
        "boolean-counter",
        "routes-cycle",
        "limit-context",
    ],
)
def test_every_model_person_cycle_has_positive_bound_and_limit_edge(
    tmp_path, kind, fault
):
    entry, root, doc = cycle_fixture(tmp_path, kind)
    p = action_properties(doc)
    cases = props(doc, "gate")["route_gate"]["cases"]
    returning = cases[0]["predicate"]
    limit = cases[1]["predicate"]
    before_count = returning["all"][0] if kind == "model" else returning
    limit_count = limit["all"][0] if kind == "model" else limit
    if fault in {"zero", "boolean", "unbounded"}:
        p["bound"] = {"zero": 0, "boolean": True, "unbounded": None}[fault]
    elif fault == "missing-limit":
        routes(doc, "act", [("act", returning, True)])
    elif fault == "same-destination":
        next(e for e in doc["edges"] if e.get("id") == cases[1]["edge"])["to_id"] = (
            "act"
        )
    elif fault == "same-count":
        limit_count["in"]["set"] = {"value": [1]}
    elif fault == "gap":
        before_count["in"]["set"] = {"value": [0]}
    elif fault == "state-counter":
        before_count["in"]["field"] = field("pre_state", ["count"])
    elif fault == "boolean-counter":
        before_count["in"]["set"] = {"value": [False, True]}
    elif fault == "routes-cycle":
        next(e for e in doc["edges"] if e.get("id") == cases[0]["edge"])["relation"] = (
            "ROUTES"
        )
    elif fault == "limit-context":
        cases[1]["predicate"] = {
            "all": [
                limit,
                {
                    "present": field("person_input")
                    if kind == "person"
                    else field("input", ["data"])
                },
            ]
        }
    if fault:
        refused(entry, root, doc)
    else:
        program = admit(entry, root, doc)
        node = program.nodes["act"]
        assert available_routes(node, {"returns": {"act": 0}}) == {cases[0]["outcome"]}
        assert available_routes(node, {"returns": {"act": 2}}) == {cases[1]["outcome"]}


@pytest.mark.parametrize("fault", [None, "unbounded-program", "bypass"])
def test_cycle_bound_is_on_return_even_when_authored_by_program(tmp_path, fault):
    entry, root, doc = action_fixture(tmp_path, "person")
    add_action(root, doc, "back")
    props(doc, "back")["bound"] = 2 if fault != "unbounded-program" else None
    routes(doc, "act", [("back", {"otherwise": True}, False)])
    routes(
        doc,
        "back",
        [
            ("act", count_case("back", [0, 1]), True),
            ("done", count_case("back", [2]), False),
        ],
    )
    if fault == "bypass":
        routes(
            doc,
            "act",
            [
                ("act", {"present": field("person_input")}, False),
                ("back", {"otherwise": True}, False),
            ],
        )
    if fault:
        refused(entry, root, doc)
    else:
        admit(entry, root, doc)


def test_large_bound_uses_partition_proof_not_count_enumeration(tmp_path):
    entry, root, doc = action_fixture(tmp_path, "person")
    action_properties(doc)["bound"] = 10**12

    def schema(low, high):
        return {
            "schema_valid": {
                "field": field("runner_evidence", ["return_counts", "act"]),
                "schema": {
                    "value": {"type": "integer", "minimum": low, "maximum": high}
                },
            }
        }

    routes(
        doc,
        "act",
        [("act", schema(0, 10**12 - 1), True), ("done", schema(10**12, 10**12), False)],
    )
    admit(entry, root, doc)


def test_deterministic_cycle_remains_outside_sensitive_cycle_rule(tmp_path):
    entry, root, doc = action_fixture(tmp_path, "program")
    routes(
        doc,
        "act",
        [
            ("act", {"present": field("result")}, False),
            ("done", {"otherwise": True}, False),
        ],
    )
    admit(entry, root, doc)


def test_count_partition_references_are_resolved_at_capture(tmp_path):
    import json

    from test_actions_v2 import write_action

    from executable_trug import snapshot
    from executable_trug.identity import bytes_sha256

    entry, root, doc = cycle_fixture(tmp_path, "person")
    raw = json.dumps({"before": [0, 1], "limit": [2]}).encode()
    (root / "file.txt").write_bytes(raw)
    props(doc, "file")["digest"] = bytes_sha256(raw)
    # The fixture's DATA binding reads value; keep that selected value available.
    raw = json.dumps({"value": 7, "before": [0, 1], "limit": [2]}).encode()
    (root / "file.txt").write_bytes(raw)
    props(doc, "file")["digest"] = bytes_sha256(raw)
    cases = props(doc, "gate")["route_gate"]["cases"]
    for case, name in zip(cases, ["before", "limit"], strict=True):
        case["predicate"]["in"]["set"] = {"definition": "file", "path": [name]}
    admit(entry, root, doc)
    candidate = snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
    candidate.cleanup()
    # A correctly pinned but overlapping referenced count still refuses.
    raw = json.dumps({"value": 7, "before": [0, 1], "limit": [1]}).encode()
    (root / "file.txt").write_bytes(raw)
    props(doc, "file")["digest"] = bytes_sha256(raw)
    refused(entry, root, doc, "action_cycle_invalid")
    write_action(entry, doc)
    with pytest.raises(snapshot.SnapshotError):
        snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
