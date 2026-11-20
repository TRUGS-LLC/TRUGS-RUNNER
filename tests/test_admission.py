# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Checks on the admission rules an executable TRUG must satisfy."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from executable_trug import admission
from executable_trug.pin import PinError, pin_graph
from executable_trug.program import ProgramError, compile_program, load_program


def _capability(node_id, path, digest):
    return {
        "id": node_id,
        "type": "ENDPOINT",
        "properties": {"kind": "terminal", "path": path, "digest": digest},
    }


def _node(node_id, kind, outcomes=None, **properties):
    body = {"kind": kind, **properties}
    if outcomes is not None:
        body["outcomes"] = outcomes
    return {"id": node_id, "type": "PARTY", "properties": body}


def _route(source, target, outcome, relation="ROUTES"):
    return {
        "from_id": source,
        "to_id": target,
        "relation": relation,
        "properties": {"on": outcome},
    }


ZERO = "sha256:" + "0" * 64


# AGENT SHALL VALIDATE ALL ENDPOINT OR THROW EXCEPTION.
def test_a_capability_must_declare_a_path_and_a_digest() -> None:
    """A capability missing its path and carrying a malformed digest is reported."""

    violations = admission.check_capability_declarations(
        [_capability("oracle", "", "not-a-digest")]
    )
    assert len(violations) == 2
    assert any("no path" in v for v in violations)
    assert any("sha256" in v for v in violations)


# AGENT SHALL VALIDATE ALL ENDPOINT SUBJECT_TO INTERFACE install.
def test_an_absent_capability_fails_at_admission(tmp_path) -> None:
    """A declared capability that is not installed is reported before any run."""

    violations = admission.verify_installed_capabilities(
        [_capability("record_r", "record_r.py", ZERO)], tmp_path
    )
    assert len(violations) == 1
    assert "not installed" in violations[0]


# AGENT SHALL VALIDATE ALL ENDPOINT SUBJECT_TO INTERFACE digest.
def test_a_substituted_capability_is_refused(tmp_path) -> None:
    """An installed capability whose content differs from the pin is reported."""

    script = tmp_path / "record_r.py"
    script.write_text("print('one')\n")
    pinned = admission.file_digest(script)

    assert (
        admission.verify_installed_capabilities(
            [_capability("record_r", "record_r.py", pinned)], tmp_path
        )
        == ()
    )

    script.write_text("print('two')\n")
    violations = admission.verify_installed_capabilities(
        [_capability("record_r", "record_r.py", pinned)], tmp_path
    )
    assert len(violations) == 1
    assert "but the graph pins" in violations[0]


# AGENT SHALL VALIDATE ALL RECORD kind OR THROW EXCEPTION.
def test_every_node_declares_a_known_kind() -> None:
    """An undeclared kind and an invented kind are both reported."""

    nodes = [
        {"id": "a", "type": "PARTY", "properties": {}},
        _node("b", "gateway", ["done"]),
        _node("c", "observation", ["done"]),
    ]
    edges = [_route("a", "b", "x"), _route("b", "c", "y")]
    violations = admission.check_node_kinds(nodes, edges)
    assert len(violations) == 2


# AGENT SHALL VALIDATE ALL RECORD outcome OR THROW EXCEPTION.
def test_an_alphabet_must_be_covered_exactly() -> None:
    """An outcome with no continuation, and a continuation with no outcome, report."""

    nodes = [
        _node("gate", "observation", ["passed", "failed"]),
        _node("end", "terminal"),
    ]
    unrouted = admission.check_outcome_coverage(
        nodes, [_route("gate", "end", "passed")]
    )
    assert len(unrouted) == 1 and "with no continuation" in unrouted[0]

    unauthored = admission.check_outcome_coverage(
        nodes,
        [
            _route("gate", "end", "passed"),
            _route("gate", "end", "failed"),
            _route("gate", "end", "invented"),
        ],
    )
    assert len(unauthored) == 1 and "cannot produce" in unauthored[0]


# AGENT SHALL VALIDATE RECORD terminal OR THROW EXCEPTION.
def test_a_terminal_declares_no_outcome_and_authors_no_continuation() -> None:
    """A terminal carrying an alphabet and an outgoing continuation is reported."""

    nodes = [_node("end", "terminal", ["more"]), _node("other", "terminal")]
    violations = admission.check_outcome_coverage(
        nodes, [_route("end", "other", "more")]
    )
    assert len(violations) == 2


