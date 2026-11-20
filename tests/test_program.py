# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Checks on compiling an admitted graph into an executable programme."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from conftest import legacy_letter_graph

from executable_trug import program

GRAPH_PATH = (
    Path(__file__).resolve().parents[1]
    / "examples"
    / "letter-classification"
    / "letter-classification.trug.json"
)


def _compiled():
    source = legacy_letter_graph().read_bytes()
    digest = "sha256:" + hashlib.sha256(source).hexdigest()
    return program.compile_program(json.loads(source), GRAPH_PATH, digest)


# AGENT SHALL VALIDATE RECORD programme SUBJECT_TO INTERFACE entry.
def test_the_entry_and_budget_come_from_the_root(pinned_graph) -> None:
    """The compiled programme takes its entry and step budget from the graph."""

    compiled = program.load_program(*pinned_graph)
    assert compiled.entry == "receive_character"
    assert compiled.max_steps == 10000
    from trugs_tools.digest import content_address, digest, verify

    path, _ = pinned_graph
    source = path.read_bytes()
    document = json.loads(source)
    assert compiled.rail_id == content_address(document)
    assert compiled.rail_l1 == digest(document, layer="L1")
    assert verify(document, compiled.rail_l1, layer="L1")["match"] is True
    assert compiled.rail_bytes_sha256 == "sha256:" + hashlib.sha256(source).hexdigest()
    assert not hasattr(compiled, "source_sha256")


# AGENT SHALL VALIDATE ALL RECORD route.
def test_continuations_are_read_from_the_edges(pinned_graph) -> None:
    """Routing comes from the graph, including which continuation returns."""

    nodes = program.load_program(*pinned_graph).nodes
    assert nodes["check_execution"].routes == {
        "program_ran": "advance_character",
        "program_missing": "decide_recovery",
    }
    assert nodes["decide_recovery"].returning == frozenset({"retry"})
    assert nodes["advance_character"].returning == frozenset({"advanced"})


# AGENT SHALL VALIDATE RECORD node SUBJECT_TO INTERFACE kind.
def test_the_node_kinds_carry_through_compilation(pinned_graph) -> None:
    """decide_recovery is the decision node; the three terminals stop the cursor."""

    nodes = program.load_program(*pinned_graph).nodes
    assert nodes["decide_recovery"].is_decision()
    assert nodes["decide_recovery"].bound == 3
    for terminal in ("passed", "failed", "halted"):
        assert nodes[terminal].is_terminal()
        assert nodes[terminal].routes == {}


# AGENT SHALL VALIDATE ALL ENDPOINT SUBJECT_TO INTERFACE capability.
def test_a_node_names_at_most_one_capability(pinned_graph) -> None:
    """Each executing node names its capability; a decision node names none."""

    nodes = program.load_program(*pinned_graph).nodes
    assert nodes["dispatch_worker"].capability == "dispatch_agent"
    assert nodes["check_execution"].capability == "check_receipt"
    assert nodes["run_oracle"].capability == "oracle"
    assert nodes["decide_recovery"].capability is None


# AGENT SHALL VALIDATE ALL PARTY SUBJECT_TO INTERFACE permission.
def test_permission_is_read_from_the_graph_and_fails_closed(pinned_graph) -> None:
    """No actor may invoke a result program, and silence is a refusal."""

    compiled = program.load_program(*pinned_graph)
    # The worker states a choice and invokes nothing; the rail acts on it.
    assert not compiled.may_invoke("letter_worker", "record_r")
    assert not compiled.may_invoke("letter_worker", "record_not_r")
    assert not compiled.may_invoke("letter_worker", "oracle")
    assert not compiled.may_invoke("orchestrator", "record_r")
    # silence is a refusal, not an omission
    assert not compiled.may_invoke("nobody", "record_r")
    assert not compiled.may_invoke("letter_worker", "unnamed_capability")
    # the orchestrator retains what the graph does grant it
    assert compiled.may_invoke("orchestrator", "dispatch_agent")


# AGENT SHALL VALIDATE RECORD graph OR THROW EXCEPTION.
def test_a_graph_whose_capabilities_are_absent_cannot_be_compiled(tmp_path) -> None:
    """load_program refuses while any capability is not installed at the root."""

    with pytest.raises(program.ProgramError) as caught:
        program.load_program(GRAPH_PATH, tmp_path)
    assert "inadmissible" in str(caught.value)
    assert "not installed" in str(caught.value)


