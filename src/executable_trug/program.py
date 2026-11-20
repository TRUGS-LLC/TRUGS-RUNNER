# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Compile an admitted graph into the structure the rail executes.

Nothing here decides what a programme does. Every node, capability, permission and
continuation is read from the graph; this module only arranges them for lookup and
refuses a graph that has not passed CORE, composition and admission.

Compilation is where closure is established in both directions. A capability the
graph names must resolve to an installed, pinned artifact, and the rail can only ever
offer a node the capability that node itself names.

The root names the actor whose requests the rail serves, in `properties.actor`. Every
capability invocation is that actor's, and is admitted only where the graph's modal
edges permit it.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .actions import Action, compile_actions
from .admission import (
    CAPABILITY_RELATION,
    CAPABILITY_TYPE,
    DATA_TYPE,
    KIND_DECISION,
    KIND_TERMINAL,
    RETURNING_RELATION,
    V2_CITATIONS,
    AdmissionError,
    AdmissionViolation,
    check_admission,
    check_gates,
    continuations_of,
    gates_of,
    is_pinned,
    resolve_within,
)
from .composition import check_composition
from .identity import IdentityError, bytes_sha256, parse_rail, rail_identity
from .json_codec import loads
from .vocabulary import is_actor

MAX_GRAPH_BYTES = 1 << 20
MAX_STEPS_CAP = 100_000


# AGENT developer SHALL DEFINE RECORD program_error.
class ProgramError(AdmissionError):
    """The graph is not an admissible executable TRUG."""


# AGENT developer SHALL IMPLEMENT FUNCTION program_check.
@contextmanager
def _program_check(check: str, path: Path, root: Path, *, actions_v2: bool = False):
    """Retain admission phase and member across program error translations."""
    try:
        yield
    except (
        AdmissionError,
        ImportError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
        OverflowError,
    ) as exc:
        if isinstance(exc, AdmissionError) and exc.evidence is not None:
            if actions_v2:
                exc.evidence.citations = tuple(
                    dict.fromkeys(exc.evidence.citations + V2_CITATIONS)
                )
            raise
        try:
            relative = path.absolute().relative_to(root.absolute()).as_posix()
        except ValueError:
            if not actions_v2:
                raise
            relative = path.as_posix()
        raise ProgramError(
            str(exc),
            evidence=AdmissionViolation(
                str(exc),
                check=check,
                relative_path=relative,
                missing_or_unreadable=str(exc),
                citations=V2_CITATIONS if actions_v2 else (),
            ),
        ) from exc


# AGENT developer SHALL DEFINE RECORD capability.
@dataclass(frozen=True)
class Capability:
    """One installed, pinned artifact the graph authorizes: a capability or data."""

    id: str
    path: str
    digest: str


# AGENT developer SHALL DEFINE RECORD gate.
@dataclass(frozen=True)
class Gate:
    """What a proposed value for one state key must name in one pinned data TRUG."""

    data: str
    requires: str
    type: str | None


# AGENT developer SHALL DEFINE RECORD node.
@dataclass(frozen=True)
class Node:
    """One node of the control surface, with its authored continuations."""

    id: str
    type: str
    kind: str
    operation: str | None
    outcomes: tuple[str, ...]
    bound: int | None
    routes: Mapping[str, str]
    returning: frozenset[str]
    capability: str | None
    gates: Mapping[str, Gate]
    action: Action | None = None

    # AGENT developer SHALL IMPLEMENT FUNCTION is_terminal.
    def is_terminal(self) -> bool:
        """Report whether the cursor stops here."""

        return self.kind == KIND_TERMINAL

    # AGENT developer SHALL IMPLEMENT FUNCTION is_decision.
    def is_decision(self) -> bool:
        """Report whether an actor selects this node's outcome."""

        return self.kind == KIND_DECISION


# AGENT developer SHALL DEFINE RECORD program.
@dataclass(frozen=True)
class Program:
    """One compiled control surface."""

    name: str
    source_path: Path
    rail_id: str
    rail_l1: str
    rail_bytes_sha256: str
    entry: str
    max_steps: int
    initial_state: Mapping[str, Any]
    nodes: Mapping[str, Node]
    capabilities: Mapping[str, Capability]
    permissions: Mapping[str, Mapping[str, str]]
    actor: str
    data: Mapping[str, Capability]
    gated_keys: frozenset[str]
    state_rules: Mapping[str, Any] | None = None
    step_protocol_version: int = 1

    # AGENT developer SHALL IMPLEMENT FUNCTION may_invoke.
    def may_invoke(self, actor: str, capability: str) -> bool:
        """Report whether the graph permits one actor to invoke one capability.

        Absence of a permitting modal is a refusal. A `SHALL_NOT` is a refusal that
        the graph states explicitly; both fail closed.
        """

        return self.permissions.get(actor, {}).get(capability) in {"SHALL", "MAY"}

    # AGENT developer SHALL IMPLEMENT FUNCTION forbids.
    def forbids(self, actor: str, capability: str) -> bool:
        """Report whether a `SHALL_NOT` edge explicitly forbids the invocation."""

        return self.permissions.get(actor, {}).get(capability) == "SHALL_NOT"