# AGENT SHALL VALIDATE ALL RECORD bound OR THROW EXCEPTION.
def test_a_returning_continuation_requires_a_declared_bound() -> None:
    """RETURNS_TO without a positive integer bound is reported; with one it passes."""

    unbounded = [_node("decide", "decision", ["retry", "give_up"])]
    edges = [
        _route("decide", "dispatch", "retry", relation="RETURNS_TO"),
        _route("decide", "end", "give_up"),
    ]
    violations = admission.check_bounded_returns(unbounded, edges)
    assert len(violations) == 1 and "no positive integer bound" in violations[0]

    bounded = [_node("decide", "decision", ["retry", "give_up"], bound=3)]
    assert admission.check_bounded_returns(bounded, edges) == ()


# AGENT SHALL VALIDATE RECORD graph SUBJECT_TO INTERFACE admission.
def test_a_conforming_graph_reports_no_violation() -> None:
    """A decision node, a bounded return and a terminal pass every admission check."""

    graph = {
        "nodes": [
            {
                "id": "root",
                "type": "PROJECT",
                "properties": {"entry": "dispatch", "state": {}, "state_rules": {}},
            },
            _node("dispatch", "observation", ["returned"]),
            _node("decide", "decision", ["retry", "give_up"], bound=3),
            _node("end", "terminal"),
        ],
        "edges": [
            _route("dispatch", "decide", "returned"),
            _route("decide", "dispatch", "retry", relation="RETURNS_TO"),
            _route("decide", "end", "give_up"),
        ],
    }
    assert admission.check_admission(graph) == ()


# AGENT SHALL VALIDATE RECORD loop SUBJECT_TO INTERFACE budget.
def test_an_observation_loop_needs_no_declared_bound() -> None:
    """The programme's own loop is bounded by state, not by a declared count."""

    nodes = [_node("advance", "observation", ["advanced"])]
    edges = [_route("advance", "receive", "advanced", relation="RETURNS_TO")]
    assert admission.check_bounded_returns(nodes, edges) == ()


# AGENT SHALL VALIDATE ALL PARTY OR RETURN ERROR.
def test_a_declaration_node_needs_no_kind() -> None:
    """Actors, contracts and capabilities are declared but carry no cursor."""

    nodes = [
        {"id": "orchestrator", "type": "PARTY", "properties": {}},
        {"id": "contract", "type": "INTERFACE", "properties": {}},
        _node("step", "terminal"),
    ]
    assert admission.check_node_kinds(nodes, []) == ()
    assert admission.check_outcome_coverage(nodes, []) == ()


def _admit_one(root, path):
    """Pin one capability at `path` and report what admission says of it."""

    return admission.check_capability_declarations(
        [_capability("probe", path, ZERO)]
    ) + admission.verify_installed_capabilities(
        [_capability("probe", path, ZERO)], root
    )


# AGENT SHALL VALIDATE ALL ENDPOINT SUBJECT_TO INTERFACE containment.
def test_an_absolute_capability_path_is_refused(tmp_path) -> None:
    """An absolute path is refused, even when it names an existing file."""

    outside = tmp_path / "outside.py"
    outside.write_text("print('outside')\n")
    root = tmp_path / "root"
    root.mkdir()
    violations = _admit_one(root, str(outside))
    assert any("absolute" in v for v in violations)
    assert not any("but the graph pins" in v for v in violations)


# AGENT SHALL VALIDATE ALL ENDPOINT SUBJECT_TO INTERFACE containment.
def test_a_capability_path_escaping_through_dotdot_is_refused(tmp_path) -> None:
    """`..` that leaves the install root is refused before the file is read."""

    (tmp_path / "outside.py").write_text("print('outside')\n")
    root = tmp_path / "root"
    root.mkdir()
    violations = _admit_one(root, "../outside.py")
    assert len(violations) == 1
    assert "outside the install root" in violations[0]


# AGENT SHALL VALIDATE ALL ENDPOINT SUBJECT_TO INTERFACE containment.
def test_a_capability_symlinked_out_of_the_root_is_refused(tmp_path) -> None:
    """A link inside the root that resolves outside it is refused."""

    (tmp_path / "outside.py").write_text("print('outside')\n")
    root = tmp_path / "root"
    root.mkdir()
    (root / "link.py").symlink_to(tmp_path / "outside.py")
    violations = _admit_one(root, "link.py")
    assert len(violations) == 1
    assert "outside the install root" in violations[0]


