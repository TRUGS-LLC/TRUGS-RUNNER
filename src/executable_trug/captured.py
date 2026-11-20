# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Load the execution objects of a rail already validated at run creation."""

from pathlib import Path

from .actions import RESOURCE_FIELDS, Action
from .admission import continuations_of, gates_of, is_pinned
from .json_codec import loads
from .program import Capability, Gate, Node, Program
from .snapshot import SnapshotError


# AGENT developer SHALL DEFINE RECORD captured_definitions.
class CapturedDefinitions(dict):
    def __init__(self, root, by_id, resources):
        super().__init__()
        self.root, self.by_id = root, by_id
        self.resources = resources

    def __missing__(self, key):
        if key not in self.resources:
            raise KeyError(key)
        value = (self.root / self.by_id[key]["properties"]["path"]).read_bytes()
        self[key] = value
        return value

    def __contains__(self, key):
        return key in self.resources


# AGENT developer SHALL IMPLEMENT FUNCTION definition_references.
def definition_references(value):
    if isinstance(value, dict):
        if set(value) == {"definition", "path"}:
            yield value["definition"]
        elif "value" not in value:
            for child in value.values():
                yield from definition_references(child)
    elif isinstance(value, list):
        for child in value:
            yield from definition_references(child)


# AGENT developer SHALL IMPLEMENT FUNCTION load_captured_program.
def load_captured_program(binding, *, actions_v2=False):
    """Arrange captured declarations without admission, pin or identity checks."""
    root = Path(binding["snapshot_store"]) / binding["snapshot_id"] / "tree"
    path = root / binding["rail_path"]
    try:
        graph = loads(path.read_text(encoding="utf-8"))
        raw_nodes, edges = graph["nodes"], graph["edges"]
        by_id = {n["id"]: n for n in raw_nodes}
        props = next(
            n["properties"]
            for n in raw_nodes
            if n.get("parent_id") is None and "entry" in n.get("properties", {})
        )
        capabilities, data, permissions, nodes = {}, {}, {}, {}
        for n in raw_nodes:
            if is_pinned(n):
                p = n["properties"]
                target = capabilities if n["type"] == "ENDPOINT" else data
                target[n["id"]] = Capability(n["id"], p["path"], p["digest"])
        actor = props["actor"]
        for e in edges:
            if e["relation"] in {"SHALL", "SHALL_NOT", "MAY"}:
                permissions.setdefault(e["from_id"], {})[e["to_id"]] = e["relation"]
        discussion = props.get("discussion")
        if discussion:
            discussion = discussion | {"limit": props.get("discussion_limit", 12)}
        for n in raw_nodes:
            p = n.get("properties", {})
            if "kind" not in p:
                continue
            identity = n["id"]
            routes = continuations_of(identity, edges)
            endpoint = next(
                (
                    e["to_id"]
                    for e in edges
                    if e["from_id"] == identity
                    and e["relation"] == "TO"
                    and e["to_id"] in capabilities
                ),
                None,
            )
            gates = {}
            for e in gates_of(identity, raw_nodes, edges):
                g = e["properties"]
                gates[g["key"]] = Gate(e["to_id"], g["requires"], g.get("type"))
            action = None
            if actions_v2 and p["kind"] != "terminal":
                surface = p["command_surface"].copy()
                if p["action_kind"] == "model" and surface["model"] is None:
                    surface["model"] = props["default_model"]
                gate = by_id[p["gate_id"]]["properties"]["route_gate"]
                bindings = tuple(
                    next(e for e in edges if e.get("id") == name)
                    for name in surface["bindings"]
                )
                resources = {endpoint} | set(definition_references(gate))
                for field in RESOURCE_FIELDS:
                    resources.update(r for r in surface[field] if isinstance(r, str))
                if surface["harness"]:
                    resources.add(surface["harness"])
                resources.update(
                    e["from_id"]
                    for e in bindings
                    if e["properties"]["source"] == "data"
                )
                action = Action(
                    identity,
                    p["action_kind"],
                    endpoint,
                    p["gate_id"],
                    gate,
                    surface,
                    bindings,
                    CapturedDefinitions(root, by_id, resources),
                    discussion
                    if discussion
                    and identity
                    in [discussion[k] for k in ("model", "person", "summary", "pause")]
                    else None,
                    timeout_seconds=p.get("timeout_seconds"),
                )
            nodes[identity] = Node(
                identity,
                n["type"],
                p["kind"],
                p.get("operation"),
                tuple(p.get("outcomes", ())),
                p.get("bound"),
                {e["properties"]["on"]: e["to_id"] for e in routes},
                frozenset(
                    e["properties"]["on"]
                    for e in routes
                    if e["relation"] == "RETURNS_TO"
                ),
                endpoint,
                gates,
                action,
            )
        return Program(
            graph["name"],
            path,
            binding["rail_id"],
            binding["rail_l1"],
            binding["rail_bytes_sha256"],
            props["entry"],
            props["max_steps"],
            props["state"],
            nodes,
            capabilities,
            permissions,
            actor,
            data,
            frozenset(k for n in nodes.values() for k in n.gates),
            props["state_rules"],
            2 if actions_v2 else 1,
        )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        StopIteration,
    ) as exc:
        raise SnapshotError(
            "captured rail could not be loaded: " + str(exc),
            check="snapshot_load",
            relative_path=binding["rail_path"],
            missing_or_unreadable=str(exc),
        ) from exc
