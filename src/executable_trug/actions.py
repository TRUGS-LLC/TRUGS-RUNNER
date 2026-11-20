# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""V2 declaration compilation (Actions §§2, 5; Snapshot §§2–5).

Internal selection only, until cutover. A gate is a DATA node whose properties
contain ``route_gate: {cases: [...]}``; gate_id names that node. Cases carry id,
outcome, edge (an explicit continuation edge id), and predicate. PR3 owns
predicate semantics and static proof; this module establishes declaration closure.

PR12 additive closed grammar (Actions §§4,6,8,12): root discussion =
{model: ID, person: ID, summary: ID, pause: ID, restart: EDGE_ID,
 acceptance: NONEMPTY_STRING, command: NONEMPTY_STRING}; root discussion_limit is a positive integer
(default 12). Roles are distinct and restart names the pause-to-model edge.
BINDS source recorded has exactly {name, source, path, selector}, path = [],
selector = latest_result | reviewed_rounds | reviewed_input; permitted only for
these declared roles. RECORD from_id remains required. Values are reconstructed
from verified prior entries and compared during reader replay. Original PR2
forms remain unchanged; unknown keys/selectors refuse. Rail identity captures
these declarations and edges through the existing canonical graph identity.

Surface bindings list explicit BINDS edge ids. Those edges run from an artifact
to the action and carry {name, source, path}, where source is run_input, state or
data and path is an array of field names/indices. PR4 owns value resolution.
Closed predicate grammar (all objects have exactly the keys shown):
  {equals: {field: FIELD, constant: VALUE}}
  {field_equals: {left: FIELD, right: FIELD}}
  {in: {field: FIELD, set: VALUE}}
  {present: FIELD}
  {schema_valid: {field: FIELD, schema: VALUE}}
  {all: [PREDICATE, ...]} (nonempty; otherwise cannot be nested)
  {otherwise: true} (only the final case)
FIELD = {source: SOURCE, path: PATH}; SOURCE is result, pre_state, post_state,
input, person_input, or runner_evidence. PATH is an array of nonempty field names
and nonnegative integer indices (empty selects the whole source).
VALUE = {value: JSON} (constant captured in the rail) or
{definition: ID, path: PATH} (a pinned captured DATA definition). Inline sets
must be arrays (including the empty finite set); inline schemas must be objects or booleans. PR3 owns
reference resolution, schema interpretation, evaluation and safety proofs.
Unknown forms, sources, members and malformed paths refuse admission.

files = [ID | {run_artifact: ID, path: RELATIVE_PATH}, ...]. String IDs select
pinned definitions. Artifact IDs are unique, disjoint from graph node IDs; paths
are unique canonical relative POSIX paths without empty/dot/parent components,
backslashes or NUL. They identify writable run outputs, never definition bytes.
PR4 supplies these locations; stage 3 owns mount/environment enforcement.

Other surface resource lists name pinned ENDPOINT/DATA nodes; no pathname lookup,
implicit default, registry scan or live definition substitution is performed.
New code from the merged specification; no external source code carried.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .admission import (
    AdmissionError,
    AdmissionViolation,
    continuations_of,
    is_pinned,
    resolve_within,
)
from .identity import bytes_sha256
from .json_codec import clone, loads

ACTION_KINDS = frozenset({"tool", "program", "model", "person"})
SURFACE_FIELDS = frozenset(
    {
        "model",
        "harness",
        "environment",
        "environment_requirement",
        "files",
        "skills",
        "instruction_files",
        "memory",
        "tools",
        "bindings",
    }
)
RESOURCE_FIELDS = ("files", "skills", "instruction_files", "tools")


# AGENT developer SHALL DEFINE RECORD action.
@dataclass(frozen=True)
class Action:
    id: str
    kind: str
    endpoint: str
    gate_id: str
    gate: Mapping[str, Any]
    command_surface: Mapping[str, Any]
    bindings: tuple[Mapping[str, Any], ...]
    definitions: Mapping[str, bytes]
    discussion: Mapping[str, Any] | None = None
    timeout_seconds: int | None = None


