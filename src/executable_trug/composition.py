# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Composition rules for an executable TRUG.

CORE validates neither node `type` nor edge `relation` — both are declared "Any
string value ... Not validated by Core (Branch-specific)". These checks supply that
missing enforcement without introducing vocabulary: types must be TRUG/L nouns,
relations must be TRUG/L prepositions or modals, and every edge must satisfy the
published composition tables in `SPEC_grammar` §2.3 and §2.7.

Every check reports all violations it finds rather than stopping at the first, so a
graph author sees the whole picture in one pass.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .vocabulary import (
    ACTORS,
    ARTIFACTS,
    BOUNDARIES,
    CONTAINERS,
    OUTCOMES,
    SPEECH_NOUN,
    SPEECH_PREPOSITION,
    subcategory_of,
    words_of_speech,
)

MODALS = frozenset({"SHALL", "SHALL_NOT", "MAY"})

ANY = frozenset({ACTORS, ARTIFACTS, CONTAINERS, BOUNDARIES, OUTCOMES})
SAME_SUBCATEGORY = "<same as source>"

# SPEC_grammar §2.7. Parentheticals in that table are advisory; the constraint the
# table imposes is the noun subcategory, which is what is encoded here.
COMPATIBILITY: Mapping[str, tuple[frozenset[str], frozenset[str] | str]] = {
    "FEEDS": (
        frozenset({ACTORS, CONTAINERS}),
        frozenset({ACTORS, CONTAINERS, ARTIFACTS}),
    ),
    "ROUTES": (frozenset({ACTORS, CONTAINERS}), frozenset({ACTORS, CONTAINERS})),
    "BINDS": (frozenset({ARTIFACTS}), frozenset({ACTORS, CONTAINERS})),
    "CONTAINS": (frozenset({CONTAINERS}), ANY),
    "DEPENDS_ON": (ANY, ANY),
    "REFERENCES": (ANY, ANY),
    "SUPERSEDES": (ANY, SAME_SUBCATEGORY),
    "GOVERNS": (frozenset({ACTORS}), frozenset({ACTORS, CONTAINERS, BOUNDARIES})),
    "SUBJECT_TO": (ANY, frozenset({ARTIFACTS, BOUNDARIES})),
    "IMPLEMENTS": (frozenset({ACTORS, CONTAINERS}), frozenset({BOUNDARIES})),
    "EXTENDS": (ANY, SAME_SUBCATEGORY),
    "RETURNS_TO": (frozenset({ACTORS}), frozenset({ACTORS})),
    "PURSUANT_TO": (frozenset({ACTORS}), frozenset({ARTIFACTS, BOUNDARIES})),
    "ON_BEHALF_OF": (frozenset({ACTORS}), frozenset({ACTORS})),
    "TO": (ANY, ANY),
    "FROM": (ANY, ANY),
    "BY": (ANY, frozenset({ARTIFACTS})),
    # AS binds an identifier to a type or role inside DEFINE. It is not a
    # node-to-node relation, so no subcategory constraint applies to it here.
    "AS": (ANY, ANY),
}


# AGENT developer SHALL IMPLEMENT FUNCTION node_types.
def node_types(nodes: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """Map each node id to its declared type."""

    return {
        str(node["id"]): str(node.get("type"))
        for node in nodes
        if isinstance(node, Mapping) and "id" in node
    }


# AGENT developer SHALL VALIDATE ALL RECORD node.
def check_node_types(nodes: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """Report every node whose type is not a TRUG/L noun."""

    nouns = words_of_speech(SPEECH_NOUN)
    return tuple(
        f"node {node.get('id')!r}: type {node.get('type')!r} is not a TRUG/L noun"
        for node in nodes
        if str(node.get("type")) not in nouns
    )


# AGENT developer SHALL VALIDATE ALL RECORD relation.
def check_edge_relations(edges: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """Report every edge whose relation is neither a preposition nor a modal."""

    legal = words_of_speech(SPEECH_PREPOSITION) | MODALS
    return tuple(
        f"edge {edge.get('from_id')!r}->{edge.get('to_id')!r}: "
        f"relation {edge.get('relation')!r} is not a TRUG/L preposition or modal"
        for edge in edges
        if str(edge.get("relation")) not in legal
    )


# AGENT developer SHALL VALIDATE ALL PARTY SUBJECT_TO INTERFACE modal.
def check_modal_subjects(
    edges: Sequence[Mapping[str, Any]], types: Mapping[str, str]
) -> tuple[str, ...]:
    """Report every modal edge that does not originate at an Actor.

    `SPEC_grammar` §2.3: modals require Actor subjects, always.
    """

    violations: list[str] = []
    for edge in edges:
        if str(edge.get("relation")) not in MODALS:
            continue
        source = str(edge.get("from_id"))
        if subcategory_of(types.get(source, "")) != ACTORS:
            violations.append(
                f"edge {source!r}->{edge.get('to_id')!r}: modal "
                f"{edge.get('relation')!r} requires an Actor subject, but "
                f"{source!r} is {types.get(source)!r}"
            )
    return tuple(violations)


# AGENT developer SHALL VALIDATE ALL RECORD edge SUBJECT_TO INTERFACE compatibility.
def check_preposition_compatibility(
    edges: Sequence[Mapping[str, Any]], types: Mapping[str, str]
) -> tuple[str, ...]:
    """Report every edge whose endpoints violate the §2.7 compatibility table."""

    violations: list[str] = []
    for edge in edges:
        relation = str(edge.get("relation"))
        rule = COMPATIBILITY.get(relation)
        if rule is None:
            continue
        source, target = str(edge.get("from_id")), str(edge.get("to_id"))
        from_sub = subcategory_of(types.get(source, ""))
        to_sub = subcategory_of(types.get(target, ""))
        if from_sub is None or to_sub is None:
            continue
        allowed_from, allowed_to = rule
        where = f"edge {source!r}->{target!r} ({relation})"
        if from_sub not in allowed_from:
            violations.append(
                f"{where}: source is {from_sub}, but {relation} requires "
                f"{sorted(allowed_from)}"
            )
        if allowed_to == SAME_SUBCATEGORY:
            if to_sub != from_sub:
                violations.append(
                    f"{where}: {relation} requires the same subcategory on both "
                    f"ends, but source is {from_sub} and target is {to_sub}"
                )
        elif to_sub not in allowed_to:
            violations.append(
                f"{where}: target is {to_sub}, but {relation} requires "
                f"{sorted(allowed_to)}"
            )
    return tuple(violations)


# AGENT developer SHALL VALIDATE RECORD graph SUBJECT_TO INTERFACE composition.
def check_composition(graph: Mapping[str, Any]) -> tuple[str, ...]:
    """Run every composition check over one graph and report all violations."""

    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    types = node_types(nodes)
    return (
        check_node_types(nodes)
        + check_edge_relations(edges)
        + check_modal_subjects(edges, types)
        + check_preposition_compatibility(edges, types)
    )