# AGENT SHALL VALIDATE ALL RECORD node OR THROW EXCEPTION.
def test_an_unreachable_flow_node_is_refused(pinned_graph) -> None:
    """A flow node the entry cannot reach is refused at compilation."""

    written, _ = pinned_graph
    graph = json.loads(written.read_text())
    graph["nodes"].append(
        {
            "id": "orphan",
            "type": "TRANSFORM",
            "properties": {"kind": "terminal"},
            "parent_id": "programme",
            "contains": [],
            "metric_level": "BASE_TRANSFORM",
            "dimension": "control",
        }
    )
    with pytest.raises(program.ProgramError) as caught:
        program.compile_program(graph, GRAPH_PATH, "sha256:" + "0" * 64)
    assert "unreachable" in str(caught.value)


# AGENT SHALL VALIDATE RECORD budget OR THROW EXCEPTION.
def test_a_missing_budget_is_refused(pinned_graph) -> None:
    """A root declaring no integer step budget is refused."""

    written, _ = pinned_graph
    graph = json.loads(written.read_text())
    for node in graph["nodes"]:
        if node["id"] == "programme":
            node["properties"]["max_steps"] = "many"
    with pytest.raises(program.ProgramError) as caught:
        program.compile_program(graph, GRAPH_PATH, "sha256:" + "0" * 64)
    assert "max_steps" in str(caught.value)


# AGENT SHALL VALIDATE ALL ENDPOINT OR THROW EXCEPTION.
def test_an_unpinned_capability_refuses_compilation(graph_document) -> None:
    """compile_program refuses an unpinned capability rather than raising KeyError."""

    for node in graph_document["nodes"]:
        if node["type"] == "ENDPOINT":
            node["properties"].pop("digest", None)
    with pytest.raises(program.ProgramError) as caught:
        program.compile_program(graph_document, GRAPH_PATH, "sha256:" + "0" * 64)
    assert "unpinned" in str(caught.value)


@pytest.mark.parametrize(
    "member",
    [
        '"duplicate":1,"duplicate":2',
        '"nested":{"x":null,"x":[]}',
        '"nested":[[{"x":{},"\\u0078":1}]]',
    ],
)
# AGENT SHALL VALIDATE RECORD rail SUBJECT_TO INTERFACE strict_json.
def test_duplicate_rail_members_refused_at_every_depth(pinned_graph, member):
    path, root = pinned_graph
    path.write_bytes(b"{" + member.encode() + b"," + path.read_bytes()[1:])
    with pytest.raises(program.ProgramError, match="Duplicate object member"):
        program.load_program(path, root)


# AGENT SHALL VALIDATE RECORD child_rail SUBJECT_TO INTERFACE derived_refusal.
@pytest.mark.parametrize("location", ["root", "node", "edge", "arrays"])
def test_derived_member_refused_in_child_and_arrays(pinned_graph, location):
    path, root = pinned_graph
    child = root / "child.trug.json"
    document = json.loads(path.read_bytes())
    targets = {
        "root": document,
        "node": document["nodes"][0]["properties"],
        "edge": document["edges"][0],
    }
    if location == "arrays":
        document["extra"] = [[{"_derived": 1}]]
    else:
        targets[location]["_derived"] = 1
    child.write_text(json.dumps(document))
    with pytest.raises(
        program.ProgramError, match=r"_derived member refused at \$"
    ) as caught:
        program.load_program(child, root)
    assert str(child) in str(caught.value)
    # The namespace is a member name, not a forbidden string value.
    document = json.loads(path.read_bytes())
    document["extra"] = "_derived"
    child.write_text(json.dumps(document))
    program.load_program(child, root)


