# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Checks on the authored letter-classification control surface."""

from __future__ import annotations

import json
from pathlib import Path

from executable_trug import admission, composition

GRAPH_PATH = (
    Path(__file__).resolve().parents[1]
    / "examples"
    / "letter-classification"
    / "letter-classification.trug.json"
)
CAPABILITIES = (
    "read_character",
    "dispatch_agent",
    "record_r",
    "record_not_r",
    "check_receipt",
    "advance_index",
    "oracle",
    "recovery_person",
)


def _graph():
    return json.loads(GRAPH_PATH.read_text(encoding="utf-8"))


# AGENT SHALL VALIDATE RECORD graph SUBJECT_TO INTERFACE core.
def test_the_graph_satisfies_core() -> None:
    """The authored graph passes the CORE rules the installed validator applies."""

    from trugs_tools.validate import validate

    result = validate(_graph())
    assert result.valid is True, result.errors


# AGENT SHALL VALIDATE RECORD graph SUBJECT_TO INTERFACE composition.
def test_the_graph_uses_only_published_vocabulary() -> None:
    """Every node type is a noun and every relation a preposition or modal."""

    assert composition.check_composition(_graph()) == ()


# AGENT SHALL VALIDATE ALL ENDPOINT SUBJECT_TO INTERFACE install.
def test_the_graph_is_admissible_against_its_installed_capabilities() -> None:
    """Every declared capability is installed beside the graph and matches its pin."""

    assert admission.check_admission(_graph(), GRAPH_PATH.parent, actions_v2=True) == ()


# AGENT SHALL VALIDATE ALL ENDPOINT OR THROW EXCEPTION.
def test_an_unpinned_graph_is_refused() -> None:
    """Stripping the pins makes every capability inadmissible again."""

    document = _graph()
    for node in document["nodes"]:
        if node["type"] == "ENDPOINT":
            node["properties"].pop("digest", None)
    violations = admission.check_admission(document, GRAPH_PATH.parent, actions_v2=True)
    assert len(violations) == len(CAPABILITIES)
    for capability in CAPABILITIES:
        assert any(capability in violation for violation in violations)


# AGENT SHALL VALIDATE ALL ENDPOINT SUBJECT_TO INTERFACE digest.
def test_an_edited_capability_invalidates_the_pin(tmp_path) -> None:
    """Editing an installed capability makes the graph inadmissible until re-pinned."""

    import shutil

    shutil.copytree(GRAPH_PATH.parent, tmp_path / "example")
    edited = tmp_path / "example" / "audit" / "oracle.py"
    edited.write_text(edited.read_text() + "\n# an edit\n", encoding="utf-8")
    violations = admission.check_admission(
        _graph(), tmp_path / "example", actions_v2=True
    )
    assert len(violations) == 1
    assert "oracle" in violations[0] and "but the graph pins" in violations[0]


# AGENT SHALL VALIDATE RECORD decision SUBJECT_TO INTERFACE bound.
def test_the_only_decision_node_declares_a_bound() -> None:
    """decide_recovery is the sole decision node and carries a positive bound."""

    nodes = _graph()["nodes"]
    decisions = [
        node
        for node in nodes
        if (node.get("properties") or {}).get("kind") == admission.KIND_DECISION
    ]
    assert [node["id"] for node in decisions] == ["decide_recovery"]
    assert decisions[0]["properties"]["bound"] == 3
