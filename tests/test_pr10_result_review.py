# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Check that state presentation does not transport a model result."""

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
from test_pr10_repairs import person_accept

from executable_trug import snapshot
from executable_trug.program import ProgramError


def review_rail(tmp_path, shape, checked):
    entry, root, doc = action_fixture(tmp_path, "model")
    add_action(root, doc, "review", "person")
    model = "act"
    if shape in {"multi-model", "loop-before-model"}:
        add_action(root, doc, "later", "model")
        routes(doc, "act", [("later", full_check(), False)])
        model = "later"
    if shape == "loop-before-model":
        add_action(root, doc, "loop", "model")
        props(doc, "loop")["bound"] = 2
        routes(doc, "act", [("loop", full_check(), False)])
        routes(
            doc,
            "loop",
            [
                ("act", {"all": [count_case("loop", [0, 1]), full_check()]}, True),
                ("later", {"all": [count_case("loop", [2]), full_check()]}, False),
            ],
        )
    routes(
        doc,
        model,
        [("review", full_check() if checked else {"otherwise": True}, False)],
    )
    routes(doc, "review", [("done", person_accept(), False)])
    if shape == "empty-no-bindings":
        props(doc, "root")["state"] = {}
        props(doc, "root")["state_rules"] = {}
        doc["edges"] = [
            e
            for e in doc["edges"]
            if not (
                e["relation"] == "BINDS"
                and (e["to_id"] == "review" or e["properties"]["source"] == "state")
            )
        ]
        for name in ("act", "review"):
            props(doc, name)["command_surface"]["bindings"] = [
                e["id"]
                for e in doc["edges"]
                if e["relation"] == "BINDS" and e["to_id"] == name
            ]
    if shape in {"multi-review", "split-review", "review-return-other"}:
        add_action(root, doc, "review2", "person")
        routes(doc, "review", [("review2", person_accept(), False)])
        routes(doc, "review2", [("done", person_accept(), False)])
        if shape == "split-review":
            routes(
                doc,
                "review",
                [
                    ("review2", person_accept(), False),
                    ("done", {"otherwise": True}, False),
                ],
            )
    if shape in {"review-return", "review-return-other"}:
        source = "review2" if shape == "review-return-other" else "review"
        props(doc, source)["bound"] = 2
        routes(
            doc,
            source,
            [
                ("review", count_case(source, [0, 1]), True),
                ("done", count_case(source, [2]), False),
            ],
        )
    if shape == "checked-state-only" and not checked:
        routes(
            doc,
            "act",
            [("review", comparison(field("post_state"), field("pre_state")), False)],
        )
    if shape == "result-binding-name":
        # A display name is not a source: all three admitted sources lack result transport.
        for edge in doc["edges"]:
            if edge["relation"] == "BINDS" and edge["to_id"] == "review":
                edge["properties"]["name"] = "result_" + edge["properties"]["source"]
    return entry, root, doc


# AGENT SHALL VALIDATE RECORD whole_result_receipt.
@pytest.mark.parametrize("boundary", ["load", "capture"])
@pytest.mark.parametrize("checked", [False, True])
@pytest.mark.parametrize(
    "shape",
    [
        "empty-no-bindings",
        "state-only",
        "multi-model",
        "multi-review",
        "loop-before-model",
        "review-return",
        "split-review",
        "review-return-other",
        "checked-state-only",
        "result-binding-name",
    ],
)
def test_review_requires_result_transport(tmp_path, shape, checked, boundary):
    # Includes every newly admitted rail in empty_review.py/probes.py, with
    # independently checked positive controls for each shape and boundary.
    entry, root, doc = review_rail(tmp_path, shape, checked)
    write_action(entry, doc)
    if boundary == "load":
        if checked:
            admit(entry, root, doc)
        else:
            refused(entry, root, doc, "model_provenance_invalid")
    elif checked:
        captured = snapshot.capture_snapshot(
            entry, root, root / "store", actions_v2=True
        )
        captured.cleanup()
    else:
        with pytest.raises(snapshot.SnapshotError, match="model_provenance_invalid"):
            snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)


# AGENT SHALL VALIDATE RECORD result_state_distinction.
def test_distinct_results_cannot_be_reviewed_through_identical_state(tmp_path):
    from executable_trug.views import action_presentations

    entry, root, doc = review_rail(tmp_path, "state-only", True)
    program = admit(entry, root, doc)
    state = {"count": 0}
    results = ({"claim": "unreviewed-A"}, {"claim": "unreviewed-B"})
    views = [
        action_presentations(program, program.nodes["review"], {}, {}, state)["person"]
        for _ in results
    ]
    assert results[0] != results[1]
    assert views[0] == views[1]
    assert views[0]["input"]["state"] == state["count"]
    assert all(result not in views[0]["input"].values() for result in results)
    routes(doc, "act", [("review", {"otherwise": True}, False)])
    refused(entry, root, doc, "model_provenance_invalid")


# AGENT SHALL VALIDATE RECORD audit_cycle_variants.
@pytest.mark.parametrize("kind", ["person", "model"])
@pytest.mark.parametrize(
    "variant",
    [
        "bounded",
        "no-bound",
        "zero",
        "bool",
        "routes-bypass",
        "return-bypass",
        "wrong-limit",
        "double-bounded",
    ],
)
def test_audit_three_action_cycles(tmp_path, kind, variant):
    entry, root, doc = action_fixture(tmp_path, kind)
    for name in ("bridge", "back"):
        add_action(root, doc, name)
    routes(
        doc,
        "act",
        [("bridge", full_check() if kind == "model" else {"otherwise": True}, False)],
    )
    routes(doc, "bridge", [("back", {"otherwise": True}, False)])
    props(doc, "back")["bound"] = {"no-bound": None, "zero": 0, "bool": True}.get(
        variant, 2
    )
    routes(
        doc,
        "back",
        [
            ("act", count_case("back", [0, 1]), True),
            (
                "done",
                count_case("back", [1] if variant == "wrong-limit" else [2]),
                False,
            ),
        ],
    )
    if variant in {"routes-bypass", "return-bypass"}:
        routes(
            doc,
            "bridge",
            [
                ("act", count_case("bridge", [0]), variant == "return-bypass"),
                ("back", {"otherwise": True}, False),
            ],
        )
    if variant == "double-bounded":
        props(doc, "bridge")["bound"] = 1
        routes(
            doc,
            "bridge",
            [
                ("act", count_case("bridge", [0]), True),
                ("back", count_case("bridge", [1]), False),
            ],
        )
    if variant in {"bounded", "double-bounded"}:
        admit(entry, root, doc)
    else:
        with pytest.raises(ProgramError) as caught:
            admit(entry, root, doc)
        assert caught.value.evidence.check in {
            "action_cycle_invalid",
            "action_cycle_unbounded",
        }
        assert caught.value.evidence.citations
