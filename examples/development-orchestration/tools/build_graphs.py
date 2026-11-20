# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Deterministically render the seven role graphs, registry, and parent graph."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ROLES = (
    "discussion",
    "recommend",
    "propose",
    "feasibility",
    "spec",
    "code",
    "audit",
)
COMMON_STATUSES = ("completed", "needs_input", "refused", "inconclusive")
CODE_RESULTS = (
    "buildable",
    "contradictory_specifications",
    "unmeasurable_specification",
    "impossible_under_frozen_inputs_or_environment",
    "unavailable_authority_or_capability",
    "needs_input",
    "refused",
    "inconclusive",
)
AUDIT_RESULTS = (
    "accept",
    "repair_required",
    "replan_required",
    "needs_input",
    "refused",
    "inconclusive",
)
FAIL_TERMINALS = ("invalid_request", "role_failed", "response_invalid")


def file_digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, document: Any) -> None:
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def node(
    identifier: str,
    noun: str,
    parent: str | None,
    *,
    contains: list[str] | None = None,
    properties: dict[str, Any] | None = None,
    level: str = "BASE",
) -> dict[str, Any]:
    return {
        "id": identifier,
        "type": noun,
        "properties": properties or {"label": identifier.replace("_", " ")},
        "parent_id": parent,
        "contains": contains or [],
        "metric_level": f"{level}_{noun}",
        "dimension": "control",
    }


def route(source: str, target: str, outcome: str) -> dict[str, Any]:
    return {
        "from_id": source,
        "to_id": target,
        "relation": "ROUTES",
        "properties": {"on": outcome},
    }


def edge(source: str, target: str, relation: str) -> dict[str, Any]:
    return {"from_id": source, "to_id": target, "relation": relation}


def graph_envelope(
    name: str, nodes: list[dict[str, Any]], edges: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "name": name,
        "version": "0.1.0",
        "type": "PROJECT",
        "dimension": "control",
        "dimensions": {
            "control": {
                "description": "a trust-local executable development control surface",
                "base_level": "BASE",
            }
        },
        "capabilities": {
            "extensions": [],
            "vocabularies": ["core_v2.0.0"],
            "profiles": ["executable-trug.control-surface.v1"],
        },
        "nodes": nodes,
        "edges": edges,
    }


def role_results(role: str) -> tuple[str, ...]:
    if role == "code":
        return CODE_RESULTS
    if role == "audit":
        return AUDIT_RESULTS
    return COMMON_STATUSES


