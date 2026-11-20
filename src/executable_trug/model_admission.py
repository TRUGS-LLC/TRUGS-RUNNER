# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Conservative model safety proof from Actions §4 (no external code carry).

PR2 BINDS has data, run_input and state; PR12 adds closed discussion-only
verified recorded-value transport. No general result-flow or write-set
annotation is invented here: any model may patch any declared state field.
Unproved paths refuse. Native boundaries are rejected before path enumeration,
so an opaque child or harness cannot disappear from the proof.
"""

from .admission import AdmissionError, AdmissionViolation, continuations_of
from .gate_admission import _rules

CITATIONS = (
    "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §4, §12",
    "SPEC/SPEC-260831-control-surface.md §8",
)
CONTROL_KEYS = frozenset(
    {
        "route",
        "route_id",
        "routeid",
        "edge_id",
        "edgeid",
        "transition",
        "next_node",
        "nextnode",
        "routes",
        "route_outcome",
        "destination",
        "destination_id",
        "outcome",
        "next_step",
        "nextstep",
        "destinationid",
        "routeoutcome",
        "controlcommand",
        "selectededge",
        "toid",
        "next-step",
        "next",
        "command",
        "control",
        "control_command",
        "selected_edge",
        "edge",
        "to_id",
    }
)


# AGENT developer SHALL IMPLEMENT FUNCTION refuse_model.
def refuse_model(check, location, observed):
    raise AdmissionError(
        f"{check} at {location}",
        evidence=AdmissionViolation(
            f"{check} at {location}",
            check=check,
            relative_path=location,
            expected="Actions §4 model safety proof",
            observed=observed,
            citations=CITATIONS
            + (
                ("Only tool, program, model and person actions are supported",)
                if check == "unsupported_feature"
                else ()
            ),
        ),
    )


# AGENT developer SHALL IMPLEMENT FUNCTION scan_model_output.
def scan_model_output(value):
    """Reject structured control at every depth; ordinary free prose is content.

    Callers pass the model's task result, not the runner's transport envelope.
    The traversal is iterative for the same deep JSON contract as the engine.
    """
    pending = [(value, "result")]
    while pending:
        current, path = pending.pop()
        if isinstance(current, dict):
            for key, item in current.items():
                normalized_key = key.lower().replace("-", "_")
                if normalized_key in CONTROL_KEYS:
                    refuse_model("model_route_disobedience", path + "/" + key, item)
                if (
                    normalized_key in {"type", "kind", "operation", "action"}
                    and isinstance(item, str)
                    and item.lower().replace("-", "_") in CONTROL_KEYS
                ):
                    refuse_model("model_route_disobedience", path + "/" + key, item)
                pending.append((item, path + "/" + key))
        elif isinstance(current, list):
            pending.extend((item, path + f"/{i}") for i, item in enumerate(current))


def _fields(rule):
    operator, body = next(iter(rule.items()))
    if operator in {"otherwise", "all"}:
        return []
    if operator == "present":
        return [body]
    if operator == "field_equals":
        return [body["left"], body["right"]]
    return [body["field"]]


def _state_selection(path, keys):
    return set(keys) if not path else {path[0]} & set(keys)


def _independent(field, action, dirty, keys):
    source, path = field["source"], field["path"]
    if source == "pre_state":
        return not (_state_selection(path, keys) & dirty)
    if source == "runner_evidence":
        # These sources are runner-owned. A capability cannot supply a check
        # by naming a field in its own result or post-state.
        return bool(path) and path[0] in {
            "return_counts",
            "completed_rounds",
            "loop_id",
            "independent_checks",
        }
    if source != "input":
        return False
    bindings = {b["properties"]["name"]: b["properties"] for b in action.bindings}
    selected = list(bindings.values()) if not path else [bindings.get(path[0])]
    return bool(selected) and all(
        b is not None
        and (
            b["source"] in {"data", "run_input"}
            or not (_state_selection(b["path"], keys) & dirty)
        )
        for b in selected
    )


def _checks(predicate, action, dirty, keys):
    """Return checked operands; only independent field_equals proves a fact."""
    checked = []
    for rule in _rules(predicate):
        if "field_equals" in rule:
            left, right = _fields(rule)
            for value, expected in ((left, right), (right, left)):
                if _independent(expected, action, dirty, keys):
                    checked.append(value)
    return checked


def _covers(checked, source, path):
    return any(
        f["source"] == source and path[: len(f["path"])] == f["path"] for f in checked
    )


def _unverified(node):
    # The stage has no completion declaration. Only the explicit authored name
    # unverified is the §4 escape; generic terminals are never assumed failures.
    return node["properties"].get("kind") == "terminal" and node["id"] == "unverified"


def _reaches(start, target, routes, *, required=None):
    pending = [(start, start == required)]
    seen = set()
    while pending:
        node, met = pending.pop()
        if (node, met) in seen:
            continue
        seen.add((node, met))
        if node == target and (required is None or met):
            return True
        pending.extend(
            (e["to_id"], met or e["to_id"] == required) for e in routes.get(node, ())
        )
    return False


# AGENT developer SHALL IMPLEMENT FUNCTION validate_action_cycles.
def validate_action_cycles(nodes, actions, routes, *, require_definitions=True):
    sensitive = {n for n, a in actions.items() if a.kind in {"model", "person"}}
    from .discussion import validate_discussion

    guarded = validate_discussion(nodes, actions, routes)
    for source, edges in routes.items():
        for edge in edges:
            if edge["relation"] != "RETURNS_TO" or edge["id"] in guarded:
                continue
            if not any(
                _reaches(edge["to_id"], source, routes, required=n) for n in sensitive
            ):
                continue
            bound = nodes[source]["properties"].get("bound")
            if type(bound) is not int or bound < 1:
                refuse_model("action_cycle_unbounded", source, bound)
            from .gate_admission import validate_count_partition

            validate_count_partition(
                actions[source],
                edge,
                edges,
                bound,
                require_definitions=require_definitions,
            )
            guarded.add(edge["id"])
    unguarded = {
        n: [e for e in es if e["id"] not in guarded] for n, es in routes.items()
    }
    for node in sensitive:
        if any(_reaches(e["to_id"], node, unguarded) for e in unguarded.get(node, ())):
            refuse_model(
                "action_cycle_unbounded", node, "cycle bypasses bounded return"
            )


# AGENT developer SHALL IMPLEMENT FUNCTION validate_model_admission.
def validate_model_admission(graph, actions, *, require_definitions=True):
    nodes = {n["id"]: n for n in graph["nodes"]}
    # Explicitly exclude child entry/exit, fan-out joins and calls inside an
    # agent program. Their opaque interiors cannot serve as a checked path.
    for node in nodes.values():
        properties = node.get("properties", {})
        if properties.get("action_kind") in {"child", "fan_out", "agent_program"}:
            refuse_model("unsupported_feature", node["id"], properties["action_kind"])
    routes = {n: list(continuations_of(n, graph["edges"])) for n in actions}
    validate_action_cycles(
        nodes, actions, routes, require_definitions=require_definitions
    )
    root = next(
        n
        for n in nodes.values()
        if n.get("parent_id") is None and "entry" in n.get("properties", {})
    )
    keys = set(root["properties"]["state"])
    for origin, model in actions.items():
        if model.kind != "model":
            continue
        # Follow each case separately. A check in one branch cannot bless a
        # sibling or the next traversal of this model on a returning edge.
        # review_required records an outstanding model value, including when
        # the rail has no state fields. A person does not erase that lineage.
        # A result is retained separately from state. State coverage, even of
        # every field (or empty state), cannot prove receipt of that result.
        pending = [(origin, frozenset(), False, False, False)]
        seen = set()
        while pending:
            current, dirty, reviewed, review_required, unchecked_result = pending.pop()
            identity = (current, dirty, reviewed, review_required, unchecked_result)
            if identity in seen:
                continue
            seen.add(identity)
            action = actions[current]
            if action.kind == "model":
                # Only the validated discussion joint proves recorded person
                # transport; ordinary model paths retain the PR10 refusal.
                from .discussion import role

                if (
                    review_required
                    and reviewed
                    and role(action) in {"model", "summary"}
                ):
                    # Closed discussion selectors deliver only the exact person
                    # input and whole content that its verified binding reviewed.
                    dirty = frozenset()
                    review_required = False
                    unchecked_result = False
                if review_required:
                    refuse_model(
                        "model_provenance_invalid",
                        current,
                        "unproved reviewed-value transport",
                    )
                reviewed = False
            elif action.kind != "person":
                # No write-set declaration proves that an intervening action
                # preserves exactly the content a person saw.
                reviewed = False
            if action.kind == "person":
                selected = set()
                for binding in action.bindings:
                    b = binding["properties"]
                    # A nested selection cannot review the rest of a field.
                    if b["source"] == "state" and len(b["path"]) <= 1:
                        selected |= _state_selection(b["path"], keys)
                if not set(dirty) <= selected:
                    refuse_model(
                        "model_provenance_invalid",
                        current,
                        "person does not receive content",
                    )
                # The discussion's declared recorded binding is verified by
                # reader replay and supplies the entire result to the person.
                # Names, static instructions and state are insufficient.
                from .discussion import whole_transport

                expected_origin = (
                    action.discussion["model"]
                    if action.discussion and current == action.discussion["person"]
                    else action.discussion["summary"]
                    if action.discussion
                    else None
                )
                if unchecked_result and not whole_transport(action, expected_origin):
                    refuse_model(
                        "model_provenance_invalid",
                        current,
                        "person has no verified whole-result transport",
                    )
                reviewed = True
            for case in action.gate["cases"]:
                target = nodes[
                    next(e["to_id"] for e in routes[current] if e["id"] == case["edge"])
                ]
                checked = _checks(case["predicate"], action, set(dirty), keys)
                next_dirty = set(dirty)
                if review_required:
                    # Any action may patch any declared state field. In the
                    # absence of write sets, do not lose a raw value by copying
                    # it through a program, person, or a different state field.
                    next_dirty |= keys
                next_review_required = review_required
                next_unchecked_result = unchecked_result
                result_checked = True
                if action.kind == "model":
                    result_checked = _covers(checked, "result", [])
                    next_unchecked_result = not result_checked
                    next_dirty |= keys
                    # Every model-controlled field used to route must itself be
                    # independently checked, even alongside a whole-result check.
                    for rule in _rules(case["predicate"]):
                        for field in _fields(rule):
                            if (
                                not _unverified(target)
                                and field["source"] in {"result", "post_state"}
                                and not ("field_equals" in rule and field in checked)
                            ):
                                refuse_model("model_route_invalid", current, field)
                next_dirty -= {
                    k for k in next_dirty if _covers(checked, "post_state", [k])
                }
                safe = result_checked and not next_dirty
                if action.kind == "model" and not safe:
                    next_review_required = True
                if _unverified(target):
                    continue
                if (
                    action.kind == "model"
                    and not safe
                    and (
                        len(routes[current]) != 1
                        or actions.get(target["id"], None) is None
                        or actions[target["id"]].kind != "person"
                    )
                ):
                    refuse_model("model_adjacency_invalid", current, case["id"])
                if target["properties"].get("kind") == "terminal":
                    if (not safe or next_review_required) and not reviewed:
                        refuse_model(
                            "model_adjacency_invalid", current, "unchecked success"
                        )
                else:
                    pending.append(
                        (
                            target["id"],
                            frozenset(next_dirty),
                            reviewed,
                            next_review_required,
                            next_unchecked_result,
                        )
                    )
