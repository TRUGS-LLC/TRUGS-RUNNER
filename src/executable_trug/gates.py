# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Fixed, pure v2 gate evaluator (Actions §§2–3, 11–12).

Operands are {source, path}; predicates have one operator key: equals uses
{field, constant}, field_equals uses {left, right}, in uses {field, set},
present uses an operand, schema_valid uses {field, schema} (captured VALUE),
all uses a nonempty predicate array, and otherwise is exactly true.
No source code is carried from Candidate-3. No I/O is available here.
"""

from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry

from .json_codec import loads

SOURCES = frozenset(
    {"result", "pre_state", "post_state", "input", "person_input", "runner_evidence"}
)
MISSING = object()


# AGENT developer SHALL DEFINE RECORD gate_error.
class GateError(ValueError):
    def __init__(self, reason, evidence):
        super().__init__(reason)
        self.reason = reason
        self.evidence = evidence


# AGENT developer SHALL DEFINE RECORD gate_selection.
@dataclass(frozen=True)
class GateSelection:
    matched_case: str
    route_outcome: str
    selected_edge: str


# AGENT developer SHALL IMPLEMENT FUNCTION json_equal.
def json_equal(left: Any, right: Any) -> bool:
    """Type-exact JSON equality, with explicit container descent."""
    pending = [(left, right)]
    while pending:
        a, b = pending.pop()
        if type(a) is not type(b):
            return False
        if isinstance(a, dict):
            if a.keys() != b.keys():
                return False
            pending.extend((a[k], b[k]) for k in a)
        elif isinstance(a, list):
            if len(a) != len(b):
                return False
            pending.extend(zip(a, b))
        elif a != b:
            return False
    return True


# AGENT developer SHALL IMPLEMENT FUNCTION resolve_operand.
def resolve_operand(operand, sources):
    value = sources.get(operand["source"], MISSING)
    for part in operand["path"]:
        if isinstance(value, dict) and isinstance(part, str):
            value = value.get(part, MISSING)
        elif isinstance(value, list) and type(part) is int and 0 <= part < len(value):
            value = value[part]
        else:
            return MISSING
    return value


# AGENT developer SHALL IMPLEMENT FUNCTION resolve_captured.
def resolve_captured(operand, definitions):
    """Resolve only captured JSON bytes, never an installation or live path."""
    if set(operand) == {"value"}:
        return operand["value"]
    value = loads(
        definitions[operand["definition"]].decode("utf-8"), reject_duplicates=True
    )
    value = resolve_operand(
        {"source": "definition", "path": operand["path"]}, {"definition": value}
    )
    if value is MISSING:
        raise GateError("gate_evaluation_failed", {"operand": operand, "missing": True})
    return value


# AGENT developer SHALL IMPLEMENT FUNCTION evaluate_predicate.
def evaluate_predicate(predicate, sources, schemas):
    pending = [predicate]
    while pending:
        rule = pending.pop()
        operator, arg = next(iter(rule.items()))
        if operator == "all":
            pending.extend(arg)
            continue
        if operator == "otherwise":
            continue
        operand = arg if operator == "present" else arg.get("field", arg.get("left"))
        value = resolve_operand(operand, sources)
        if operator == "present":
            matched = value is not MISSING
        elif value is MISSING:
            raise GateError(
                "gate_evaluation_failed", {"operand": operand, "missing": True}
            )
        elif operator == "equals":
            matched = json_equal(value, resolve_captured(arg["constant"], schemas))
        elif operator == "field_equals":
            other = resolve_operand(arg["right"], sources)
            if other is MISSING:
                raise GateError(
                    "gate_evaluation_failed", {"operand": arg["right"], "missing": True}
                )
            matched = json_equal(value, other)
        elif operator == "in":
            matched = any(
                json_equal(value, item)
                for item in resolve_captured(arg["set"], schemas)
            )
        elif operator == "schema_valid":
            schema = resolve_captured(arg["schema"], schemas)
            # The empty registry has no retrieval callback. Local fragment refs
            # work; an external reference cannot cause a network/filesystem read.
            matched = Draft202012Validator(schema, registry=Registry()).is_valid(value)
        else:
            raise GateError("gate_evaluation_failed", {"operator": operator})
        if not matched:
            return False
    return True


# AGENT developer SHALL IMPLEMENT FUNCTION evaluate_gate.
def evaluate_gate(action, sources, available_edges, authored_edges):
    """Evaluate an admitted Action from retained operand values only.

    The caller owns content verification/publication and available-route
    calculation. This PR does not mutate the runner or append transitions.
    """
    try:
        from .gate_admission import validate_gate

        # Fail closed even for a manually constructed or mutated Action.
        validate_gate(action)
        if set(sources) - SOURCES:
            raise GateError("gate_evaluation_failed", {"sources": sorted(sources)})
        matches = [
            c
            for c in action.gate["cases"]
            if "otherwise" not in c["predicate"]
            and evaluate_predicate(c["predicate"], sources, action.definitions)
        ]
        if not matches and "otherwise" in action.gate["cases"][-1]["predicate"]:
            matches = [action.gate["cases"][-1]]
        if len(matches) != 1:
            raise GateError(
                "gate_result_invalid",
                {"gate_id": action.gate_id, "matches": [c["id"] for c in matches]},
            )
        case = matches[0]
        if case["edge"] not in available_edges or case["edge"] not in authored_edges:
            raise GateError(
                "gate_result_invalid",
                {
                    "gate_id": action.gate_id,
                    "matches": [case["id"]],
                    "selected_edge": case["edge"],
                    "available_routes": sorted(available_edges),
                    "authored_routes": sorted(authored_edges),
                },
            )
        return GateSelection(case["id"], case["outcome"], case["edge"])
    except GateError:
        raise
    except Exception as exc:
        raise GateError(
            "gate_evaluation_failed",
            {"gate_id": action.gate_id, "diagnostic": type(exc).__name__},
        ) from exc
