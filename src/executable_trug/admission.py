# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Admission rules for an executable TRUG.

These are the rules of clauses 3 and 5 of the control-surface specification: a
capability must be declared as a node, installed, and pinned by content identity
before a run starts; and every node must declare its complete outcome alphabet,
covered exactly by its authored continuations.

A continuation is a `ROUTES` edge, or a `RETURNS_TO` edge where it returns to an
earlier node. Both carry the outcome they follow in `properties.on`. A node with a
returning continuation must declare the bound the rail enforces, because a bound
entrusted to the actor it bounds is not a bound.

A `DATA` node that declares a path is pinned data — typically a second TRUG — and is
declared, installed and pinned exactly as a capability is, but never executed. A
`SUBJECT_TO` edge from an observation node to pinned data, carrying a state key in
`properties.key`, is a gate. It declares what an admissible choice is: a node of the
pinned data carrying the property named in `properties.requires`, and, where
`properties.type` is given, of that node type. A value the node's capability proposes
for the key must be the id of such a node, or the rail refuses it.

Modal edges must not conflict: one actor carries at most one of `SHALL`, `SHALL_NOT`
and `MAY` toward any one target, so no edge order can turn a refusal into a grant.

Every pinned path is relative and resolves inside the install root. An absolute path,
or one that escapes the root through `..` or a symbolic link, is refused.
"""

from __future__ import annotations

import hashlib
import re
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .json_codec import loads

CAPABILITY_TYPE = "ENDPOINT"
DATA_TYPE = "DATA"
GATE_RELATION = "SUBJECT_TO"
GATE_PROPERTIES = frozenset({"key", "requires", "type"})
CONTINUATION_RELATIONS = ("ROUTES", "RETURNS_TO")
RETURNING_RELATION = "RETURNS_TO"
CAPABILITY_RELATION = "TO"
MODAL_RELATIONS = frozenset({"SHALL", "SHALL_NOT", "MAY"})

KIND_OBSERVATION = "observation"
KIND_DECISION = "decision"
KIND_TERMINAL = "terminal"
KINDS = frozenset({KIND_OBSERVATION, KIND_DECISION, KIND_TERMINAL})

DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
READ_LIMIT = 1 << 22


V2_CITATIONS = (
    "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§2,5,8",
    "SPEC/SPEC-261003-snapshot-identity-pinning.md §§2–5",
)


# AGENT developer SHALL DEFINE RECORD admission_error.
class AdmissionError(Exception):
    """A capability could not be resolved on the host."""

    def __init__(self, message: str, *, evidence: AdmissionViolation | None = None):
        super().__init__(message)
        self.evidence = evidence


# AGENT developer SHALL DEFINE RECORD admission_violation.
class AdmissionViolation(str):
    """A string-compatible diagnostic retaining the failed member check."""

    def __new__(
        cls,
        message: str,
        *,
        check: str,
        relative_path: str,
        expected: Any = None,
        observed: Any = None,
        missing_or_unreadable: str | None = None,
        citations: tuple[str, ...] = (),
    ):
        value = super().__new__(cls, message)
        value.citations = citations
        value.check = check
        value.relative_path = relative_path
        value.expected = expected
        value.observed = observed
        value.missing_or_unreadable = missing_or_unreadable
        return value


# AGENT developer SHALL IMPLEMENT FUNCTION file_digest.
def file_digest(path: Path) -> str:
    """Return the pinned content identity of one installed capability."""

    data = Path(path).read_bytes()
    if len(data) > READ_LIMIT:
        raise AdmissionError(f"capability at {path} exceeds the read limit")
    return "sha256:" + hashlib.sha256(data).hexdigest()


# AGENT developer SHALL IMPLEMENT FUNCTION is_pinned.
def is_pinned(node: Mapping[str, Any]) -> bool:
    """Report whether a node is pinned by content: a capability, or data with a path."""

    node_type = str(node.get("type"))
    if node_type == CAPABILITY_TYPE:
        return True
    return node_type == DATA_TYPE and "path" in (node.get("properties") or {})


def _noun(node: Mapping[str, Any]) -> str:
    return "data" if str(node.get("type")) == DATA_TYPE else "capability"


# AGENT developer SHALL IMPLEMENT FUNCTION canonical_relative_path.
def canonical_relative_path(path: str) -> str:
    """Require the exact relative POSIX spelling used by snapshot manifests."""

    if (
        not isinstance(path, str)
        or not path
        or "\\" in path
        or "\x00" in path
        or any(part in {"", ".", ".."} for part in path.split("/"))
    ):
        raise AdmissionError(f"path {path!r} is not a canonical relative POSIX path")
    return path


# AGENT developer SHALL IMPLEMENT FUNCTION resolve_within.
def resolve_within(root: Path, path: str) -> Path:
    """Resolve one declared path inside the install root, or raise AdmissionError.

    The path must be relative. After symbolic links are resolved it must still lie
    inside the resolved root, so neither `..` nor a link can carry it out.
    """

    if Path(path).is_absolute():
        raise AdmissionError(f"path {path!r} is absolute; it must be relative")
    base = Path(root).resolve()
    resolved = (base / path).resolve()
    if not resolved.is_relative_to(base):
        raise AdmissionError(f"path {path!r} resolves outside the install root {base}")
    return resolved


# AGENT developer SHALL VALIDATE ALL ENDPOINT.
def check_capability_declarations(
    nodes: Sequence[Mapping[str, Any]],
) -> tuple[str, ...]:
    """Report every pinned node that does not declare a relative path and a digest."""

    violations: list[str] = []
    for node in nodes:
        if not is_pinned(node):
            continue
        properties = node.get("properties") or {}
        node_id = node.get("id")
        path = properties.get("path")
        digest = properties.get("digest")
        if not isinstance(path, str) or not path:
            violations.append(f"{_noun(node)} {node_id!r} declares no path")
        elif Path(path).is_absolute():
            violations.append(f"{_noun(node)} {node_id!r} declares an absolute path")
        if not isinstance(digest, str) or not DIGEST_RE.match(digest):
            violations.append(
                f"{_noun(node)} {node_id!r} declares no sha256 digest of the form "
                f"'sha256:<64 hex>'"
            )
    return tuple(violations)


# AGENT developer SHALL VALIDATE ALL ENDPOINT SUBJECT_TO INTERFACE install.
def verify_installed_capabilities(
    nodes: Sequence[Mapping[str, Any]], root: Path
) -> tuple[str, ...]:
    """Report every pinned node that is absent, uncontained, or not what it pins.

    Presence, containment and identity are checked before a run starts, so a missing,
    escaping or substituted capability or data file fails at admission rather than
    part way through a run.
    """

    violations: list[str] = []
    root = Path(root)
    for node in nodes:
        if not is_pinned(node):
            continue
        properties = node.get("properties") or {}
        node_id = node.get("id")
        path = properties.get("path")
        declared = properties.get("digest")
        if not isinstance(path, str) or not isinstance(declared, str):
            continue
        check = "dependency_path"
        try:
            resolved = resolve_within(root, path)
            check = "dependency_type"
            if not stat.S_ISREG(resolved.stat().st_mode):
                violations.append(
                    AdmissionViolation(
                        f"{_noun(node)} {node_id!r} is not installed at {resolved}",
                        check=check,
                        relative_path=path,
                        expected="regular_file",
                        missing_or_unreadable="not a regular file",
                    )
                )
                continue
            check = "dependency_read"
            actual = file_digest(resolved)
        except (OSError, AdmissionError) as exc:
            status = "unreadable"
            if check == "dependency_path":
                status = "not contained"
            elif check == "dependency_type":
                status = f"not installed at {resolved}"
            violations.append(
                AdmissionViolation(
                    f"{_noun(node)} {node_id!r} is {status}: {exc}",
                    check=check,
                    relative_path=path,
                    missing_or_unreadable=str(exc),
                )
            )
            continue
        if actual != declared:
            violations.append(
                AdmissionViolation(
                    f"{_noun(node)} {node_id!r} at {resolved} is {actual}, "
                    f"but the graph pins {declared}",
                    check="dependency_pin",
                    relative_path=path,
                    expected=declared,
                    observed=actual,
                )
            )
    return tuple(violations)


# AGENT developer SHALL IMPLEMENT FUNCTION continuations_of.
def continuations_of(
    node_id: str, edges: Sequence[Mapping[str, Any]]
) -> tuple[Mapping[str, Any], ...]:
    """Return every authored continuation leaving one node."""

    return tuple(
        edge
        for edge in edges
        if str(edge.get("from_id")) == node_id
        and str(edge.get("relation")) in CONTINUATION_RELATIONS
    )


# AGENT developer SHALL IMPLEMENT FUNCTION flow_node_ids.
def flow_node_ids(edges: Sequence[Mapping[str, Any]]) -> frozenset[str]:
    """Return the id of every node standing at either end of a continuation.

    Actors, contracts and capabilities are declared in the graph but do not carry
    the cursor. Only nodes the cursor can occupy are flow nodes.
    """

    ends: set[str] = set()
    for edge in edges:
        if str(edge.get("relation")) in CONTINUATION_RELATIONS:
            ends.add(str(edge.get("from_id")))
            ends.add(str(edge.get("to_id")))
    return frozenset(ends)


# AGENT developer SHALL VALIDATE ALL RECORD kind.
def check_node_kinds(
    nodes: Sequence[Mapping[str, Any]], edges: Sequence[Mapping[str, Any]]
) -> tuple[str, ...]:
    """Report every flow node that does not declare one of the three node kinds."""

    flow = flow_node_ids(edges)
    return tuple(
        f"node {node.get('id')!r}: kind "
        f"{(node.get('properties') or {}).get('kind')!r} is not one of "
        f"{sorted(KINDS)}"
        for node in nodes
        if str(node.get("id")) in flow
        and (node.get("properties") or {}).get("kind") not in KINDS
    )


# AGENT developer SHALL VALIDATE ALL RECORD outcome.
def check_outcome_coverage(
    nodes: Sequence[Mapping[str, Any]], edges: Sequence[Mapping[str, Any]]
) -> tuple[str, ...]:
    """Report every node whose continuations do not exactly cover its alphabet.

    A terminal declares no outcome and authors no continuation. Every other node
    declares a complete alphabet, and each outcome in it is followed by exactly one
    authored continuation.
    """

    violations: list[str] = []
    flow = flow_node_ids(edges)
    for node in nodes:
        properties = node.get("properties") or {}
        node_id = str(node.get("id"))
        if node_id not in flow:
            continue
        kind = properties.get("kind")
        declared = properties.get("outcomes")
        authored = continuations_of(node_id, edges)
        routed: list[str] = []
        for edge in authored:
            outcome = (edge.get("properties") or {}).get("on")
            if not isinstance(outcome, str) or not outcome:
                violations.append(
                    f"node {node_id!r}: continuation to {edge.get('to_id')!r} "
                    f"declares no outcome in properties.on"
                )
                continue
            routed.append(outcome)

        if kind == KIND_TERMINAL:
            if declared:
                violations.append(f"terminal {node_id!r} declares outcomes")
            if authored:
                violations.append(f"terminal {node_id!r} authors a continuation")
            continue

        if not isinstance(declared, list) or not declared:
            violations.append(f"node {node_id!r} declares no outcome alphabet")
            continue
        if len(set(declared)) != len(declared):
            violations.append(f"node {node_id!r} repeats an outcome in its alphabet")
        if len(set(routed)) != len(routed):
            violations.append(f"node {node_id!r} routes an outcome more than once")

        unrouted = set(declared) - set(routed)
        unauthored = set(routed) - set(declared)
        if unrouted:
            violations.append(
                f"node {node_id!r} declares {sorted(unrouted)} with no continuation"
            )
        if unauthored:
            violations.append(
                f"node {node_id!r} routes {sorted(unauthored)}, which it cannot produce"
            )
    return tuple(violations)


# AGENT developer SHALL VALIDATE ALL RECORD bound.
def check_bounded_returns(
    nodes: Sequence[Mapping[str, Any]], edges: Sequence[Mapping[str, Any]]
) -> tuple[str, ...]:
    """Report every decision node that returns to an earlier node without a bound.

    A decision node's returning continuation is selected by an actor, so nothing in
    the programme's own state limits how often it is taken; the graph must declare
    the bound. An observation node's returning continuation is the programme's own
    loop, bounded by the state it advances and by the programme step budget.
    """

    violations: list[str] = []
    for node in nodes:
        node_id = str(node.get("id"))
        properties = node.get("properties") or {}
        if properties.get("kind") != KIND_DECISION:
            continue
        returning = [
            edge
            for edge in continuations_of(node_id, edges)
            if str(edge.get("relation")) == RETURNING_RELATION
        ]
        if not returning:
            continue
        bound = properties.get("bound")
        if type(bound) is not int or bound < 1:
            violations.append(
                f"decision node {node_id!r} returns to an earlier node but "
                f"declares no positive integer bound"
            )
    return tuple(violations)


# AGENT developer SHALL IMPLEMENT FUNCTION is_gate.
def is_gate(edge: Mapping[str, Any], types: Mapping[str, str]) -> bool:
    """Report whether an edge is a gate, well formed or not.

    A gate is a `SUBJECT_TO` edge that ends at a `DATA` node or carries any gate
    property. Recognising it by either sign, rather than by a well-formed key, is
    what lets admission refuse a malformed gate instead of silently ignoring it.
    """

    if str(edge.get("relation")) != GATE_RELATION:
        return False
    if types.get(str(edge.get("to_id"))) == DATA_TYPE:
        return True
    properties = edge.get("properties")
    return isinstance(properties, Mapping) and bool(GATE_PROPERTIES & set(properties))


# AGENT developer SHALL IMPLEMENT FUNCTION gates_of.
def gates_of(
    node_id: str,
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]],
) -> tuple[Mapping[str, Any], ...]:
    """Return every gate leaving one node."""

    types = {str(node.get("id")): str(node.get("type")) for node in nodes}
    return tuple(
        edge
        for edge in edges
        if str(edge.get("from_id")) == node_id and is_gate(edge, types)
    )


# AGENT developer SHALL IMPLEMENT FUNCTION root_state.
def root_state(nodes: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """Return the initial state the root declares, or None when there is none."""

    for node in nodes:
        properties = node.get("properties") or {}
        if node.get("parent_id") is None and "entry" in properties:
            state = properties.get("state")
            return state if isinstance(state, Mapping) else None
    return None


# AGENT developer SHALL VALIDATE ALL RECORD modal.
def check_modal_conflicts(edges: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """Report every actor and target joined by more than one distinct modal.

    Were two allowed, which one governed would depend on edge order. A graph that
    both forbids and permits the same invocation is refused rather than resolved.
    """

    seen: dict[tuple[str, str], set[str]] = {}
    for edge in edges:
        relation = str(edge.get("relation"))
        if relation in MODAL_RELATIONS:
            pair = (str(edge.get("from_id")), str(edge.get("to_id")))
            seen.setdefault(pair, set()).add(relation)
    return tuple(
        f"actor {actor!r} carries conflicting modals {sorted(relations)} "
        f"toward {target!r}"
        for (actor, target), relations in sorted(seen.items())
        if len(relations) > 1
    )


# AGENT developer SHALL IMPLEMENT FUNCTION data_node_ids.
def data_node_ids(
    data: bytes, requires: str | None = None, node_type: str | None = None
) -> frozenset[str]:
    """Return the admissible node ids of one pinned data TRUG, or raise AdmissionError.

    With `requires`, only nodes whose properties carry that name with a non-null
    value are admissible; with `node_type`, only nodes of that type.
    """

    try:
        document = loads(data.decode("utf-8"), reject_duplicates=True)
    except (UnicodeDecodeError, ValueError) as exc:
        raise AdmissionError(f"data is not UTF-8 JSON: {exc}") from exc
    nodes = document.get("nodes") if isinstance(document, dict) else None
    if not isinstance(nodes, list) or not all(
        isinstance(node, dict) and isinstance(node.get("id"), str) for node in nodes
    ):
        raise AdmissionError("data is not a TRUG: it has no list of nodes with ids")
    return frozenset(
        node["id"]
        for node in nodes
        if (node_type is None or node.get("type") == node_type)
        and (
            requires is None
            or (
                isinstance(node.get("properties"), dict)
                and node["properties"].get(requires) is not None
            )
        )
    )


# AGENT developer SHALL VALIDATE ALL RECORD gate.
def check_gates(
    nodes: Sequence[Mapping[str, Any]], edges: Sequence[Mapping[str, Any]]
) -> tuple[str, ...]:
    """Report every gate that is not complete and well formed, and every other edge
    that ends at DATA.

    A gate constrains a value an observation node's capability proposes. It leaves
    an observation node; carries exactly the properties `key` (a state key the root
    declares), `requires` (the property an admissible node carries) and optionally
    `type` (its node type), each a non-empty string; ends at a DATA node pinned by
    path and digest; and is the only gate its node carries for that key. Any edge
    ending at a DATA node that is not such a gate is refused rather than ignored, so
    a malformed gate fails closed.
    """

    by_id = {str(node.get("id")): node for node in nodes}
    types = {node_id: str(node.get("type")) for node_id, node in by_id.items()}
    state = root_state(nodes)
    seen: set[tuple[str, str]] = set()
    violations: list[str] = []
    for edge in edges:
        source, target = str(edge.get("from_id")), str(edge.get("to_id"))
        relation = str(edge.get("relation"))
        if types.get(target) == DATA_TYPE and relation != GATE_RELATION:
            violations.append(
                f"edge {source!r}->{target!r} ({relation}) ends at DATA but is not "
                f"a gate; the rail would ignore it"
            )
            continue
        if not is_gate(edge, types):
            continue
        where = f"gate {source!r}->{target!r}"
        properties = edge.get("properties")
        if not isinstance(properties, Mapping):
            violations.append(f"{where} carries no properties")
            continue
        unknown = set(properties) - GATE_PROPERTIES
        if unknown:
            violations.append(
                f"{where} carries {sorted(unknown)}, which a gate does not read; "
                f"a gate carries only {sorted(GATE_PROPERTIES)}"
            )
        key = properties.get("key")
        if not isinstance(key, str) or not key:
            violations.append(f"{where} names no state key in properties.key")
        elif state is not None and key not in state:
            violations.append(f"{where} gates {key!r}, which the root does not declare")
        elif (source, key) in seen:
            violations.append(f"{where} gates {key!r} a second time from {source!r}")
        else:
            seen.add((source, key))
        requires = properties.get("requires")
        if not isinstance(requires, str) or not requires:
            violations.append(
                f"{where} declares no required property in properties.requires"
            )
        if "type" in properties and (
            not isinstance(properties["type"], str) or not properties["type"]
        ):
            violations.append(f"{where} declares an empty properties.type")
        kind = (by_id.get(source, {}).get("properties") or {}).get("kind")
        if kind != KIND_OBSERVATION:
            violations.append(f"{where} does not leave an observation node")
        if target not in by_id or not (
            types[target] == DATA_TYPE and is_pinned(by_id[target])
        ):
            violations.append(f"{where} does not end at pinned DATA")
    return tuple(violations)


# AGENT developer SHALL VALIDATE ALL DATA SUBJECT_TO INTERFACE gate.
def verify_gate_data(
    nodes: Sequence[Mapping[str, Any]], edges: Sequence[Mapping[str, Any]], root: Path
) -> tuple[str, ...]:
    """Report every gate whose data is not a readable TRUG with an admissible node."""

    by_id = {str(node.get("id")): node for node in nodes}
    state = root_state(nodes) or {}
    violations: list[str] = []
    for node in nodes:
        for edge in gates_of(str(node.get("id")), nodes, edges):
            data_id = str(edge.get("to_id"))
            target = by_id.get(data_id)
            if target is None or not is_pinned(target):
                continue
            path = (target.get("properties") or {}).get("path")
            if not isinstance(path, str):
                continue
            properties = edge.get("properties")
            if not isinstance(properties, Mapping):
                continue
            check = "gate_data_path"
            try:
                resolved = resolve_within(root, path)
                check = "gate_data_read"
                data = resolved.read_bytes()
                check = "gate_data_parse"
                admissible = data_node_ids(
                    data,
                    properties.get("requires"),
                    properties.get("type"),
                )
            except (
                OSError,
                AdmissionError,
                ValueError,
                TypeError,
                KeyError,
                RecursionError,
                OverflowError,
            ) as exc:
                violations.append(
                    AdmissionViolation(
                        f"data {data_id!r} cannot gate a choice: {exc}",
                        check=check,
                        relative_path=path,
                        missing_or_unreadable=str(exc),
                    )
                )
                continue
            if not admissible:
                violations.append(
                    AdmissionViolation(
                        f"data {data_id!r} holds no node the gate from "
                        f"{node.get('id')!r} admits",
                        check="gate_data_choices",
                        relative_path=path,
                        expected="at least one admissible node",
                        observed=[],
                    )
                )
            initial = state.get(properties.get("key"))
            if initial is not None and initial not in admissible:
                violations.append(
                    AdmissionViolation(
                        f"the root starts {properties.get('key')!r} at {initial!r}, which "
                        f"the gate from {node.get('id')!r} does not admit",
                        check="gate_initial_choice",
                        relative_path=path,
                        expected=sorted(admissible),
                        observed=initial,
                    )
                )
    return tuple(violations)


# AGENT developer SHALL IMPLEMENT FUNCTION check_stage_support.
def check_stage_support(
    graph: Mapping[str, Any], *, actions_v2: bool = False
) -> tuple[str, ...]:
    """Refuse declarations whose semantics require a later owner-ordered stage.

    Presence matters even for safe_to_repeat:false: stage 1 cannot implement
    the declaration's operator resolution contract. Ordinary v1 operation and
    outcome properties retain their existing meaning.
    """
    violations = []
    unsupported = {
        "runner_operation",
        "safe_to_repeat",
        "action_kind",
        "gate_id",
        "command_surface",
        "completion",
        "rail_format_version",
    }
    if actions_v2:
        unsupported -= {"action_kind", "gate_id", "command_surface", "safe_to_repeat"}
    declarations = [(".", graph)] + [
        (f"nodes/{node.get('id')}/properties", node.get("properties") or {})
        for node in graph.get("nodes") or []
    ]
    for location, properties in declarations:
        if (
            actions_v2
            and "action_kind" in properties
            and (
                not isinstance(properties["action_kind"], str)
                or properties["action_kind"]
                not in {"tool", "program", "model", "person"}
            )
        ):
            violations.append(
                AdmissionViolation(
                    f"unsupported-feature: unsupported action kind at {location}",
                    check="unsupported_feature",
                    relative_path=f"{location}/action_kind",
                    expected="tool, program, model or person",
                    observed=properties["action_kind"],
                    citations=(
                        "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §2",
                        "Only tool, program, model and person actions are supported",
                    ),
                )
            )
        if (
            actions_v2
            and "safe_to_repeat" in properties
            and (
                type(properties["safe_to_repeat"]) is not bool
                or properties.get("action_kind") not in {"tool", "program"}
            )
        ):
            violations.append(
                AdmissionViolation(
                    "safe_to_repeat requires a Boolean on an ordinary action",
                    check="safe_to_repeat",
                    relative_path=f"{location}/safe_to_repeat",
                    expected="Boolean on tool or program",
                    observed=properties["safe_to_repeat"],
                    citations=("SPEC/SPEC-261003-state-children-journal.md §6",),
                )
            )
        for field in sorted(unsupported & properties.keys()):
            violations.append(
                AdmissionViolation(
                    f"unsupported-feature: selected protocol does not implement {field!r} at {location}",
                    check="unsupported_feature",
                    relative_path=f"{location}/{field}",
                    expected=(
                        "step protocol 2 without later-stage declarations"
                        if actions_v2
                        else "ordinary step protocol 1 without later-stage declarations"
                    ),
                    citations=(
                        "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§2,9,12",
                        "Only tool, program, model and person actions are supported",
                    ),
                    observed={"feature": field, "value": properties[field]},
                )
            )
        if "step_protocol_version" in properties and properties[
            "step_protocol_version"
        ] != (2 if actions_v2 else 1):
            violations.append(
                AdmissionViolation(
                    "unsupported-feature: selected step protocol required",
                    check="unsupported_feature",
                    relative_path=f"{location}/step_protocol_version",
                    expected=2 if actions_v2 else 1,
                    citations=(
                        "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§9,12",
                    ),
                    observed=properties["step_protocol_version"],
                )
            )
    return tuple(violations)


# AGENT developer SHALL VALIDATE RECORD graph SUBJECT_TO INTERFACE admission.
def check_admission(
    graph: Mapping[str, Any], root: Path | None = None, *, actions_v2: bool = False
) -> tuple[str, ...]:
    """Run every admission check over one graph and report all violations.

    When no install root is given, capability presence and identity are not
    checked; declaration, kinds, alphabets and bounds still are.
    """

    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    violations = (
        check_stage_support(graph, actions_v2=actions_v2)
        + check_capability_declarations(nodes)
        + check_node_kinds(nodes, edges)
        + (() if actions_v2 else check_outcome_coverage(nodes, edges))
        + (() if actions_v2 else check_bounded_returns(nodes, edges))
        + check_gates(nodes, edges)
        + check_modal_conflicts(edges)
    )
    if actions_v2:
        from .actions import compile_actions

        try:
            actions = compile_actions(graph)
            from .model_admission import validate_model_admission

            validate_model_admission(graph, actions, require_definitions=False)
        except AdmissionError as exc:
            violations += (exc.evidence or str(exc),)
    from .state import StateError, validate_rules

    properties = next(
        (
            n.get("properties") or {}
            for n in nodes
            if n.get("parent_id") is None and "entry" in (n.get("properties") or {})
        ),
        {},
    )
    gated = {
        e.get("properties", {}).get("key")
        for n in nodes
        for e in gates_of(str(n.get("id")), nodes, edges)
        if isinstance(e.get("properties"), Mapping)
    }
    try:
        validate_rules(properties.get("state"), properties.get("state_rules"), gated)
    except StateError as exc:
        violations += (
            AdmissionViolation(
                str(exc),
                check=exc.reason,
                relative_path="state_rules",
                observed=exc.detail,
            ),
        )
    if root is not None:
        installed = verify_installed_capabilities(nodes, root)
        violations += installed
        if not installed:
            violations += verify_gate_data(nodes, edges, root)
            if actions_v2 and not violations:
                try:
                    actions = compile_actions(graph, root)
                    validate_model_admission(graph, actions)
                except AdmissionError as exc:
                    violations += (exc.evidence or str(exc),)
    if actions_v2:
        # Legacy checks also admit v2 pinned definitions. Cite their v2 contract
        # without changing v1 diagnostics or overwriting a staged authority cite.
        violations = tuple(
            violation
            if isinstance(violation, AdmissionViolation)
            else AdmissionViolation(
                str(violation),
                check="rail_admission",
                relative_path=".",
                missing_or_unreadable=str(violation),
            )
            for violation in violations
        )
        for violation in violations:
            if isinstance(violation, AdmissionViolation) and not violation.citations:
                violation.citations = (
                    "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§2,5,8",
                    "SPEC/SPEC-261003-snapshot-identity-pinning.md §§2–5",
                )
    return violations
