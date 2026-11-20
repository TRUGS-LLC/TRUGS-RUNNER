# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Deterministic authoring only; execution remains in the TRUGS runner."""

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from trugs_runner.nodes import Node


# AGENT developer SHALL IMPLEMENT FUNCTION json_bytes.
def json_bytes(value):
    return (
        json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
        + "\n"
    ).encode("utf-8")


# AGENT developer SHALL IMPLEMENT FUNCTION graph_node.
def graph_node(identity, noun, properties):
    return {
        "id": identity,
        "type": noun,
        "properties": properties,
        "parent_id": "root",
        "contains": [],
        "metric_level": "BASE_" + noun,
        "dimension": "control",
    }


# AGENT developer SHALL DEFINE RECORD rail.
@dataclass(frozen=True)
class Rail:
    """List nodes and route (action, outcome) pairs to fixed destinations.

    State, state_rules and discussion are existing root declarations, passed to
    the engine unchanged. Samples use executable_trug create's sample format.
    write creates a new directory exclusively; it never overwrites a rail.
    """

    name: str
    nodes: tuple[Node, ...]
    routes: dict[tuple[str, str], str]
    terminals: tuple[str, ...]
    entry: str | None = None
    max_steps: int = 100
    state: dict = field(default_factory=dict)
    state_rules: dict = field(default_factory=dict)
    discussion: dict | None = None
    discussion_limit: int = 12

    # AGENT developer SHALL IMPLEMENT FUNCTION render.
    def render(self, samples):
        """Return every output byte without reading a runtime or changing files."""
        if not self.nodes:
            raise ValueError("a rail needs an action")
        expected = {(n.id, c.outcome) for n in self.nodes for c in n.cases}
        if set(self.routes) != expected:
            raise ValueError("routes must cover exactly the gate outcomes")
        properties = {
            "entry": self.entry or self.nodes[0].id,
            "actor": "actor",
            "max_steps": self.max_steps,
            "state": self.state,
            "state_rules": self.state_rules,
            "step_protocol_version": 2,
        }
        if self.discussion is not None:
            properties.update(
                discussion=self.discussion, discussion_limit=self.discussion_limit
            )
        nodes = [
            graph_node("root", "PIPELINE", properties),
            graph_node("actor", "PARTY", {}),
            graph_node("bound-input", "RECORD", {}),
        ]
        edges, files, definitions = [], {}, {}
        for action in self.nodes:
            self._action(action, nodes, edges, files, definitions)
        nodes.extend(
            graph_node(identity, "PARTY", {"kind": "terminal"})
            for identity in self.terminals
        )
        ids = [n["id"] for n in nodes]
        if len(set(ids)) != len(ids):
            raise ValueError(
                "node ids must be unique and routes must cover exactly the gate outcomes"
            )
        if properties["entry"] not in {n.id for n in self.nodes}:
            raise ValueError("entry must name an action")
        if any(
            target not in {n.id for n in self.nodes} | set(self.terminals)
            for target in self.routes.values()
        ):
            raise ValueError("every route must name an action or terminal")
        edge_ids = [e["id"] for e in edges if "id" in e]
        if len(set(edge_ids)) != len(edge_ids):
            raise ValueError("edge ids must be unique")
        nodes[0]["parent_id"] = None
        nodes[0]["contains"] = ids[1:]
        files["rail.json"] = json_bytes(
            {
                "name": self.name,
                "version": "1.0.0",
                "type": "PROJECT",
                "dimension": "control",
                "dimensions": {"control": {"description": "Authored rail"}},
                "nodes": nodes,
                "edges": edges,
            }
        )
        files["samples.json"] = json_bytes(samples)
        return files

    # AGENT developer SHALL IMPLEMENT FUNCTION add_file.
    @staticmethod
    def _add_file(definition, noun, nodes, files, definitions):
        path = PurePosixPath(definition.path)
        if (
            path.is_absolute()
            or path.as_posix() != definition.path
            or any(part in {".", ".."} for part in path.parts)
            or not path.parts
            or "\\" in definition.path
            or "\x00" in definition.path
            or path.parts[0] in {"rail.json", "samples.json"}
        ):
            raise ValueError(
                "definition path must be canonical, relative and distinct from output files"
            )
        key = (definition, noun)
        if definition.id in definitions:
            if definitions[definition.id] != key:
                raise ValueError("conflicting definition id")
            return
        if definition.path in files:
            raise ValueError("definition paths must be unique")
        definitions[definition.id] = key
        files[definition.path] = definition.content
        nodes.append(
            graph_node(
                definition.id,
                noun,
                {
                    "path": definition.path,
                    "digest": "sha256:"
                    + hashlib.sha256(definition.content).hexdigest(),
                },
            )
        )

    # AGENT developer SHALL IMPLEMENT FUNCTION action.
    def _action(self, action, nodes, edges, files, definitions):
        self._add_file(action.endpoint, "ENDPOINT", nodes, files, definitions)
        for definition in action.files:
            self._add_file(definition, "DATA", nodes, files, definitions)
        if len({b.name for b in action.inputs}) != len(action.inputs):
            raise ValueError("binding names must be unique within an action")
        surface = {
            "model": None,
            "harness": None,
            "environment": "host",
            "environment_requirement": "needs",
            "files": [f.id for f in action.files],
            "skills": [],
            "instruction_files": [],
            "memory": [],
            "tools": [],
        } | action.surface
        surface["bindings"] = [action.id + "-input-" + b.name for b in action.inputs]
        properties = dict(action.properties)
        properties.update(
            kind="decision" if action.action_kind == "person" else "observation",
            action_kind=action.action_kind,
            gate_id=action.id + "-gate",
            command_surface=surface,
            result_schema=action.output,
        )
        nodes.append(graph_node(action.id, "PARTY", properties))
        cases = []
        for case in action.cases:
            edge_id = action.id + "-route-" + case.outcome
            cases.append(
                {
                    "id": action.id + "-case-" + case.outcome,
                    "outcome": case.outcome,
                    "edge": edge_id,
                    "predicate": case.predicate,
                }
            )
            edges.append(
                {
                    "id": edge_id,
                    "from_id": action.id,
                    "to_id": self.routes[(action.id, case.outcome)],
                    "relation": "RETURNS_TO" if case.returning else "ROUTES",
                    "properties": {"on": case.outcome},
                }
            )
        nodes.append(
            graph_node(action.id + "-gate", "DATA", {"route_gate": {"cases": cases}})
        )
        edges.extend(
            [
                {"from_id": "actor", "to_id": action.endpoint.id, "relation": "MAY"},
                {"from_id": action.id, "to_id": action.endpoint.id, "relation": "TO"},
            ]
        )
        for binding, edge_id in zip(action.inputs, surface["bindings"], strict=True):
            edges.append(
                {
                    "id": edge_id,
                    "from_id": binding.definition
                    if binding.source == "data"
                    else "bound-input",
                    "to_id": action.id,
                    "relation": "BINDS",
                    "properties": binding.properties(),
                }
            )

    # AGENT developer SHALL IMPLEMENT FUNCTION write.
    def write(self, directory, *, samples):
        """Write a fresh draft with pins computed from the exact emitted bytes."""
        files = self.render(samples)
        root = Path(directory)
        root.mkdir(parents=True, exist_ok=False)
        for name, content in sorted(files.items()):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        return {"graph": str(root / "rail.json"), "samples": str(root / "samples.json")}