# AGENT SHALL VALIDATE ALL ENDPOINT SUBJECT_TO INTERFACE containment.
def test_a_contained_capability_is_admitted(tmp_path) -> None:
    """A relative path, or a link, that stays inside the root is admitted."""

    root = tmp_path / "root"
    (root / "capabilities").mkdir(parents=True)
    script = root / "capabilities" / "inside.py"
    script.write_text("print('inside')\n")
    (root / "link.py").symlink_to(script)
    pinned = admission.file_digest(script)
    for path in ("capabilities/inside.py", "capabilities/../capabilities/inside.py"):
        assert (
            admission.verify_installed_capabilities(
                [_capability("probe", path, pinned)], root
            )
            == ()
        )
    assert (
        admission.verify_installed_capabilities(
            [_capability("probe", "link.py", pinned)], root
        )
        == ()
    )


# AGENT SHALL VALIDATE ALL ENDPOINT SUBJECT_TO INTERFACE pin.
def test_pin_refuses_a_path_outside_the_root(tmp_path) -> None:
    """Pinning refuses an escaping or absolute path rather than digesting it."""

    (tmp_path / "outside.py").write_text("print('outside')\n")
    root = tmp_path / "root"
    root.mkdir()
    for path in ("../outside.py", str(tmp_path / "outside.py")):
        graph = root / "graph.trug.json"
        graph.write_text(
            json.dumps({"nodes": [_capability("probe", path, ZERO)], "edges": []})
        )
        with pytest.raises(PinError, match="not contained"):
            pin_graph(graph, root)
        assert ZERO in graph.read_text()


# AGENT SHALL VALIDATE RECORD graph SUBJECT_TO INTERFACE containment.
def test_a_graph_naming_an_escaping_capability_cannot_be_loaded(
    pinned_graph, tmp_path
) -> None:
    """The whole admission path refuses an escaping capability, even when pinned."""

    graph, root = pinned_graph
    outside = tmp_path.parent / f"{tmp_path.name}-outside.py"
    outside.write_text("print('outside')\n")
    document = json.loads(graph.read_text())
    for node in document["nodes"]:
        if node["id"] == "oracle":
            node["properties"]["path"] = f"../{outside.name}"
            node["properties"]["digest"] = admission.file_digest(outside)
    graph.write_text(json.dumps(document, indent=2))
    with pytest.raises(ProgramError, match="outside the install root"):
        load_program(graph, root)


ORDERS = pytest.mark.parametrize(
    "order",
    [("SHALL_NOT", "MAY"), ("MAY", "SHALL_NOT")],
    ids=["deny-first", "grant-first"],
)


# AGENT SHALL VALIDATE ALL RECORD modal OR THROW EXCEPTION.
@ORDERS
def test_conflicting_modals_are_refused_at_admission(pinned_graph, order) -> None:
    """A graph that both forbids and permits one invocation is refused, in either order."""

    graph, root = pinned_graph
    document = json.loads(graph.read_text())
    document["edges"] = [
        edge
        for edge in document["edges"]
        if not (edge["from_id"] == "orchestrator" and edge["to_id"] == "read_character")
    ] + [
        {"from_id": "orchestrator", "to_id": "read_character", "relation": relation}
        for relation in order
    ]
    graph.write_text(json.dumps(document, indent=2))
    assert admission.check_modal_conflicts(document["edges"]) == (
        (
            "actor 'orchestrator' carries conflicting modals ['MAY', 'SHALL_NOT'] "
            "toward 'read_character'"
        ),
    )
    with pytest.raises(ProgramError, match="conflicting modals"):
        load_program(graph, root)


# AGENT SHALL VALIDATE ALL RECORD modal SUBJECT_TO INTERFACE precedence.
@ORDERS
def test_a_shall_not_is_never_overwritten_in_compilation(graph_document, order) -> None:
    """Behind admission, compilation still lets SHALL_NOT win whatever the order."""

    graph_document["edges"] += [
        {"from_id": "orchestrator", "to_id": "check_receipt", "relation": relation}
        for relation in order
    ]
    compiled = compile_program(graph_document, Path("unused"), ZERO)
    assert compiled.forbids("orchestrator", "check_receipt")
    assert not compiled.may_invoke("orchestrator", "check_receipt")


# AGENT SHALL VALIDATE RECORD gated_data SUBJECT_TO INTERFACE strict_json.
def test_duplicate_gated_data_members_are_refused():
    from executable_trug.admission import AdmissionError, data_node_ids

    with pytest.raises(AdmissionError, match="Duplicate object member"):
        data_node_ids(b'{"nodes":[{"id":"first","id":"second"}]}')