def role_graph(role: str, runtime_digest: str) -> dict[str, Any]:
    semantic = role_results(role)
    terminals = (*semantic, *FAIL_TERMINALS)
    identifiers = [
        "programme",
        "owner",
        "orchestrator",
        "role_worker",
        "role_contract",
        "role_request",
        "role_response",
        "role_runtime",
        "load_request",
        "execute_role",
        "validate_response",
        *terminals,
    ]
    nodes = [
        node(
            "programme",
            "PIPELINE",
            None,
            contains=identifiers[1:],
            properties={
                "label": f"standalone {role} role",
                "entry": "load_request",
                "max_steps": 3,
                "actor": "orchestrator",
                "state": {
                    "expected_role": role,
                    "error": {},
                    "request": {},
                    "response": {},
                },
            },
            level="HECTO",
        ),
        node("owner", "PRINCIPAL", "programme", level="DEKA"),
        node("orchestrator", "PARTY", "programme", level="DEKA"),
        node("role_worker", "AGENT", "programme", level="DEKA"),
        node("role_contract", "INTERFACE", "programme"),
        node("role_request", "RECORD", "programme"),
        node("role_response", "RECORD", "programme"),
        node(
            "role_runtime",
            "ENDPOINT",
            "programme",
            properties={
                "label": "the shared provider-neutral role protocol fixture",
                "path": "capabilities/role_runtime.py",
                "digest": runtime_digest,
            },
        ),
        node(
            "load_request",
            "TRANSFORM",
            "programme",
            properties={
                "label": "load the closed role request",
                "kind": "observation",
                "operation": "RECEIVE",
                "outcomes": ["request_loaded", "invalid_request"],
            },
        ),
        node(
            "execute_role",
            "TRANSFORM",
            "programme",
            properties={
                "label": f"run {role} through the shared role protocol",
                "kind": "observation",
                "operation": "DELEGATE",
                "outcomes": ["response_returned", "role_failed"],
            },
        ),
        node(
            "validate_response",
            "TRANSFORM",
            "programme",
            properties={
                "label": f"validate the {role} response",
                "kind": "observation",
                "operation": "VALIDATE",
                "outcomes": [*semantic, "response_invalid"],
            },
        ),
        *[
            node(
                terminal,
                "STAGE",
                "programme",
                properties={
                    "label": f"{role} ended with {terminal}",
                    "kind": "terminal",
                },
            )
            for terminal in terminals
        ],
    ]
    edges = [
        route("load_request", "execute_role", "request_loaded"),
        route("load_request", "invalid_request", "invalid_request"),
        route("execute_role", "validate_response", "response_returned"),
        route("execute_role", "role_failed", "role_failed"),
        *[route("validate_response", outcome, outcome) for outcome in semantic],
        route("validate_response", "response_invalid", "response_invalid"),
        edge("load_request", "role_runtime", "TO"),
        edge("execute_role", "role_runtime", "TO"),
        edge("validate_response", "role_runtime", "TO"),
        edge("orchestrator", "role_runtime", "MAY"),
        edge("owner", "programme", "GOVERNS"),
        edge("role_worker", "role_contract", "IMPLEMENTS"),
        edge("role_worker", "orchestrator", "ON_BEHALF_OF"),
        edge("role_request", "load_request", "BINDS"),
        edge("role_response", "validate_response", "BINDS"),
        edge("execute_role", "role_contract", "SUBJECT_TO"),
    ]
    add_declarations(nodes, ["capabilities/__init__.py"])
    return migrate_v2(
        graph_envelope(f"development_orchestration_{role}_role", nodes, edges)
    )