def _refuse(check: str, location: str, expected: Any, observed: Any) -> None:
    raise AdmissionError(
        f"v2 {check} at {location}",
        evidence=AdmissionViolation(
            f"v2 {check} at {location}",
            check=check,
            relative_path=location,
            expected=expected,
            observed=observed,
            citations=(
                "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§2,5,8",
                "SPEC/SPEC-261003-snapshot-identity-pinning.md §§2–5",
            )
            + (
                ("Only tool, program, model and person actions are supported",)
                if check == "unsupported_feature"
                else ()
            ),
        ),
    )


def _names(value: Any, location: str) -> list[str]:
    if (
        not isinstance(value, list)
        or any(not isinstance(v, str) or not v for v in value)
        or len(set(value)) != len(value)
    ):
        _refuse("action_surface", location, "unique nonempty ids", value)
    return value


def _path(value: Any) -> bool:
    return isinstance(value, list) and all(
        isinstance(v, str) and bool(v) or type(v) is int and v >= 0 for v in value
    )


def _predicate(
    value: Any, location: str, by_id: dict, resources: set, *, final: bool = False
) -> None:
    """Validate serialization only; captured references are pinned below."""

    def refuse():
        _refuse("action_gate", location, "closed v2 predicate/operand grammar", value)

    def field(v):
        if (
            not isinstance(v, dict)
            or set(v) != {"source", "path"}
            or not isinstance(v["source"], str)
            or v["source"]
            not in {
                "result",
                "pre_state",
                "post_state",
                "input",
                "person_input",
                "runner_evidence",
            }
            or not _path(v["path"])
        ):
            refuse()

    def captured(v, form):
        if not isinstance(v, dict):
            refuse()
        if set(v) == {"value"}:
            if form == "in" and not isinstance(v["value"], list):
                refuse()
            if form == "schema_valid" and not isinstance(v["value"], (dict, bool)):
                refuse()
        elif set(v) == {"definition", "path"}:
            identity = v["definition"]
            n = by_id.get(identity) if isinstance(identity, str) else None
            if (
                not n
                or n.get("type") != "DATA"
                or not is_pinned(n)
                or not _path(v["path"])
            ):
                refuse()
            resources.add(identity)
        else:
            refuse()

    if not isinstance(value, dict) or len(value) != 1:
        refuse()
    form, body = next(iter(value.items()))
    if form == "otherwise":
        if body is not True or not final:
            refuse()
    elif form == "present":
        field(body)
    elif form == "all":
        if not isinstance(body, list) or not body:
            refuse()
        for i, item in enumerate(body):
            _predicate(item, f"{location}/all/{i}", by_id, resources)
    elif form == "field_equals":
        if not isinstance(body, dict) or set(body) != {"left", "right"}:
            refuse()
        field(body["left"])
        field(body["right"])
    elif form in {"equals", "in", "schema_valid"}:
        key = {"equals": "constant", "in": "set", "schema_valid": "schema"}[form]
        if not isinstance(body, dict) or set(body) != {"field", key}:
            refuse()
        field(body["field"])
        captured(body[key], form)
    else:
        refuse()


def _files(value: Any, location: str, by_id: dict) -> set[str]:
    if not isinstance(value, list):
        _refuse("action_surface", location, "files array", value)
    definitions = set()
    identities = set()
    paths = set()
    for member in value:
        if isinstance(member, str) and member:
            identity = member
            definitions.add(member)
        elif isinstance(member, dict) and set(member) == {"run_artifact", "path"}:
            identity, path = member["run_artifact"], member["path"]
            if (
                not isinstance(identity, str)
                or not identity
                or identity in by_id
                or not isinstance(path, str)
                or not path
                or "\\" in path
                or "\0" in path
                or PurePosixPath(path).is_absolute()
                or any(v in {"", ".", ".."} for v in path.split("/"))
                or path in paths
            ):
                _refuse(
                    "action_surface",
                    location,
                    "unique canonical run-artifact declaration",
                    member,
                )
            paths.add(path)
        else:
            _refuse(
                "action_surface",
                location,
                "definition id or closed run-artifact declaration",
                member,
            )
        if identity in identities:
            _refuse("action_surface", location, "unique file identities", member)
        identities.add(identity)
    return definitions


