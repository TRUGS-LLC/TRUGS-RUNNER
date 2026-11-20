# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Closed predicate admission and conservative finite disjointness.

Original developer: Arek Starr LLC.
Adaptation: retain pairwise finite overlap/exclusivity checking; replace Boolean
state enumeration with typed JSON finite domains and conjunction intersections.
Only a shared operand's empty domain intersection proves disjointness. Unknown
relations (field comparisons, presence, arbitrary schemas) never prove it.
"""

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from .admission import AdmissionError, AdmissionViolation
from .gates import MISSING, SOURCES, json_equal, resolve_captured, resolve_operand
from .json_codec import dumps


# AGENT developer SHALL IMPLEMENT FUNCTION refuse_gate.
def refuse_gate(location, expected, observed):
    raise AdmissionError(
        "invalid v2 gate at " + location,
        evidence=AdmissionViolation(
            "invalid v2 gate",
            check="gate_definition_invalid",
            relative_path=location,
            expected=expected,
            observed=observed,
            citations=(
                "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§2–3,11–12",
            ),
        ),
    )


def _rules(predicate):
    pending = [predicate]
    while pending:
        rule = pending.pop()
        if (
            isinstance(rule, dict)
            and set(rule) == {"all"}
            and isinstance(rule["all"], list)
        ):
            pending.extend(rule["all"])
        else:
            yield rule


# AGENT developer SHALL IMPLEMENT FUNCTION permitted_operand_path.
def _permitted_path(schema, path):
    """Existential path analysis for the source's declared JSON shape.

    True denotes unconstrained runtime JSON. Finite enum/const candidates must
    satisfy the complete schema before they can witness a path. Object fields
    remain optional unless required; admission asks whether they CAN exist,
    rather than whether every execution supplies them. No initial state is used.
    """
    if schema is False:
        return False
    if schema is True:
        return True
    if "const" in schema or "enum" in schema:
        candidates = [schema["const"]] if "const" in schema else schema["enum"]
        validator = Draft202012Validator(schema)
        return any(
            validator.is_valid(candidate)
            and resolve_operand({"source": "value", "path": path}, {"value": candidate})
            is not MISSING
            for candidate in candidates
        )
    types = schema.get(
        "type", ["null", "boolean", "number", "string", "object", "array"]
    )
    types = [types] if isinstance(types, str) else types
    for kind in types:
        if path and kind != ("object" if isinstance(path[0], str) else "array"):
            continue
        if kind == "object":
            properties = schema.get("properties", {})
            required = set(schema.get("required", []))
            if path:
                required.add(path[0])
            if len(required) > schema.get("maxProperties", float("inf")):
                continue
            if all(
                _permitted_path(
                    properties.get(key, schema.get("additionalProperties", True)),
                    path[1:] if path and key == path[0] else [],
                )
                for key in required
            ):
                return True
        elif kind == "array":
            length = max(schema.get("minItems", 0), path[0] + 1 if path else 0)
            if length > schema.get("maxItems", float("inf")):
                continue
            items = schema.get("items", True)
            if (not length or _permitted_path(items, [])) and (
                not path or _permitted_path(items, path[1:])
            ):
                return True
        elif not path:
            return True
    return False


def _state_schema(state_rules):
    if state_rules is None:
        return {"type": "object"}
    return {
        "type": "object",
        "properties": {key: rule["schema"] for key, rule in state_rules.items()},
        "required": list(state_rules),
        "additionalProperties": False,
    }


# AGENT developer SHALL IMPLEMENT FUNCTION static_operand_path.
def _static_operand_path(value, location, action, state_rules, require_definitions):
    source, path = value["source"], value["path"]
    schema = True
    if source in {"pre_state", "post_state"}:
        schema = _state_schema(state_rules)
    elif source == "input":
        bindings = {b["properties"]["name"]: b for b in action.bindings}
        schema = {
            "type": "object",
            "properties": dict.fromkeys(bindings, True),
            "additionalProperties": False,
        }
        # Whole input needs every binding selection; a named operand needs its
        # selection followed by the operand tail. All use the same analysis.
        selected = list(bindings.values()) if not path else [bindings.get(path[0])]
        for binding in selected:
            if binding is None:
                continue  # The input object shape rejects this path below.
            props = binding["properties"]
            selected_path = props["path"] + (path[1:] if path else [])
            if props["source"] == "state":
                binding_schema = _state_schema(state_rules)
            elif props["source"] == "data" and require_definitions:
                try:
                    captured = resolve_captured(
                        {"definition": binding["from_id"], "path": []},
                        action.definitions,
                    )
                except (KeyError, ValueError, UnicodeError, TypeError) as exc:
                    refuse_gate(
                        location,
                        "resolvable captured DATA input path",
                        type(exc).__name__,
                    )
                binding_schema = {"const": captured}
            else:
                binding_schema = True  # Run input has no captured value contract.
            if not _permitted_path(binding_schema, selected_path):
                refuse_gate(location, "resolvable bound input path", value)
    elif source == "runner_evidence":
        schema = {
            "type": "object",
            "properties": {
                "return_counts": {
                    "type": "object",
                    "additionalProperties": {"type": "integer"},
                },
                "loop_id": {"type": ["string", "null"]},
                "completed_rounds": {"type": "integer"},
                "independent_checks": True,
            },
            "additionalProperties": False,
        }
    # Result and person input have no captured schema contract in PR2. A gate's
    # schema_valid predicate tests a value; it does not constrain its source.
    if not _permitted_path(schema, path):
        refuse_gate(location, "resolvable permitted operand path", value)


def _operand(value, location, action, state_keys, state_rules, require_definitions):
    if (
        not isinstance(value, dict)
        or set(value) != {"source", "path"}
        or not isinstance(value["source"], str)
        or value["source"] not in SOURCES
        or not isinstance(value["path"], list)
        or any(
            not (isinstance(p, str) and bool(p) or type(p) is int and p >= 0)
            for p in value["path"]
        )
    ):
        refuse_gate(location, "typed declared source/path", value)
    source, path = value["source"], value["path"]
    if source == "person_input" and action.kind != "person":
        refuse_gate(location, "person action", source)
    names = {b["properties"]["name"] for b in action.bindings}
    if source == "input" and path and path[0] not in names:
        refuse_gate(location, "declared BINDS name", value)
    if (
        source in {"pre_state", "post_state"}
        and state_keys is not None
        and path
        and path[0] not in state_keys
    ):
        refuse_gate(location, "declared state field", value)
    if (
        source == "runner_evidence"
        and path
        and path[0]
        not in {"return_counts", "loop_id", "completed_rounds", "independent_checks"}
    ):
        refuse_gate(location, "fixed runner evidence field", value)

    _static_operand_path(value, location, action, state_rules, require_definitions)


# AGENT developer SHALL IMPLEMENT FUNCTION disjoint.
def disjoint(left, right, definitions):
    def domains(predicate):
        result = {}
        for rule in _rules(predicate):
            operator, arg = next(iter(rule.items()))
            if operator not in {"equals", "in"}:
                continue
            field = arg["field"]
            key = (field["source"], tuple(field["path"]))
            values = (
                [resolve_captured(arg["constant"], definitions)]
                if operator == "equals"
                else resolve_captured(arg["set"], definitions)
            )
            if key in result:
                values = [
                    v for v in values if any(json_equal(v, old) for old in result[key])
                ]
            result[key] = values
        return result

    a, b = domains(left), domains(right)
    return any(
        not any(json_equal(x, y) for x in a[k] for y in b[k])
        for k in a.keys() & b.keys()
    )


def _schema(schema, location):
    try:
        pending = [schema]
        while pending:
            current = pending.pop()
            if isinstance(current, dict):
                for key, value in current.items():
                    if key in {"$ref", "$dynamicRef"} and (
                        not isinstance(value, str) or not value.startswith("#")
                    ):
                        refuse_gate(location, "local fragment reference only", value)
                # Descend through schema positions only: a property named
                # "$ref" or a const containing that key is ordinary JSON data.
                maps = {
                    "$defs",
                    "definitions",
                    "properties",
                    "patternProperties",
                    "dependentSchemas",
                }
                arrays = {"allOf", "anyOf", "oneOf", "prefixItems"}
                singles = {
                    "items",
                    "contains",
                    "additionalProperties",
                    "unevaluatedProperties",
                    "unevaluatedItems",
                    "propertyNames",
                    "not",
                    "if",
                    "then",
                    "else",
                }
                for key, value in current.items():
                    if key in maps and isinstance(value, dict):
                        pending.extend(value.values())
                    elif key in arrays and isinstance(value, list):
                        pending.extend(value)
                    elif key in singles:
                        pending.append(value)
        Draft202012Validator.check_schema(schema)
    except AdmissionError:
        raise
    except (SchemaError, ValueError, UnicodeError, TypeError, RecursionError) as exc:
        refuse_gate(location, "captured local Draft 2020-12 schema", type(exc).__name__)


# AGENT developer SHALL IMPLEMENT FUNCTION validate_gate.
def validate_gate(
    action, state_keys=None, routes=None, *, require_definitions=True, state_rules=None
):
    cases = action.gate["cases"]
    location = "nodes/" + action.gate_id + "/route_gate"
    for key in ("id", "outcome", "edge"):
        if len({c[key] for c in cases}) != len(cases):
            refuse_gate(location, "unique " + key, cases)
    if routes is not None and (
        {c["edge"] for c in cases} != {e["id"] for e in routes}
        or any(
            not any(
                e["id"] == c["edge"]
                and e.get("properties", {}).get("on") == c["outcome"]
                for e in routes
            )
            for c in cases
        )
    ):
        refuse_gate(location, "exact authored edge/outcome coverage", cases)
    for index, case in enumerate(cases):
        predicate = case["predicate"]
        if "otherwise" in predicate:
            if (
                predicate != {"otherwise": True}
                or type(predicate["otherwise"]) is not bool
                or index != len(cases) - 1
            ):
                refuse_gate(location, "single final otherwise true", predicate)
            continue
        pending = [predicate]
        while pending:
            rule = pending.pop()
            if not isinstance(rule, dict) or len(rule) != 1:
                refuse_gate(location, "one fixed predicate", rule)
            operator, arg = next(iter(rule.items()))
            if operator == "all":
                if not isinstance(arg, list) or not arg:
                    refuse_gate(location, "nonempty conjunction", arg)
                pending.extend(arg)
                continue
            fields = {
                "equals": {"field", "constant"},
                "in": {"field", "set"},
                "field_equals": {"left", "right"},
                "schema_valid": {"field", "schema"},
            }
            if operator == "present":
                _operand(
                    arg, location, action, state_keys, state_rules, require_definitions
                )
                continue
            if (
                operator not in fields
                or not isinstance(arg, dict)
                or set(arg) != fields[operator]
            ):
                refuse_gate(location, "closed fixed predicate form", rule)
            for name in ("field", "left", "right"):
                if name in arg:
                    _operand(
                        arg[name],
                        location,
                        action,
                        state_keys,
                        state_rules,
                        require_definitions,
                    )
            if operator in {"equals", "in", "schema_valid"}:
                key = {"equals": "constant", "in": "set", "schema_valid": "schema"}[
                    operator
                ]
                captured = arg[key]
                if not isinstance(captured, dict) or set(captured) not in (
                    {"value"},
                    {"definition", "path"},
                ):
                    refuse_gate(location, "closed captured value/reference", captured)
                if "definition" in captured:
                    if (
                        not isinstance(captured["definition"], str)
                        or not captured["definition"]
                        or not isinstance(captured["path"], list)
                        or any(
                            not (
                                isinstance(p, str)
                                and bool(p)
                                or type(p) is int
                                and p >= 0
                            )
                            for p in captured["path"]
                        )
                    ):
                        refuse_gate(location, "captured definition/path", captured)
                    if not require_definitions:
                        continue
                try:
                    value = resolve_captured(captured, action.definitions)
                    dumps(value)
                except (
                    KeyError,
                    ValueError,
                    UnicodeError,
                    TypeError,
                    OverflowError,
                ) as exc:
                    refuse_gate(
                        location, "resolvable captured JSON value", type(exc).__name__
                    )
                if operator == "in" and not isinstance(value, list):
                    refuse_gate(location, "finite JSON set", value)
                if operator == "schema_valid":
                    _schema(value, location)
    # Check after all predicates and references have been validated/resolved.
    # Byte-free compilation cannot prove referenced partitions; capture rechecks.
    if require_definitions and "otherwise" in cases[-1]["predicate"]:
        index = len(cases) - 1
        prefix = cases[:index]
        if any(
            not disjoint(a["predicate"], b["predicate"], action.definitions)
            for i, a in enumerate(prefix)
            for b in prefix[i + 1 :]
        ):
            refuse_gate(location, "provably disjoint otherwise prefix", prefix)


# AGENT developer SHALL IMPLEMENT FUNCTION validate_count_partition.
def validate_count_partition(
    action, returning, routes, bound, *, require_definitions=True
):
    """Prove the retained 0..bound partition without enumerating a large bound.

    The fixed grammar has no less-than operator. Finite equals/in and captured
    integer schemas express the partition. Other conditions must be identical
    on return and limit, so a denial/acceptance cannot hide a missing limit exit.
    Counts cannot exceed bound: available_routes withdraws the return at bound.
    """
    from .model_admission import refuse_model

    location = action.id + "/bound"
    if not require_definitions and any(
        "definition" in value
        for case in action.gate["cases"]
        for rule in _rules(case["predicate"])
        for value in rule.values()
        if isinstance(value, dict)
        for value in value.values()
        if isinstance(value, dict)
    ):
        # Serialization admission has no captured bytes; the installed/captured
        # pass below is mandatory and proves the referenced count partition.
        return
    count = {"source": "runner_evidence", "path": ["return_counts", action.id]}

    def partition(predicate):
        low, high = 0, bound
        values = None
        context = []
        found = False
        for rule in _rules(predicate):
            operator, body = next(iter(rule.items()))
            if (
                operator not in {"equals", "in", "schema_valid"}
                or body["field"] != count
            ):
                context.append(dumps(rule))
                continue
            found = True
            captured = body[
                {"equals": "constant", "in": "set", "schema_valid": "schema"}[operator]
            ]
            try:
                value = resolve_captured(captured, action.definitions)
            except (KeyError, ValueError, UnicodeError, TypeError):
                refuse_model(
                    "action_cycle_invalid", location, "unresolved count partition"
                )
            if operator in {"equals", "in"}:
                candidates = [value] if operator == "equals" else value
                if any(type(v) is not int or v < 0 for v in candidates):
                    refuse_model("action_cycle_invalid", location, "noninteger count")
                finite = set(candidates)
                values = finite if values is None else values & finite
            else:
                if (
                    not isinstance(value, dict)
                    or value.get("type") != "integer"
                    or set(value) - {"type", "minimum", "maximum", "const", "enum"}
                ):
                    refuse_model(
                        "action_cycle_invalid", location, "unproved count schema"
                    )
                for key in ("minimum", "maximum"):
                    if key in value and type(value[key]) is not int:
                        refuse_model(
                            "action_cycle_invalid", location, "noninteger count bound"
                        )
                low = max(low, value.get("minimum", 0))
                high = min(high, value.get("maximum", bound))
                for constraint in ("const", "enum"):
                    if constraint not in value:
                        continue
                    candidates = (
                        [value[constraint]]
                        if constraint == "const"
                        else value[constraint]
                    )
                    # Intersect with the integer type too. JSON Schema accepts
                    # integral JSON numbers, but never booleans as integers.
                    finite = {
                        int(v)
                        for v in candidates
                        if type(v) in {int, float} and v == int(v)
                    }
                    values = finite if values is None else values & finite
        if not found:
            return [], tuple(sorted(context))
        intervals = (
            [(low, high)]
            if values is None
            else [(v, v) for v in sorted(values) if low <= v <= high]
        )
        return [(a, b) for a, b in intervals if a <= b], tuple(sorted(context))

    cases = action.gate["cases"]
    return_case = next(c for c in cases if c["edge"] == returning["id"])
    intervals, context = partition(return_case["predicate"])
    # Exactly the before-limit domain for this return, never the spent count.
    cursor = 0
    for low, high in intervals:
        if low > cursor or high >= bound:
            refuse_model("action_cycle_invalid", location, "return count gap/overlap")
        cursor = max(cursor, high + 1)
    if cursor != bound:
        refuse_model(
            "action_cycle_invalid", location, "return not available before bound"
        )
    limits = []
    for case in cases:
        edge = next(e for e in routes if e["id"] == case["edge"])
        if edge["relation"] == "RETURNS_TO" or edge["to_id"] == returning["to_id"]:
            continue
        if case["predicate"] == {"otherwise": True} and not context and len(cases) == 2:
            # With a pure, complete before-bound partition, otherwise is exactly
            # the retained count's spent domain (also covering impossible >bound).
            limits.append(edge)
            continue
        domain, other_context = partition(case["predicate"])
        if domain == [(bound, bound)] and other_context == context:
            limits.append(edge)
    if len(limits) != 1:
        refuse_model(
            "action_cycle_invalid", location, "one distinct count-selected limit exit"
        )