def parent_graph(
    runtime_digest: str, role_source_digest: str, registry_digest: str
) -> dict[str, Any]:
    role_nodes = list(ROLES)
    terminal_nodes = [
        "accepted",
        "repair_requested",
        "replan_requested",
        "stopped",
        "halted",
    ]
    identifiers = [
        "programme",
        "owner",
        "orchestrator",
        "role_worker",
        "role_contract",
        "project_request",
        "review_packet",
        "orchestration_runtime",
        "role_runtime_source",
        "role_registry",
        "route_input",
        *role_nodes,
        "prepare_review",
        "owner_after_accept",
        "owner_after_repair",
        "owner_after_replan",
        *terminal_nodes,
    ]
    role_outcomes = {
        role: (
            CODE_RESULTS
            if role == "code"
            else AUDIT_RESULTS
            if role == "audit"
            else COMMON_STATUSES
        )
        for role in ROLES
    }
    nodes = [
        node(
            "programme",
            "PIPELINE",
            None,
            contains=identifiers[1:],
            properties={
                "label": "composed public development orchestration",
                "entry": "route_input",
                "max_steps": 20,
                "actor": "orchestrator",
                "state": {"workflow": {}, "review": {}, "child_failure": {}},
            },
            level="HECTO",
        ),
        node("owner", "PRINCIPAL", "programme", level="DEKA"),
        node("orchestrator", "PARTY", "programme", level="DEKA"),
        node("role_worker", "AGENT", "programme", level="DEKA"),
        node("role_contract", "INTERFACE", "programme"),
        node("project_request", "RECORD", "programme"),
        node("review_packet", "RECORD", "programme"),
        node(
            "orchestration_runtime",
            "ENDPOINT",
            "programme",
            properties={
                "label": "example-local child TRUG composition adapter",
                "path": "capabilities/orchestration_runtime.py",
                "digest": runtime_digest,
            },
        ),
        node(
            "role_runtime_source",
            "DATA",
            "programme",
            properties={
                "label": "shared role protocol implementation",
                "path": "capabilities/role_runtime.py",
                "digest": role_source_digest,
            },
        ),
        node(
            "role_registry",
            "DATA",
            "programme",
            properties={
                "label": "pinned standalone role graph registry",
                "path": "role-registry.json",
                "digest": registry_digest,
            },
        ),
        node(
            "route_input",
            "TRANSFORM",
            "programme",
            properties={
                "label": "route optional exploration",
                "kind": "observation",
                "operation": "RECEIVE",
                "outcomes": [
                    "exploration_requested",
                    "proposal_ready",
                    "invalid_request",
                ],
            },
        ),
        *[
            node(
                role,
                "TRANSFORM",
                "programme",
                properties={
                    "label": f"run the standalone {role} role TRUG",
                    "kind": "observation",
                    "operation": "DELEGATE",
                    "outcomes": [*role_outcomes[role], "failed"],
                },
            )
            for role in ROLES
        ],
        node(
            "prepare_review",
            "TRANSFORM",
            "programme",
            properties={
                "label": "prepare exact evidence for human disposition",
                "kind": "observation",
                "operation": "VALIDATE",
                "outcomes": [
                    "accept_ready",
                    "repair_ready",
                    "replan_ready",
                    "evidence_invalid",
                ],
            },
        ),
        node(
            "owner_after_accept",
            "TRANSFORM",
            "programme",
            properties={
                "label": "human disposition after an ACCEPT audit",
                "kind": "decision",
                "operation": "HANDLE",
                "outcomes": ["accept", "request_repair", "stop"],
            },
        ),
        node(
            "owner_after_repair",
            "TRANSFORM",
            "programme",
            properties={
                "label": "human disposition after a repair finding",
                "kind": "decision",
                "operation": "HANDLE",
                "outcomes": ["request_repair", "stop"],
            },
        ),
        node(
            "owner_after_replan",
            "TRANSFORM",
            "programme",
            properties={
                "label": "human disposition after a buildability or replan finding",
                "kind": "decision",
                "operation": "HANDLE",
                "outcomes": ["request_replan", "stop"],
            },
        ),
        *[
            node(
                terminal,
                "STAGE",
                "programme",
                properties={"label": terminal.replace("_", " "), "kind": "terminal"},
            )
            for terminal in terminal_nodes
        ],
    ]

    edges = [
        route("route_input", "discussion", "exploration_requested"),
        route("route_input", "propose", "proposal_ready"),
        route("route_input", "halted", "invalid_request"),
        route("discussion", "recommend", "completed"),
        route("recommend", "propose", "completed"),
        route("propose", "feasibility", "completed"),
        route("feasibility", "spec", "completed"),
        route("spec", "code", "completed"),
        route("code", "audit", "buildable"),
        *[
            route("code", "prepare_review", outcome)
            for outcome in CODE_RESULTS
            if outcome != "buildable"
        ],
        *[route("audit", "prepare_review", outcome) for outcome in AUDIT_RESULTS],
    ]
    for role in ("discussion", "recommend", "propose", "feasibility", "spec"):
        for outcome in COMMON_STATUSES:
            if outcome != "completed":
                edges.append(route(role, "prepare_review", outcome))
    for role in ROLES:
        edges.append(route(role, "halted", "failed"))
    edges.extend(
        [
            route("prepare_review", "owner_after_accept", "accept_ready"),
            route("prepare_review", "owner_after_repair", "repair_ready"),
            route("prepare_review", "owner_after_replan", "replan_ready"),
            route("prepare_review", "halted", "evidence_invalid"),
            route("owner_after_accept", "accepted", "accept"),
            route("owner_after_accept", "repair_requested", "request_repair"),
            route("owner_after_accept", "stopped", "stop"),
            route("owner_after_repair", "repair_requested", "request_repair"),
            route("owner_after_repair", "stopped", "stop"),
            route("owner_after_replan", "replan_requested", "request_replan"),
            route("owner_after_replan", "stopped", "stop"),
            edge("route_input", "orchestration_runtime", "TO"),
            *[edge(role, "orchestration_runtime", "TO") for role in ROLES],
            edge("prepare_review", "orchestration_runtime", "TO"),
            edge("orchestrator", "orchestration_runtime", "MAY"),
            edge("owner", "programme", "GOVERNS"),
            edge("role_worker", "role_contract", "IMPLEMENTS"),
            edge("role_worker", "orchestrator", "ON_BEHALF_OF"),
            edge("project_request", "route_input", "BINDS"),
            edge("review_packet", "prepare_review", "BINDS"),
            *[edge(role, "role_contract", "SUBJECT_TO") for role in ROLES],
        ]
    )
    add_declarations(nodes, ["capabilities/__init__.py"], children=True)
    return migrate_v2(
        graph_envelope("development_orchestration_composed", nodes, edges)
    )