def _fail(message: str) -> None:
    raise ProgramError(message)


# AGENT developer SHALL IMPLEMENT FUNCTION compile_program.
def compile_program(
    graph: Mapping[str, Any],
    source: Path,
    digest: str,
    *,
    actions_v2: bool = False,
    definition_root: Path | None = None,
) -> Program:
    """Arrange an already-admitted graph for execution."""

    actions = compile_actions(graph, definition_root) if actions_v2 else {}
    if actions_v2:
        from .model_admission import validate_model_admission

        validate_model_admission(graph, actions)
    nodes_raw = graph.get("nodes") or []
    edges = graph.get("edges") or []
    by_id = {str(node["id"]): node for node in nodes_raw if "id" in node}

    root = next(
        (
            n
            for n in nodes_raw
            if n.get("parent_id") is None and "entry" in (n.get("properties") or {})
        ),
        None,
    )
    if root is None:
        _fail("no root node declares an entry")
    root_properties = root.get("properties") or {}
    entry = root_properties.get("entry")
    if entry not in by_id:
        _fail(f"entry {entry!r} is not a node in the graph")
    max_steps = root_properties.get("max_steps")
    if type(max_steps) is not int or not 1 <= max_steps <= MAX_STEPS_CAP:
        _fail(f"max_steps must be an integer in 1..{MAX_STEPS_CAP}")
    initial_state = root_properties.get("state")
    if not isinstance(initial_state, dict):
        _fail("the root must declare the programme's initial state")
    if any(not isinstance(key, str) for key in initial_state):
        _fail("every declared state key must be a string")
    actor = root_properties.get("actor")
    if not isinstance(actor, str) or actor not in by_id:
        _fail("the root must name, in properties.actor, the actor the rail serves")
    if not is_actor(str(by_id[actor].get("type"))):
        _fail(f"the root's actor {actor!r} is not an Actor node")

    malformed = check_gates(nodes_raw, edges)
    if malformed:
        _fail("graph carries a malformed gate:\n  " + "\n  ".join(malformed))

    capabilities: dict[str, Capability] = {}
    data: dict[str, Capability] = {}
    for node in nodes_raw:
        if not is_pinned(node):
            continue
        node_id = str(node.get("id"))
        properties = node.get("properties") or {}
        if "path" not in properties or "digest" not in properties:
            _fail(f"capability {node_id!r} is unpinned; it declares no path and digest")
        pinned = Capability(
            id=node_id,
            path=str(properties["path"]),
            digest=str(properties["digest"]),
        )
        if str(node.get("type")) == CAPABILITY_TYPE:
            capabilities[node_id] = pinned
        elif str(node.get("type")) == DATA_TYPE:
            data[node_id] = pinned

    permissions: dict[str, dict[str, str]] = {}
    for edge in edges:
        relation = str(edge.get("relation"))
        if relation not in {"SHALL", "SHALL_NOT", "MAY"}:
            continue
        subject, target = str(edge.get("from_id")), str(edge.get("to_id"))
        # Admission refuses conflicting modals; should one reach here regardless,
        # a SHALL_NOT is never overwritten by a later grant.
        if permissions.get(subject, {}).get(target) == "SHALL_NOT":
            continue
        permissions.setdefault(subject, {})[target] = relation

    nodes: dict[str, Node] = {}
    for node_id, raw in by_id.items():
        properties = raw.get("properties") or {}
        kind = properties.get("kind")
        if kind is None:
            continue
        routes: dict[str, str] = {}
        returning: set[str] = set()
        for edge in continuations_of(node_id, edges):
            outcome = str((edge.get("properties") or {})["on"])
            routes[outcome] = str(edge.get("to_id"))
            if str(edge.get("relation")) == RETURNING_RELATION:
                returning.add(outcome)
        capability = next(
            (
                str(edge.get("to_id"))
                for edge in edges
                if str(edge.get("from_id")) == node_id
                and str(edge.get("relation")) == CAPABILITY_RELATION
                and str(edge.get("to_id")) in capabilities
            ),
            None,
        )
        gates: dict[str, Gate] = {}
        for edge in gates_of(node_id, nodes_raw, edges):
            gate_properties = edge.get("properties") or {}
            key = str(gate_properties["key"])
            gates[key] = Gate(
                data=str(edge.get("to_id")),
                requires=str(gate_properties.get("requires")),
                type=(
                    str(gate_properties["type"]) if "type" in gate_properties else None
                ),
            )
        nodes[node_id] = Node(
            id=node_id,
            type=str(raw.get("type")),
            kind=str(kind),
            operation=(
                str(properties["operation"]) if "operation" in properties else None
            ),
            outcomes=tuple(properties.get("outcomes") or ()),
            bound=properties.get("bound")
            if type(properties.get("bound")) is int
            else None,
            routes=dict(routes),
            returning=frozenset(returning),
            capability=capability,
            gates=dict(gates),
            action=actions.get(node_id),
        )

    reachable = {entry}
    frontier = [entry]
    while frontier:
        current = frontier.pop()
        for target in nodes[current].routes.values():
            if target not in reachable:
                reachable.add(target)
                frontier.append(target)
    unreachable = set(nodes) - reachable
    if unreachable:
        _fail(f"unreachable flow nodes: {sorted(unreachable)}")

    try:
        identity = rail_identity(dict(graph), digest)
    except IdentityError as exc:
        _fail(f"rail {source}: {exc}")

    state_rules = None
    from .json_codec import clone
    from .state import StateError, validate_rules

    try:
        validate_rules(
            initial_state,
            root_properties.get("state_rules"),
            {key for node in nodes.values() for key in node.gates},
        )
    except StateError as exc:
        raise ProgramError(
            str(exc),
            evidence=AdmissionViolation(
                str(exc),
                check=exc.reason,
                relative_path=source.name,
                observed=exc.detail,
            ),
        ) from exc
    state_rules = clone(root_properties["state_rules"])

    return Program(
        step_protocol_version=2 if actions_v2 else 1,
        state_rules=state_rules,
        name=str(graph.get("name", "")),
        source_path=source,
        rail_id=identity.rail_id,
        rail_l1=identity.rail_l1,
        rail_bytes_sha256=identity.rail_bytes_sha256,
        entry=str(entry),
        max_steps=max_steps,
        initial_state=dict(initial_state),
        nodes=nodes,
        capabilities=capabilities,
        permissions=permissions,
        actor=actor,
        data=data,
        gated_keys=frozenset(key for node in nodes.values() for key in node.gates),
    )


