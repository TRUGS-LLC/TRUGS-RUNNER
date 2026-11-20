# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Check result transport, schema intersection and model-result tags."""

import pytest
from test_action_cycles import count_case
from test_actions_v2 import action_fixture, write_action
from test_model_admission import (
    add_action,
    admit,
    comparison,
    field,
    full_check,
    props,
    refused,
    routes,
)

from executable_trug import snapshot
from executable_trug.admission import AdmissionError
from executable_trug.gates import evaluate_predicate
from executable_trug.model_admission import scan_model_output


def remove_state_binding(doc, identity):
    ids = {
        e["id"]
        for e in doc["edges"]
        if e["relation"] == "BINDS"
        and e["to_id"] == identity
        and e["properties"]["source"] == "state"
    }
    doc["edges"] = [e for e in doc["edges"] if e.get("id") not in ids]
    surface = props(doc, identity)["command_surface"]
    surface["bindings"] = [b for b in surface["bindings"] if b not in ids]


def person_accept():
    return {"equals": {"field": field("person_input"), "constant": {"value": "ACCEPT"}}}


# AGENT SHALL VALIDATE RECORD reviewed_transport_provenance.
@pytest.mark.parametrize(
    "shape",
    [
        "later-gate",
        "three-models",
        "two-reviews",
        "bridge",
        "return-origin",
        "return-second",
        "empty-state",
        "independent-later-check",
    ],
)
@pytest.mark.parametrize("boundary", ["load", "capture"])
@pytest.mark.parametrize("result_checked", [False, True])
def test_reviewed_transport_cannot_be_invented(
    tmp_path, shape, boundary, result_checked
):
    entry, root, doc = action_fixture(tmp_path, "model")
    add_action(root, doc, "review", "person")
    add_action(root, doc, "second", "model", state=False)
    predicate = full_check()["all"][0] if result_checked else {"otherwise": True}
    routes(doc, "act", [("review", predicate, False)])
    routes(doc, "review", [("second", person_accept(), False)])
    raw_check = {
        "all": [
            comparison(field("result"), field("pre_state", ["count"])),
            comparison(field("post_state"), field("pre_state")),
        ]
    }
    routes(doc, "second", [("done", raw_check, False)])
    if shape == "three-models":
        add_action(root, doc, "first", "model", state=False)
        props(doc, "root")["entry"] = "first"
        routes(doc, "first", [("act", full_check(), False)])
    elif shape in {"two-reviews", "bridge"}:
        add_action(
            root, doc, "middle", "person" if shape == "two-reviews" else "program"
        )
        routes(doc, "review", [("middle", person_accept(), False)])
        routes(doc, "middle", [("second", {"otherwise": True}, False)])
    elif shape in {"return-origin", "return-second"}:
        returning = "act" if shape == "return-origin" else "second"
        props(doc, "review")["bound"] = 1
        routes(
            doc,
            "review",
            [
                (returning, count_case("review", [0]), True),
                ("done", count_case("review", [1]), False),
            ],
        )
        if shape == "return-second":
            routes(doc, "second", [("review", {"otherwise": True}, False)])
    elif shape == "empty-state":
        props(doc, "root")["state"] = {}
        props(doc, "root")["state_rules"] = {}
        remove_state_binding(doc, "review")
        routes(doc, "second", [("done", full_check(), False)])
        # Empty state plus a checked result has no outstanding review debt.
        routes(doc, "act", [("review", {"otherwise": True}, False)])
    elif shape == "independent-later-check":
        routes(doc, "second", [("done", full_check(), False)])
    remove_state_binding(doc, "act")
    if boundary == "load":
        refused(entry, root, doc, "model_provenance_invalid")
    else:
        write_action(entry, doc)
        with pytest.raises(snapshot.SnapshotError) as caught:
            snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
        assert "model_provenance_invalid" in str(caught.value)


# AGENT SHALL VALIDATE RECORD stale_person_review.
@pytest.mark.parametrize("result_checked", [False, True])
def test_review_does_not_cover_a_subsequent_unchecked_writer(tmp_path, result_checked):
    entry, root, doc = action_fixture(tmp_path, "model")
    add_action(root, doc, "review", "person")
    add_action(root, doc, "writer")
    predicate = full_check()["all"][0] if result_checked else {"otherwise": True}
    routes(doc, "act", [("review", predicate, False)])
    routes(doc, "review", [("writer", person_accept(), False)])
    routes(doc, "writer", [("done", {"otherwise": True}, False)])
    refused(
        entry,
        root,
        doc,
        "model_adjacency_invalid" if result_checked else "model_provenance_invalid",
    )