# AGENT developer SHALL IMPLEMENT FUNCTION add_declarations.
def add_declarations(nodes, paths, children=False):
    root = nodes[0]
    root["properties"]["state_rules"] = {
        key: {
            "schema": {"type": "string" if isinstance(value, str) else "object"},
            "merge": "replace",
        }
        for key, value in root["properties"]["state"].items()
    }
    for item in nodes:
        if item["type"] == "DATA":
            item["metric_level"] = "BASE_DATA"
    if children:
        paths = paths + [f"role-{role}.trug.json" for role in ROLES]
    paths = paths + ["capabilities/protocol.py"]
    for index, path in enumerate(paths):
        identifier = (
            "capabilities_package"
            if index == 0
            else "protocol_helper"
            if path == "capabilities/protocol.py"
            else "child_" + ROLES[index - 1]
        )
        properties = {"path": path, "digest": file_digest(ROOT / path)}
        if path.startswith("role-"):
            properties["usage"] = "child_rail"
        nodes.append(node(identifier, "DATA", "programme", properties=properties))
        root["contains"].append(identifier)


# AGENT developer SHALL IMPLEMENT FUNCTION migrate_v2.
def migrate_v2(document):
    """Author v2 bindings/gates; application role rails remain DATA declarations."""
    nodes, edges = document["nodes"], document["edges"]
    root = nodes[0]
    root["properties"]["step_protocol_version"] = 2
    edges[:] = [e for e in edges if e["relation"] != "BINDS"]
    nodes.append(node("bound_values", "RECORD", "programme"))
    root["contains"].append("bound_values")
    for item in list(nodes):
        props = item["properties"]
        if props.get("kind") not in {"observation", "decision"}:
            continue
        action = item["id"]
        person = props["kind"] == "decision"
        bindings = []
        selections = (
            [
                ("document", "run_input", []),
                ("expected_role", "state", ["expected_role"]),
            ]
            if action == "load_request"
            else [
                ("request", "state", ["request"]),
                ("expected_role", "state", ["expected_role"]),
            ]
            if action == "execute_role"
            else [
                ("request", "state", ["request"]),
                ("response", "state", ["response"]),
            ]
            if action == "validate_response"
            else [("document", "run_input", ["document"])]
            if action == "route_input"
            else [("workflow", "state", ["workflow"])]
            if not person
            else [("review", "state", ["review"])]
        )
        if (
            document["name"] == "development_orchestration_composed"
            and not person
            and action != "route_input"
        ):
            selections.append(("application_root", "run_input", ["application_root"]))
        for name, source, path in selections:
            identifier = action + "-" + name
            bindings.append(identifier)
            edges.append(
                {
                    "id": identifier,
                    "from_id": "bound_values",
                    "to_id": action,
                    "relation": "BINDS",
                    "properties": {"name": name, "source": source, "path": path},
                }
            )
        files = [
            n["id"]
            for n in nodes
            if n["type"] in {"DATA", "ENDPOINT"} and "path" in n["properties"]
        ]
        props.update(
            action_kind="person" if person else "program",
            gate_id=action + "-gate",
            safe_to_repeat=False,
            command_surface={
                "model": None,
                "harness": None,
                "environment": "host",
                "environment_requirement": "needs",
                "files": files,
                "skills": [],
                "instruction_files": [],
                "memory": [],
                "tools": [],
                "bindings": bindings,
            },
        )
        if not person:
            props["timeout_seconds"] = (
                300 if document["name"] == "development_orchestration_composed" else 30
            )
        if person:
            props.pop("safe_to_repeat")
            descriptor_path = "descriptors/" + action + ".json"
            (ROOT / "descriptors").mkdir(exist_ok=True)
            write_json(
                ROOT / descriptor_path,
                {
                    "action_id": action,
                    "action_kind": "person",
                    "prompt": "Review the bound review packet and submit an exact disposition.",
                    "response_contract": {
                        "description": {
                            "owner_after_accept": "Submit exactly accept, repair or stop.",
                            "owner_after_repair": "Submit exactly repair or stop.",
                            "owner_after_replan": "Submit exactly replan or stop.",
                        }[action]
                    },
                },
            )
            endpoint = action + "-person"
            nodes.append(
                node(
                    endpoint,
                    "ENDPOINT",
                    "programme",
                    properties={
                        "path": descriptor_path,
                        "digest": file_digest(ROOT / descriptor_path),
                    },
                )
            )
            root["contains"].append(endpoint)
            edges.append(edge(action, endpoint, "TO"))
            edges.append(edge("orchestrator", endpoint, "MAY"))
        cases = []
        for route_edge in edges:
            if route_edge["from_id"] != action or route_edge["relation"] != "ROUTES":
                continue
            outcome = route_edge["properties"]["on"]
            route_edge["id"] = action + "-" + outcome + "-route"
            predicate = (
                {"otherwise": True}
                if person and outcome == "stop"
                else {
                    "equals": {
                        "field": {
                            "source": "person_input" if person else "result",
                            "path": [] if person else ["status"],
                        },
                        "constant": {
                            "value": {
                                "request_repair": "repair",
                                "request_replan": "replan",
                            }.get(outcome, outcome)
                            if person
                            else outcome
                        },
                    }
                }
            )
            cases.append(
                {
                    "id": action + "-" + outcome + "-case",
                    "outcome": outcome,
                    "edge": route_edge["id"],
                    "predicate": predicate,
                }
            )
        gate = action + "-gate"
        nodes.append(
            node(gate, "DATA", "programme", properties={"route_gate": {"cases": cases}})
        )
        root["contains"].append(gate)
    return document


def main() -> None:
    role_runtime_digest = file_digest(ROOT / "capabilities" / "role_runtime.py")
    role_entries: dict[str, dict[str, Any]] = {}
    for role in ROLES:
        path = ROOT / f"role-{role}.trug.json"
        document = role_graph(role, role_runtime_digest)
        write_json(path, document)
        role_entries[role] = {
            "graph": path.name,
            "sha256": file_digest(path),
            "terminals": [*role_results(role), *FAIL_TERMINALS],
        }
    registry = {"protocol": "executable-trug.role-registry.v1", "roles": role_entries}
    registry_path = ROOT / "role-registry.json"
    write_json(registry_path, registry)
    parent = parent_graph(
        file_digest(ROOT / "capabilities" / "orchestration_runtime.py"),
        role_runtime_digest,
        file_digest(registry_path),
    )
    write_json(ROOT / "development-orchestration.trug.json", parent)


if __name__ == "__main__":
    main()