def _gated_data_paths(
    graph: Mapping[str, Any], root: Path, *, actions_v2: bool = False
) -> list[Path]:
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    targets = {
        str(edge.get("to_id"))
        for node in nodes
        for edge in gates_of(str(node.get("id")), nodes, edges)
    }
    paths = []
    for node in nodes:
        if str(node.get("id")) in targets and is_pinned(node):
            declared = str(node["properties"]["path"])
            with _program_check(
                "gated_data_path", root / declared, root, actions_v2=actions_v2
            ):
                paths.append(resolve_within(root, declared))
    return paths


# AGENT developer SHALL IMPLEMENT FUNCTION load_program.
def load_program(
    path: Path, install_root: Path, *, actions_v2: bool = False, **compatibility
) -> Program:
    """Admit one graph and compile it, or refuse with every reason it failed.

    CORE, then the composition rules, then the admission rules. A programme cannot be
    compiled while any capability it names is absent or differs from its pin.
    """

    # Immutable stage-1 development definitions contain this former keyword.
    # Accept only its validating spelling; it cannot select another backend or
    # bypass state admission. New callers omit it.
    if compatibility and (
        set(compatibility) != {"candidate_state"}
        or compatibility["candidate_state"] is not True
    ):
        raise TypeError(
            "load_program accepts only the obsolete candidate_state=True spelling"
        )
    path = Path(path)
    if actions_v2:
        with _program_check("rail_read", path, Path(install_root), actions_v2=True):
            source = path.read_bytes()
    else:
        source = path.read_bytes()
    return load_program_bytes(
        source, path, install_root, **({"actions_v2": True} if actions_v2 else {})
    )


