# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Ordinary candidate state checks; no record writes or patch replay."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from jsonschema import Draft202012Validator

from .admission import AdmissionError, data_node_ids, resolve_within
from .identity import bytes_sha256
from .json_codec import clone, dumps

if TYPE_CHECKING:
    from pathlib import Path

    from .program import Node, Program

_TYPES = {"null", "boolean", "integer", "number", "string", "array", "object"}
_KEYWORDS = {"type", "enum", "items", "minItems", "maxItems"}


# AGENT developer SHALL DEFINE RECORD state_error.
class StateError(ValueError):
    """Detail content for admission, state_invalid or state_result_invalid."""

    def __init__(self, reason, key, location, value, diagnostic):
        super().__init__(diagnostic)
        self.reason = reason
        self.detail = {
            "key": key,
            "schema_location": location,
            "failing_value": value,
            "diagnostics": [diagnostic],
        }


def _fail(reason, key, location, value, diagnostic):
    raise StateError(reason, key, location, value, diagnostic)


# AGENT developer SHALL VALIDATE RECORD schema.
def validate_schema(schema: Any, key: str) -> None:
    """Check the exact local dialect without recursive schema traversal."""
    stack = [(schema, ["state_rules", key, "schema"])]
    while stack:
        current, location = stack.pop()

        def bad(message, location=location, current=current):
            _fail("state_rules_invalid", key, location, current, message)

        if not isinstance(current, dict) or set(current) - _KEYWORDS:
            bad("schema must contain only the state dialect keywords")
        types = current.get("type")
        if isinstance(types, str):
            types = [types]
        if (
            not isinstance(types, list)
            or not types
            or any(not isinstance(t, str) or t not in _TYPES for t in types)
            or len(set(types)) != len(types)
        ):
            bad("type must name distinct JSON types")
        if (
            set(current) & {"items", "minItems", "maxItems"}
            and current["type"] != "array"
        ):
            bad("array keywords require type array")
        for bound in ("minItems", "maxItems"):
            if bound in current and (
                type(current[bound]) is not int or current[bound] < 0
            ):
                bad("array bounds must be nonnegative integers")
        if current.get("minItems", 0) > current.get("maxItems", float("inf")):
            bad("array bounds are incompatible")
        if "enum" in current:
            enum = current["enum"]
            if (
                not isinstance(enum, list)
                or not enum
                or any(type(v) not in (type(None), bool, int, float, str) for v in enum)
            ):
                bad("enum must be a nonempty array of JSON scalars")
            try:
                dumps(enum)
            except (ValueError, TypeError, OverflowError) as exc:
                bad(str(exc))
        if "items" in current:
            stack.append((current["items"], location + ["items"]))


# AGENT developer SHALL VALIDATE DATA value SUBJECT_TO RECORD schema.
def validate_value(value: Any, schema: dict, key: str, reason: str) -> None:
    """Use Draft 2020-12 locally, with explicit descent through array items."""
    try:
        dumps(value)
    except (ValueError, TypeError, OverflowError) as exc:
        _fail(reason, key, ["state_rules", key, "schema"], value, str(exc))
    stack = [(value, schema, ["state_rules", key, "schema"])]
    while stack:
        current, rule, location = stack.pop()
        local = {k: v for k, v in rule.items() if k != "items"}
        validator = Draft202012Validator(local)
        try:
            error = next(validator.iter_errors(current), None)
        except (RecursionError, ValueError, OverflowError):
            # Error construction in jsonschema reprs the value recursively (or
            # converts huge integers using Python's decimal limit). Local rules
            # cannot inspect object members or array items, and enum is scalar,
            # so a shallow container preserves every local check exactly.
            if isinstance(current, dict):
                local_value = {}
            elif isinstance(current, list):
                local_value = [None] * len(current)
            else:
                _fail(
                    reason,
                    key,
                    location,
                    current,
                    "local schema rejection could not format the value",
                )
            error = next(validator.iter_errors(local_value), None)
        if error is not None:
            # Avoid jsonschema's recursive repr of a deeply nested failing value.
            _fail(
                reason,
                key,
                location + list(error.schema_path),
                current,
                f"value fails {error.validator}",
            )
        if "items" in rule and isinstance(current, list):
            stack.extend(
                (item, rule["items"], location + ["items"]) for item in current
            )