# AGENT developer SHALL IMPLEMENT FUNCTION compile_actions.
def compile_actions(
    graph: Mapping[str, Any], root: Path | None = None
) -> dict[str, Action]:
    """Check every declaration, including unreachable nodes; retain definition bytes.

    With no root only structural checks are possible. load_program always supplies
    the exact supplied definition tree, and snapshot admission supplies its copy.
    """
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    roots = [
        n
        for n in nodes
        if n.get("parent_id") is None and "entry" in (n.get("properties") or {})
    ]
    if len(roots) != 1 or roots[0]["properties"].get("step_protocol_version") != 2:
        _refuse(
            "action_version",
            "root/step_protocol_version",
            2,
            [n.get("properties", {}).get("step_protocol_version") for n in roots],
        )
    from .discussion import declaration

    discussion = declaration(roots[0]["properties"])
    by_id = {n["id"]: n for n in nodes}
    if discussion and any(
        discussion[k] not in by_id for k in ("model", "person", "summary", "pause")
    ):
        _refuse(
            "discussion_invalid", "root/discussion", "declared action roles", discussion
        )
    if len(by_id) != len(nodes):
        _refuse("action_declaration", "nodes", "unique ids", [n["id"] for n in nodes])
    edge_ids = [e["id"] for e in edges if "id" in e]
    if any(not isinstance(i, str) or not i for i in edge_ids) or len(
        set(edge_ids)
    ) != len(edge_ids):
        _refuse(
            "action_binding", "edges", "graph-wide unique explicit edge ids", edge_ids
        )
    result = {}
    used_gates = set()
    used_bindings = set()
    flow = {
        e[k]
        for e in edges
        if e.get("relation") in {"ROUTES", "RETURNS_TO"}
        for k in ("from_id", "to_id")
    }
    for node in nodes:
        p = node.get("properties") or {}
        location = f"nodes/{node['id']}/properties"
        if node is not roots[0] and {"discussion", "discussion_limit"} & p.keys():
            _refuse(
                "discussion_invalid", location, "discussion declared at root only", p
            )
        action_fields = {"action_kind", "gate_id", "command_surface"}
        terminal = p.get("kind") == "terminal"
        if terminal:
            if action_fields & p.keys() or continuations_of(node["id"], edges):
                _refuse(
                    "action_declaration", location, "terminal without action or gate", p
                )
            continue
        if not (
            node["id"] in flow or p.get("kind") is not None or action_fields & p.keys()
        ):
            continue
        kind = p.get("action_kind")
        if not isinstance(kind, str) or kind not in ACTION_KINDS:
            _refuse(
                "unsupported_feature",
                location + "/action_kind",
                sorted(ACTION_KINDS),
                kind,
            )
        if p.get("kind") != ("decision" if kind == "person" else "observation"):
            _refuse(
                "action_declaration",
                location + "/kind",
                "decision only for person",
                p.get("kind"),
            )
        if "timeout_seconds" in p and (
            type(p["timeout_seconds"]) is not int or p["timeout_seconds"] <= 0
        ):
            _refuse(
                "action_declaration",
                location + "/timeout_seconds",
                "positive integer seconds",
                p["timeout_seconds"],
            )
        endpoints = [
            e["to_id"]
            for e in edges
            if e.get("from_id") == node["id"]
            and e.get("relation") == "TO"
            and by_id.get(e.get("to_id"), {}).get("type") == "ENDPOINT"
        ]
        if len(endpoints) != 1:
            _refuse(
                "action_endpoint", location, "exactly one pinned ENDPOINT", endpoints
            )
        endpoint = endpoints[0]
        gate_id = p.get("gate_id")
        gate_node = by_id.get(gate_id) if isinstance(gate_id, str) else None
        gate = (
            (gate_node.get("properties") or {}).get("route_gate") if gate_node else None
        )
        if (
            not gate_node
            or gate_node.get("type") != "DATA"
            or gate_id in used_gates
            or not isinstance(gate, dict)
            or set(gate) != {"cases"}
            or not isinstance(gate["cases"], list)
            or not gate["cases"]
        ):
            _refuse(
                "action_gate",
                location + "/gate_id",
                "one unique captured route gate",
                gate_id,
            )
        used_gates.add(gate_id)
        # Case/edge correspondence belongs here; predicate interpretation is PR3.
        routes = continuations_of(node["id"], edges)
        route_ids = [e.get("id") for e in routes]
        cases = gate["cases"]
        if (
            any(
                not isinstance(c, dict)
                or set(c) != {"id", "outcome", "edge", "predicate"}
                or any(
                    not isinstance(c[k], str) or not c[k]
                    for k in ("id", "outcome", "edge")
                )
                or not isinstance(c["predicate"], dict)
                for c in cases
            )
            or any(not isinstance(i, str) or not i for i in route_ids)
            or len(set(route_ids)) != len(route_ids)
        ):
            _refuse(
                "action_gate",
                location,
                "closed cases and explicit unique edge ids",
                gate,
            )
        for field in ("id", "outcome", "edge"):
            if len({c[field] for c in cases}) != len(cases):
                _refuse("action_gate", location, "unique case ids/outcomes/edges", gate)
        if {c["edge"] for c in cases} != set(route_ids) or any(
            not any(
                e["id"] == c["edge"]
                and e.get("properties", {}).get("on") == c["outcome"]
                for e in routes
            )
            for c in cases
        ):
            _refuse("action_gate", location, "exact case/edge outcome coverage", gate)
        predicate_resources = set()
        for i, case in enumerate(cases):
            _predicate(
                case["predicate"],
                f"nodes/{gate_id}/properties/route_gate/cases/{i}/predicate",
                by_id,
                predicate_resources,
                final=i == len(cases) - 1,
            )
        surface = p.get("command_surface")
        if not isinstance(surface, dict) or set(surface) != SURFACE_FIELDS:
            _refuse(
                "action_surface",
                location + "/command_surface",
                sorted(SURFACE_FIELDS),
                surface,
            )
        model = surface["model"]
        if kind == "model":
            default = roots[0]["properties"].get("default_model")
            if model is None:
                model = default
            if not isinstance(model, str) or not model:
                _refuse(
                    "action_surface",
                    location + "/model",
                    "explicit model or rail default_model",
                    model,
                )
        elif model is not None:
            _refuse("action_surface", location + "/model", None, model)
        if (
            surface["environment"] != "host"
            or surface["environment_requirement"] != "needs"
        ):
            _refuse(
                "unsupported_feature",
                location + "/environment",
                "host/needs in stage 2",
                surface,
            )
        if surface["memory"] != []:
            _refuse("unsupported_feature", location + "/memory", [], surface["memory"])
        resources = {endpoint} | predicate_resources
        for field in RESOURCE_FIELDS:
            resources.update(
                _files(surface[field], location + "/files", by_id)
                if field == "files"
                else _names(surface[field], location + "/" + field)
            )
        harness = surface["harness"]
        if harness is not None:
            if not isinstance(harness, str) or not harness:
                _refuse(
                    "action_surface",
                    location + "/harness",
                    "pinned adapter id or null",
                    harness,
                )
            resources.add(harness)
        bindings = []
        for binding_id in _names(surface["bindings"], location + "/bindings"):
            matches = [
                e
                for e in edges
                if e.get("id") == binding_id
                and e.get("relation") == "BINDS"
                and e.get("to_id") == node["id"]
            ]
            if len(matches) != 1:
                _refuse(
                    "action_binding",
                    location,
                    "one BINDS edge per binding id",
                    binding_id,
                )
            e = matches[0]
            b = e.get("properties")
            if (
                not isinstance(b, dict)
                or set(b)
                != (
                    {"name", "source", "path", "selector"}
                    if b.get("source") == "recorded"
                    else {"name", "source", "path"}
                )
                or not isinstance(b["name"], str)
                or not b["name"]
                or not isinstance(b["source"], str)
                or b["source"] not in {"run_input", "state", "data", "recorded"}
                or not isinstance(b["path"], list)
                or any(
                    not (isinstance(v, str) or type(v) is int and v >= 0)
                    for v in b["path"]
                )
                or any(old["properties"]["name"] == b["name"] for old in bindings)
            ):
                _refuse("action_binding", location, "closed named typed binding", b)
            if b["source"] == "recorded":
                from .discussion import validate_selector

                validate_selector(discussion, node["id"], e)
            source_node = by_id.get(e["from_id"], {})
            if b["source"] == "data":
                if source_node.get("type") != "DATA":
                    _refuse("action_binding", location, "captured DATA source", e)
                resources.add(e["from_id"])
            elif source_node.get("type") != "RECORD":
                _refuse("action_binding", location, "RECORD source for input/state", e)
            bindings.append(clone(e))
            used_bindings.add(id(e))
        definitions = {}
        for resource in sorted(resources):
            declared = by_id.get(resource)
            if not declared or not is_pinned(declared):
                _refuse(
                    "action_surface",
                    location,
                    "pinned ENDPOINT/DATA resource",
                    resource,
                )
            rp = declared.get("properties") or {}
            if root is not None:
                path = resolve_within(root, rp["path"])
                raw = path.read_bytes()
                if bytes_sha256(raw) != rp["digest"]:
                    _refuse(
                        "dependency_pin", rp["path"], rp["digest"], bytes_sha256(raw)
                    )
                definitions[resource] = raw
        if kind in {"model", "person"} and root is not None:
            rp = by_id[endpoint]["properties"]
            path = resolve_within(root, rp["path"])
            if path.stat().st_mode & 0o111:
                _refuse(
                    "action_descriptor", rp["path"], "non-executable JSON", "executable"
                )
            try:
                descriptor = loads(
                    definitions[endpoint].decode("utf-8"), reject_duplicates=True
                )
            except (ValueError, UnicodeError) as exc:
                _refuse("action_descriptor", rp["path"], "JSON declaration", str(exc))
            if (
                not isinstance(descriptor, dict)
                or descriptor.get("action_id") != node["id"]
                or descriptor.get("action_kind") != kind
            ):
                _refuse(
                    "action_descriptor",
                    rp["path"],
                    {"action_id": node["id"], "action_kind": kind},
                    descriptor,
                )
        compiled_surface = clone(surface)
        compiled_surface["model"] = model
        result[node["id"]] = Action(
            node["id"],
            kind,
            endpoint,
            gate_id,
            clone(gate),
            compiled_surface,
            tuple(bindings),
            definitions,
            discussion
            if discussion
            and node["id"]
            in [discussion[k] for k in ("model", "person", "summary", "pause")]
            else None,
            timeout_seconds=p.get("timeout_seconds"),
        )
        # Keep v2-only schema machinery off legacy program startup paths.
        from .gate_admission import validate_gate

        state_keys = set(roots[0]["properties"].get("state", {}))
        validate_gate(
            result[node["id"]],
            state_keys,
            routes,
            require_definitions=root is not None,
            state_rules=roots[0]["properties"].get("state_rules"),
        )
    unclaimed = [
        e for e in edges if e.get("relation") == "BINDS" and id(e) not in used_bindings
    ]
    orphan_gates = [
        n["id"]
        for n in nodes
        if "route_gate" in (n.get("properties") or {}) and n["id"] not in used_gates
    ]
    if unclaimed or orphan_gates:
        _refuse(
            "action_declaration",
            "nodes/edges",
            "no unclaimed gates/bindings",
            {"gates": orphan_gates, "bindings": unclaimed},
        )
    if discussion and any(
        discussion[k] not in result for k in ("model", "person", "summary", "pause")
    ):
        _refuse(
            "discussion_invalid",
            "root/discussion",
            "four nonterminal action roles",
            discussion,
        )
    return result