# AGENT SHALL VALIDATE RECORD rail SUBJECT_TO INTERFACE semantic_identity.
def test_route_and_gate_properties_change_rail_id(graph_document):
    from executable_trug.identity import bytes_sha256, rail_identity

    def identity(document):
        return rail_identity(document, bytes_sha256(json.dumps(document).encode()))

    original = identity(graph_document)
    routed = json.loads(json.dumps(graph_document))
    routes = [e for e in routed["edges"] if e.get("properties", {}).get("on")]
    routes[0]["properties"]["on"] = "different_outcome"
    changed = identity(routed)
    assert changed.rail_id != original.rail_id
    assert changed.rail_l1 == original.rail_l1
    faq_path = GRAPH_PATH.parents[1] / "faq-answer" / "faq-answer.trug.json"
    faq = json.loads(faq_path.read_bytes())
    original = identity(faq)
    for field in ("key", "requires", "type"):
        altered = json.loads(json.dumps(faq))
        gate = next(e for e in altered["edges"] if e["relation"] == "SUBJECT_TO")
        gate["properties"][field] = "different"
        changed = identity(altered)
        assert changed.rail_id != original.rail_id
        assert changed.rail_l1 == original.rail_l1


# AGENT SHALL VALIDATE RECORD rail SUBJECT_TO INTERFACE byte_identity.
def test_whitespace_changes_bytes_not_rail_id(pinned_graph):
    path, root = pinned_graph
    original = program.load_program(path, root)
    path.write_bytes(path.read_bytes() + b"\n\t ")
    changed = program.load_program(path, root)
    assert changed.rail_id == original.rail_id
    assert changed.rail_l1 == original.rail_l1
    assert changed.rail_bytes_sha256 != original.rail_bytes_sha256


# AGENT SHALL VALIDATE RECORD rail SUBJECT_TO INTERFACE sdk_verification.
def test_sdk_verify_false_is_refused(pinned_graph, monkeypatch):
    from executable_trug.identity import sdk

    monkeypatch.setattr(sdk, "verify", lambda *args, **kwargs: {"match": False})
    with pytest.raises(program.ProgramError, match="L1 verification failed"):
        program.load_program(*pinned_graph)


# AGENT SHALL VALIDATE RECORD rail SUBJECT_TO INTERFACE sdk_encoding_failure.
def test_sdk_canonicalization_failure_is_an_admission_failure(
    pinned_graph, monkeypatch
):
    from executable_trug.identity import sdk

    def fail(document):
        raise ValueError("unsupported number")

    monkeypatch.setattr(sdk, "content_address", fail)
    with pytest.raises(
        program.ProgramError, match="SDK rail identity failed: unsupported number"
    ):
        program.load_program(*pinned_graph)


# AGENT SHALL VALIDATE RECORD action SUBJECT_TO INTERFACE compilation.
@pytest.mark.parametrize("kind", ["tool", "program", "model", "person"])
def test_v2_compilation_preserves_action_identity_and_surface(tmp_path, kind):
    from test_actions_v2 import action_fixture

    entry, root, document = action_fixture(tmp_path, kind)
    original = program.load_program(entry, root, actions_v2=True)
    node = original.nodes["act"]
    assert node.action.kind == kind
    assert node.capability == node.action.endpoint == "endpoint"
    assert node.is_decision() == (kind == "person")
    assert original.nodes["done"].action is None
    assert node.routes == {"done": "done"}
    assert len(node.action.bindings) == 3
    # Rail/surface/gate contents belong to both semantic and byte identities.
    for member in ("surface", "gate", "bindings"):
        altered = json.loads(json.dumps(document))
        if member == "surface":
            next(n for n in altered["nodes"] if n["id"] == "act")["properties"][
                "command_surface"
            ]["files"] = []
        elif member == "gate":
            next(n for n in altered["nodes"] if n["id"] == "gate")["properties"][
                "route_gate"
            ]["cases"][0]["predicate"] = {"present": {"source": "result", "path": []}}
            if kind == "model":
                # PR10: change gate identity while preserving a qualifying check.
                from test_model_admission import full_check

                next(n for n in altered["nodes"] if n["id"] == "gate")["properties"][
                    "route_gate"
                ]["cases"][0]["predicate"] = {
                    "all": [
                        full_check(),
                        {"present": {"source": "input", "path": ["run_input"]}},
                    ]
                }
        else:
            next(e for e in altered["edges"] if e.get("id") == "bind-input")[
                "properties"
            ]["name"] = "renamed"
        entry.write_text(json.dumps(altered))
        changed = program.load_program(entry, root, actions_v2=True)
        assert changed.rail_id != original.rail_id
        assert changed.rail_bytes_sha256 != original.rail_bytes_sha256
        from trugs_tools.digest import digest

        assert changed.rail_l1 == digest(altered, layer="L1")