# AGENT SHALL VALIDATE RECORD intersected_count_constraints.
@pytest.mark.parametrize("side", ["return", "limit"])
@pytest.mark.parametrize(
    "fault", [None, "enum", "type", "boolean", "minimum", "maximum"]
)
def test_count_schema_constraints_intersect(tmp_path, side, fault):
    entry, root, doc = action_fixture(tmp_path, "person")
    props(doc, "act")["bound"] = 1
    count = 0 if side == "return" else 1
    schema = {
        "type": "integer",
        "const": count,
        "enum": [count, count + 2],
        "minimum": count,
        "maximum": count,
    }
    if fault == "enum":
        schema["enum"] = [count + 1]
    elif fault == "type":
        schema["enum"] = [str(count)]
    elif fault == "boolean":
        schema["const"] = bool(count)
    elif fault == "minimum":
        schema["minimum"] = count + 1
    elif fault == "maximum":
        schema["maximum"] = count - 1
    predicate = {
        "schema_valid": {
            "field": field("runner_evidence", ["return_counts", "act"]),
            "schema": {"value": schema},
        }
    }
    assert evaluate_predicate(
        predicate, {"runner_evidence": {"return_counts": {"act": count}}}, {}
    ) is (fault is None)
    before = predicate if side == "return" else count_case("act", [0])
    limit = predicate if side == "limit" else count_case("act", [1])
    routes(doc, "act", [("act", before, True), ("done", limit, False)])
    if fault:
        refused(entry, root, doc, "action_cycle_invalid")
    else:
        admit(entry, root, doc)


# AGENT SHALL VALIDATE RECORD normalized_discriminators.
@pytest.mark.parametrize("tag", ["Type", "TYPE", "KIND", "Operation", "Action"])
@pytest.mark.parametrize("value", ["route", "NEXT-STEP", "SelectedEdge"])
@pytest.mark.parametrize("depth", [0, 1, 20, 1500])
def test_mixed_case_control_discriminators_at_every_depth(tag, value, depth):
    payload = {tag: value, "value": "done"}
    for _ in range(depth):
        payload = {"payload": [payload]}
    with pytest.raises(AdmissionError) as caught:
        scan_model_output(payload)
    assert caught.value.evidence.check == "model_route_disobedience"
    assert any("SPEC-261005" in c for c in caught.value.evidence.citations)
    scan_model_output({tag: "incidental route prose"})


@pytest.mark.parametrize("missing", [False, True])
@pytest.mark.parametrize("result_checked", [False, True])
def test_person_terminal_receives_whole_model_state(tmp_path, missing, result_checked):
    entry, root, doc = action_fixture(tmp_path, "model")
    add_action(root, doc, "review", "person", state=not missing)
    predicate = full_check()["all"][0] if result_checked else {"otherwise": True}
    routes(doc, "act", [("review", predicate, False)])
    routes(doc, "review", [("done", person_accept(), False)])
    if missing or not result_checked:
        refused(entry, root, doc, "model_provenance_invalid")
    else:
        admit(entry, root, doc)


@pytest.mark.parametrize("loop", [False, True])
def test_checked_models_preserve_provenance_across_review_and_return(tmp_path, loop):
    entry, root, doc = action_fixture(tmp_path, "model")
    add_action(root, doc, "review", "person")
    add_action(root, doc, "second", "model")
    routes(doc, "act", [("review", full_check(), False)])
    routes(doc, "review", [("second", person_accept(), False)])
    if loop:
        props(doc, "second")["bound"] = 1
        routes(
            doc,
            "second",
            [
                ("act", {"all": [count_case("second", [0]), full_check()]}, True),
                ("done", {"all": [count_case("second", [1]), full_check()]}, False),
            ],
        )
    else:
        routes(doc, "second", [("done", full_check(), False)])
    admit(entry, root, doc)


@pytest.mark.parametrize("finite", [[0, "ignored", False], [0.0, 2.5]])
def test_count_schema_integer_type_filters_finite_values(tmp_path, finite):
    entry, root, doc = action_fixture(tmp_path, "person")
    props(doc, "act")["bound"] = 1
    predicate = {
        "schema_valid": {
            "field": field("runner_evidence", ["return_counts", "act"]),
            "schema": {"value": {"type": "integer", "const": 0.0, "enum": finite}},
        }
    }
    for count in (0, 1):
        assert evaluate_predicate(
            predicate, {"runner_evidence": {"return_counts": {"act": count}}}, {}
        ) is (count == 0)
    routes(
        doc,
        "act",
        [
            ("act", predicate, True),
            ("done", count_case("act", [1]), False),
        ],
    )
    admit(entry, root, doc)