# AGENT developer SHALL IMPLEMENT FUNCTION load_program_bytes.
def load_program_bytes(
    source: bytes, path: Path, install_root: Path, *, actions_v2: bool = False
) -> Program:
    """Admit the selected rail buffer against a supplied definition tree."""

    path = Path(path)
    root = Path(install_root)
    with _program_check("rail_size", path, root, actions_v2=actions_v2):
        if len(source) > MAX_GRAPH_BYTES:
            _fail(f"graph exceeds {MAX_GRAPH_BYTES} bytes")
    with _program_check("rail_parse", path, root, actions_v2=actions_v2):
        try:
            graph = parse_rail(source)
        except IdentityError as exc:
            _fail(f"rail {path}: {exc}")

    with _program_check("rail_core_import", path, root, actions_v2=actions_v2):
        try:
            from trugs_tools.validate import validate
        except ImportError as exc:  # pragma: no cover - environment-dependent
            _fail(f"trugs_tools is not importable; CORE validation cannot run: {exc}")
    with _program_check("rail_core", path, root, actions_v2=actions_v2):
        result = validate(graph)
        valid = getattr(result, "valid", None)
        if not isinstance(valid, bool):
            _fail(
                "the installed validator returned no boolean 'valid'; CORE validation "
                "cannot be trusted, so the graph is refused"
            )
        if not valid:
            _fail(f"graph does not satisfy CORE: {getattr(result, 'errors', result)}")

    with _program_check("rail_composition", path, root, actions_v2=actions_v2):
        composition = check_composition(graph)
    with _program_check("rail_admission", path, root, actions_v2=actions_v2):
        violations = composition + check_admission(
            graph, install_root, actions_v2=actions_v2
        )
        if violations:
            raise ProgramError(
                "graph is inadmissible:\n  " + "\n  ".join(violations),
                evidence=next(
                    (v for v in violations if isinstance(v, AdmissionViolation)),
                    AdmissionViolation(
                        str(composition[0]),
                        check="rail_composition",
                        relative_path=path.absolute()
                        .relative_to(root.absolute())
                        .as_posix(),
                        missing_or_unreadable=str(composition[0]),
                    )
                    if composition
                    else None,
                ),
            )
    for data_path in _gated_data_paths(
        graph, Path(install_root), actions_v2=actions_v2
    ):
        with _program_check(
            "gated_data_core_read", data_path, root, actions_v2=actions_v2
        ):
            data_document = loads(
                data_path.read_text(encoding="utf-8"), reject_duplicates=True
            )
        with _program_check("gated_data_core", data_path, root, actions_v2=actions_v2):
            data_result = validate(data_document)
            if getattr(data_result, "valid", None) is not True:
                _fail(
                    f"gated data at {data_path} does not satisfy CORE: "
                    f"{getattr(data_result, 'errors', data_result)}"
                )

    with _program_check("rail_compile", path, root, actions_v2=actions_v2):
        return compile_program(
            graph,
            path.resolve(),
            bytes_sha256(source),
            actions_v2=actions_v2,
            definition_root=root,
        )


# AGENT developer SHALL IMPLEMENT FUNCTION available_routes.
def available_routes(node: Any, state: Mapping[str, Any]) -> set[str]:
    """Return the outcomes this cursor may still take.

    Legacy decision bounds and ordinary v2 return counts withdraw routes.
    Only retained count predicates filter v2 cases before content is observed;
    Discussion uses the prospective pending person count; admission proves paths.
    The rail withdraws options; it never selects one.
    """

    outcomes = set(node.routes)
    if (node.is_decision() or node.action is not None) and node.bound is not None:
        taken = int(state.get("returns", {}).get(node.id, 0))
        if taken >= node.bound:
            outcomes -= set(node.returning)
    if node.action is not None:
        from .gates import evaluate_predicate

        evidence = {"return_counts": dict(state.get("returns", {}))}
        evidence["return_counts"].setdefault(node.id, 0)
        if node.action.discussion:
            from .discussion import prospective

            evidence.update(prospective(node.action, state))

        count_fields = {"return_counts"}
        if node.action.discussion:
            count_fields |= {"completed_rounds", "loop_id"}

        def count_match(predicate):
            # None retains predicates that depend on content not yet observed.
            matched = True
            pending = [predicate]
            while pending:
                rule = pending.pop()
                operator, body = next(iter(rule.items()))
                if operator == "all":
                    pending.extend(body)
                    continue
                if operator == "otherwise":
                    continue
                fields = (
                    [body]
                    if operator == "present"
                    else [body["left"], body["right"]]
                    if operator == "field_equals"
                    else [body["field"]]
                )
                if any(
                    field["source"] != "runner_evidence"
                    or not field["path"]
                    or field["path"][0] not in count_fields
                    for field in fields
                ):
                    matched = None
                    continue  # Content is not yet observed; do not guess it.
                if not evaluate_predicate(
                    rule, {"runner_evidence": evidence}, node.action.definitions
                ):
                    return False
            return matched

        cases = node.action.gate["cases"]
        matches = [
            count_match(case["predicate"])
            for case in cases
            if "otherwise" not in case["predicate"]
        ]
        # The gate selects its default only when every preceding case fails.
        # A known match blocks it even if that case's return edge is spent.
        default_possible = not any(match is True for match in matches)
        outcomes &= {
            case["outcome"]
            for case in cases
            if (
                default_possible
                if "otherwise" in case["predicate"]
                else count_match(case["predicate"]) is not False
            )
        }
    return outcomes


# Retain the stage-1 caller name; every presentation uses the same calculation.
admissible_outcomes = available_routes
