# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Checks on the composition rules an executable TRUG must satisfy."""

from __future__ import annotations

from executable_trug import composition, vocabulary


def _graph(nodes, edges):
    return {"nodes": nodes, "edges": edges}


def _node(node_id, node_type):
    return {"id": node_id, "type": node_type}


def _edge(source, target, relation):
    return {"from_id": source, "to_id": target, "relation": relation}


# AGENT SHALL VALIDATE RECORD table SUBJECT_TO INTERFACE vocabulary.
def test_every_encoded_preposition_exists_in_the_vocabulary() -> None:
    """The §2.7 table names only published prepositions, and covers all 18."""

    prepositions = vocabulary.words_of_speech("preposition")
    assert set(composition.COMPATIBILITY) == set(prepositions)


# AGENT SHALL VALIDATE RECORD graph OR RETURN ERROR.
def test_a_conforming_graph_reports_no_violation() -> None:
    """An Actor governing a Container, routing to an Actor, passes every check."""

    graph = _graph(
        [
            _node("orchestrator", "PARTY"),
            _node("worker", "AGENT"),
            _node("run", "PIPELINE"),
            _node("contract", "INTERFACE"),
        ],
        [
            _edge("orchestrator", "run", "GOVERNS"),
            _edge("orchestrator", "worker", "ROUTES"),
            _edge("worker", "contract", "IMPLEMENTS"),
            _edge("orchestrator", "worker", "SHALL"),
        ],
    )
    assert composition.check_composition(graph) == ()


# AGENT SHALL VALIDATE ALL RECORD node OR THROW EXCEPTION.
def test_an_invented_node_type_is_refused() -> None:
    """CONCEPT, GATEWAY and RESULT are not TRUG/L nouns and are each reported."""

    graph = _graph(
        [_node("a", "CONCEPT"), _node("b", "GATEWAY"), _node("c", "RESULT")], []
    )
    violations = composition.check_node_types(graph["nodes"])
    assert len(violations) == 3
    for invented in ("CONCEPT", "GATEWAY", "RESULT"):
        assert any(invented in violation for violation in violations)


# AGENT SHALL VALIDATE ALL RECORD relation OR THROW EXCEPTION.
def test_an_invented_relation_is_refused() -> None:
    """A relation outside the prepositions and modals is reported."""

    violations = composition.check_edge_relations([_edge("a", "b", "TRIGGERS")])
    assert len(violations) == 1
    assert "TRIGGERS" in violations[0]


# AGENT SHALL VALIDATE ALL PARTY SUBJECT_TO INTERFACE modal.
def test_a_modal_requires_an_actor_subject() -> None:
    """A modal borne by an Artifact is reported; the same modal on a PARTY is not."""

    types = {"records": "DATA", "party": "PARTY", "worker": "AGENT"}
    assert composition.check_modal_subjects(
        [_edge("records", "worker", "SHALL")], types
    )
    assert (
        composition.check_modal_subjects([_edge("party", "worker", "SHALL")], types)
        == ()
    )


# AGENT SHALL VALIDATE ALL RECORD edge SUBJECT_TO INTERFACE compatibility.
def test_governs_flows_from_an_actor_only() -> None:
    """GOVERNS from an Artifact is reported; GOVERNS from a PARTY is not."""

    types = {"instrument": "INSTRUMENT", "party": "PARTY", "worker": "AGENT"}
    bad = composition.check_preposition_compatibility(
        [_edge("instrument", "worker", "GOVERNS")], types
    )
    assert len(bad) == 1 and "source is artifacts" in bad[0]
    good = composition.check_preposition_compatibility(
        [_edge("party", "worker", "GOVERNS")], types
    )
    assert good == ()


# AGENT SHALL VALIDATE RECORD outcome SUBJECT_TO INTERFACE route.
def test_routes_may_not_target_a_boundary_or_an_outcome() -> None:
    """ROUTES is Actor,Container -> Actor,Container, so an ERROR target is reported."""

    types = {"party": "PARTY", "failure": "ERROR", "gate": "INTERFACE"}
    for target in ("failure", "gate"):
        violations = composition.check_preposition_compatibility(
            [_edge("party", target, "ROUTES")], types
        )
        assert len(violations) == 1
        assert "target is" in violations[0]


# AGENT SHALL VALIDATE RECORD instrument SUBJECT_TO INTERFACE subcategory.
def test_supersedes_requires_the_same_subcategory() -> None:
    """SUPERSEDES between two Artifacts passes; Artifact to Actor is reported."""

    types = {"old": "INSTRUMENT", "new": "RECORD", "party": "PARTY"}
    assert (
        composition.check_preposition_compatibility(
            [_edge("new", "old", "SUPERSEDES")], types
        )
        == ()
    )
    mismatched = composition.check_preposition_compatibility(
        [_edge("new", "party", "SUPERSEDES")], types
    )
    assert len(mismatched) == 1
    assert "same subcategory" in mismatched[0]