# AGENT developer SHALL VALIDATE RECORD state_rules.
def validate_rules(initial: Any, rules: Any, gated_keys=()) -> None:
    """Admit exact keys, syntax, initial values and gate-compatible rules."""
    if (
        not isinstance(initial, dict)
        or not isinstance(rules, dict)
        or set(initial) != set(rules)
    ):
        _fail(
            "state_rules_invalid",
            None,
            ["state_rules"],
            rules,
            "state and state_rules must be objects with identical keys",
        )
    for key, rule in rules.items():
        if (
            not isinstance(key, str)
            or not isinstance(rule, dict)
            or set(rule) != {"schema", "merge"}
        ):
            _fail(
                "state_rules_invalid",
                key,
                ["state_rules", key],
                rule,
                "each rule requires exactly schema and merge",
            )
        validate_schema(rule["schema"], key)
        merge = rule["merge"]
        if merge not in ("replace", "append") or (
            merge == "append" and rule["schema"]["type"] != "array"
        ):
            _fail(
                "state_rules_invalid",
                key,
                ["state_rules", key, "merge"],
                merge,
                "merge must be replace or array append",
            )
        gate_type = rule["schema"]["type"]
        string_schema = gate_type == "string" or (
            isinstance(gate_type, list)
            and "string" in gate_type
            and set(gate_type) <= {"string", "null"}
        )
        if key in gated_keys and (merge != "replace" or not string_schema):
            _fail(
                "state_rules_invalid",
                key,
                ["state_rules", key],
                rule,
                "gated keys require replace and string or nullable-string schema",
            )
        validate_value(initial[key], rule["schema"], key, "state_rules_invalid")


# AGENT developer SHALL VALIDATE RECORD state.
def validate_state(program: Program, current: Any) -> None:
    """Reject a well-formed but invalid recorded state before doing work."""
    rules = program.state_rules
    if rules is None:
        _fail(
            "state_invalid",
            None,
            ["state_rules"],
            None,
            "candidate state rules were not admitted",
        )
    if not isinstance(current, dict) or set(current) != set(rules):
        _fail(
            "state_invalid",
            None,
            ["state"],
            current,
            "recorded state keys differ from declarations",
        )
    for key, rule in rules.items():
        validate_value(current[key], rule["schema"], key, "state_invalid")


# AGENT developer SHALL IMPLEMENT FUNCTION merge_state.
def merge_state(
    program: Program, node: Node, current: Any, returned: Any, definition_root: Path
) -> dict:
    """Build a complete independent candidate, retaining the prior state on error.

    Errors provide detail-content values; the later runner owns content references,
    intent resolution and durable refusal publication. Gate bytes are freshly read
    and checked together on every call from the caller's verified snapshot tree.
    """
    validate_state(program, current)
    reason = "state_result_invalid"
    if not isinstance(returned, dict):
        _fail(reason, None, ["response"], returned, "response must be an object")
    patch = returned.get("state", {})
    if not isinstance(patch, dict):
        _fail(reason, None, ["response", "state"], patch, "patch must be an object")
    candidate = clone(current)
    for key, proposed in patch.items():
        location = ["state_rules", key, "schema"]
        if key not in program.state_rules:
            _fail(reason, key, location, proposed, "undeclared state key")
        if key in program.gated_keys and key not in node.gates:
            _fail(reason, key, location, proposed, "writer has no gate for this key")
        rule = program.state_rules[key]
        # Append operands check items and type; result alone checks array bounds.
        operand_schema = {
            k: v
            for k, v in rule["schema"].items()
            if rule["merge"] != "append" or k not in ("minItems", "maxItems")
        }
        validate_value(proposed, operand_schema, key, reason)
        if key in node.gates:
            gate = node.gates[key]
            pinned = program.data[gate.data]
            try:
                raw = resolve_within(definition_root, pinned.path).read_bytes()
                if bytes_sha256(raw) != pinned.digest:
                    raise AdmissionError("captured gate bytes differ from their pin")
                choices = data_node_ids(raw, gate.requires, gate.type)
            except (
                OSError,
                AdmissionError,
                ValueError,
                TypeError,
                OverflowError,
            ) as exc:
                _fail(reason, key, location, proposed, f"gate {gate.data}: {exc}")
            if not isinstance(proposed, str) or proposed not in choices:
                _fail(
                    reason,
                    key,
                    location,
                    proposed,
                    f"gate {gate.data} rejects proposed id",
                )
        candidate[key] = (
            candidate[key] + clone(proposed)
            if rule["merge"] == "append"
            else clone(proposed)
        )
    for key, rule in program.state_rules.items():
        validate_value(candidate[key], rule["schema"], key, reason)
    return candidate
