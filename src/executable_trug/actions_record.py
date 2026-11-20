# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Known v2 evidence, checked without invoking actions (Actions §§3,12; R §§3,5,10).

Predicate version 1 names the fixed captured grammar introduced by PR2/PR3.
Metadata checks also run on erased/chain-only inspection. Operand checks run
only after the whole content closure verifies, using fresh snapshot admission.
Other namespaces remain uninterpreted. No source code carried from another repo.
"""

from .gateway_protocol import REASONS
from .record_schema import (
    RecordError,
    address,
    identifier,
    require,
    validate_reference,
)
from .reference_positions import ACTION_REFS

NAMESPACE = "org.trugs.actions-gates-v2"
MODEL_CALL_REASONS = REASONS | {"state_result_invalid"}
PREDICATE_VERSION = 1
FIELDS = frozenset(
    [
        "gate_id",
        "rail_id",
        "snapshot_id",
        "predicate_version",
        "input_ref",
        "pre_state_ref",
        "post_state_ref",
        "output_ref",
        "available_routes",
        "matched_case",
        "route_outcome",
        "selected_edge",
        "model_calls_ref",
        "environment_ref",
        "runner_evidence_ref",
    ]
)
REFS = tuple(sorted(field for field, _layout in ACTION_REFS))
SELECTION = ("matched_case", "route_outcome", "selected_edge")
SPEC = "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§3,12"


# AGENT developer SHALL IMPLEMENT FUNCTION check.
def check(condition, field):
    try:
        require(condition, "actions_v2." + field)
    except RecordError as exc:
        exc.evidence["citations"] = [SPEC, "SPEC/SPEC-261003-run-record.md §§3,5,10"]
        raise


# AGENT developer SHALL IMPLEMENT FUNCTION safe_repeat.
def safe_repeat(program, node):
    from .identity import parse_rail

    graph = parse_rail(program.source_path.read_bytes())
    return (
        next(n for n in graph["nodes"] if n["id"] == node.id)["properties"].get(
            "safe_to_repeat", False
        )
        is True
    )


# AGENT developer SHALL IMPLEMENT FUNCTION invocation_request.
def invocation_request(content):
    """Retry metadata wraps the unchanged closed wire request, never enters it."""
    if isinstance(content, dict) and "model_request" in content:
        fields = {"invocation_request", "model_request"}
        check(
            set(content) == fields
            or set(content) == fields | {"operator_choice", "retry_of_intent_digest"},
            "model.request_fields",
        )
        if "operator_choice" in content:
            check(content["operator_choice"] == "retry", "retry.choice")
        return content["invocation_request"]
    if isinstance(content, dict) and "person_submission" in content:
        from .person import validate_submission

        check(
            set(content) == {"invocation_request", "person_submission"}, "person.fields"
        )
        try:
            validate_submission(content["person_submission"])
        except RecordError as exc:
            raise RecordError(
                "invalid_record_schema",
                field="actions_v2.person.transport",
                citations=[SPEC],
            ) from exc
        return content["invocation_request"]
    if isinstance(content, dict) and "invocation_request" in content:
        check(
            set(content)
            == {"invocation_request", "operator_choice", "retry_of_intent_digest"},
            "retry.fields",
        )
        check(content["operator_choice"] in (None, "retry"), "retry.choice")
        return content["invocation_request"]
    return content


# AGENT developer SHALL IMPLEMENT FUNCTION validate_member.
def validate_member(entry):
    member = entry["extensions"].get(NAMESPACE)
    if member is None:
        return
    check(isinstance(member, dict) and set(member) == FIELDS, "fields")
    for field in ("rail_id", "snapshot_id"):
        check(address(member[field]), field)
    check(identifier(member["gate_id"]), "gate_id")
    check(
        type(member["predicate_version"]) is int
        and member["predicate_version"] == PREDICATE_VERSION,
        "predicate_version",
    )
    for field in REFS:
        if member[field] is not None:
            try:
                validate_reference(member[field])
            except RecordError as exc:
                exc.evidence["citations"] = [
                    SPEC,
                    "SPEC/SPEC-261003-run-record.md §§3,5,10",
                ]
                raise
    routes = member["available_routes"]
    check(
        routes is None
        or (
            isinstance(routes, list)
            and all(identifier(edge) for edge in routes)
            and len(routes) == len(set(routes))
        ),
        "available_routes",
    )
    for field in SELECTION:
        check(member[field] is None or identifier(member[field]), field)
    kind = entry["kind"]
    check(
        kind in {"step_intent", "observation", "transition", "refusal", "halt"}, "kind"
    )
    if kind in {"step_intent", "observation", "transition"}:
        check(
            all(member[field] is not None for field in ("input_ref", "pre_state_ref")),
            "input_pre_state",
        )
    if kind == "step_intent":
        check(
            all(
                member[field] is None
                for field in (
                    "output_ref",
                    "post_state_ref",
                    "runner_evidence_ref",
                    "available_routes",
                    *SELECTION,
                )
            ),
            "intent.nulls",
        )
    if kind in {"observation", "transition"}:
        check(
            all(
                member[field] is not None
                for field in ("output_ref", "post_state_ref", "runner_evidence_ref")
            ),
            "completion.refs",
        )
    if kind == "observation":
        check(entry["data"]["outcome"] == "accepted", "observation.outcome")
        check(
            all(member[field] is None for field in ("available_routes", *SELECTION)),
            "observation.nulls",
        )
        check(
            member["post_state_ref"] == entry["data"]["position"]["state_ref"],
            "observation.state",
        )
    if kind == "transition":
        check(
            routes is not None
            and all(member[field] is not None for field in SELECTION),
            "transition.selection",
        )
        check(member["selected_edge"] in routes, "transition.available_edge")
        check(entry["data"]["outcome"] == member["route_outcome"], "transition.outcome")
        check(entry["data"]["observation_digest"] is not None, "transition.observation")
    if kind in {"refusal", "halt"}:
        check(all(member[field] is None for field in SELECTION), "stop.selection")


# AGENT developer SHALL IMPLEMENT FUNCTION validate_context.
def validate_context(entry, history):
    """Checks independent of deleted operands; called before core replay."""
    start = next(iter(history.values()), entry)
    v2 = start["kind"] == "start" and start["data"]["step_protocol_version"] == 2
    member = entry["extensions"].get(NAMESPACE)
    kind, data = entry["kind"], entry["data"]
    mandatory = kind in {"step_intent", "observation", "transition"} or (
        kind in {"refusal", "halt"}
        and (
            data["reason_code"].startswith("gate_")
            or data["reason_code"] == "agent_call_limit_reached"
            or data["reason_code"].startswith("model_")
            or data["reason_code"].startswith("gateway_")
        )
    )
    check(not v2 or not mandatory or member is not None, "required_member")
    check(member is None or v2, "protocol")
    if member is None:
        return
    binding = start["data"]["program"]
    check(
        all(member[field] == binding[field] for field in ("rail_id", "snapshot_id")),
        "start_identity",
    )
    if kind == "observation":
        intent = history.get(data["intent_digest"])
        check(
            intent is not None and intent["kind"] == "step_intent", "observation.intent"
        )
        original = intent["extensions"][NAMESPACE]
        check(
            all(
                member[field] == original[field]
                for field in ("gate_id", "input_ref", "pre_state_ref")
            ),
            "observation.retained_operands",
        )
        for field in ("environment_ref", "model_calls_ref"):
            check(
                original[field] is None or member[field] == original[field],
                "observation." + field,
            )
    if kind == "transition":
        observation = history.get(data["observation_digest"])
        check(
            observation is not None and observation["kind"] == "observation",
            "transition.observation",
        )
        original = observation["extensions"][NAMESPACE]
        check(
            all(member[field] == original[field] for field in ("gate_id", *REFS)),
            "transition.retained_operands",
        )
        check(
            member["post_state_ref"] == data["position"]["state_ref"],
            "transition.state",
        )


# AGENT developer SHALL IMPLEMENT FUNCTION validate_payloads.
def validate_payloads(entries, values):
    """Translate semantic operand failures, leaving storage failures to the reader."""
    try:
        _validate_payloads(entries, values)
    except RecordError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise RecordError(
            "invalid_record_schema",
            field="actions_v2.operands",
            citations=[SPEC, "SPEC/SPEC-261003-run-record.md §§3,5,10"],
            verifier_evidence={
                "exception": type(exc).__name__,
                "detail": str(exc),
                "evidence": getattr(exc, "evidence", getattr(exc, "detail", {})),
            },
        ) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION _validate_payloads.
def _validate_payloads(entries, values):
    """Verify captured identities and all recovered gate operands, without effects."""
    if (
        entries[0]["kind"] != "start"
        or entries[0]["data"]["step_protocol_version"] != 2
    ):
        return
    from .bindings import BindingError, select_inputs
    from .gates import GateError, evaluate_gate, json_equal
    from .person import retained_person_value
    from .program import available_routes
    from .record import resolved_position
    from .snapshot import SnapshotError, readmit_snapshot
    from .step_protocol import candidate_state, validate_request, validate_response

    def value(ref):
        return retained_person_value(values, ref)

    start = entries[0]
    binding = start["data"]["program"]
    try:
        published = readmit_snapshot(
            binding["snapshot_store"], binding["snapshot_id"], actions_v2=True
        )
        program = published.programs.get(binding["rail_path"])
        check(program is not None, "rail_path")
        check(
            all(
                getattr(program, field) == binding[field]
                for field in ("rail_id", "rail_l1", "rail_bytes_sha256")
            )
            and program.step_protocol_version == 2,
            "captured_binding",
        )
    except SnapshotError as exc:
        raise RecordError(
            "invalid_record_schema",
            field="actions_v2.snapshot",
            citations=[SPEC],
            snapshot_evidence=exc.__dict__,
        ) from exc
    check(
        json_equal(
            value(start["data"]["position"]["state_ref"]), dict(program.initial_state)
        ),
        "start.state",
    )
    from .discussion import context_position, observed_evidence, recorded_values

    history = {}
    tokens = set()
    prior = start["data"]["position"]
    for entry in entries:
        kind, data = entry["kind"], entry["data"]
        member = entry["extensions"].get(NAMESPACE)
        # Response faults also apply to programs. Resolve their action kind only
        # during complete payload verification, where the snapshot is available.
        if kind in {"refusal", "halt"} and data["reason_code"] in MODEL_CALL_REASONS:
            stopped_node = program.nodes.get(data["node"])
            if (
                stopped_node is not None
                and stopped_node.action is not None
                and stopped_node.action.kind == "model"
            ):
                check(member is not None, "model.stop_member_required")
        if member is not None:
            identity = data.get("from", data.get("node"))
            node = program.nodes.get(identity)
            check(node is not None and node.action is not None, "node")
            action = node.action
            recorded = (
                recorded_values(action, list(history.values()), value)
                if history
                else None
            )
            route_position = context_position(prior, recorded)
            check(member["gate_id"] == action.gate_id, "gate_id")
            # Only model/agent-program actions have ordered model-call evidence.
            # Environment reports and the remaining operands apply to every kind;
            # their applicability depends on stage, checked by validate_member.
            check(
                action.kind in {"model", "agent_program"}
                or member["model_calls_ref"] is None,
                "model_calls.applicability",
            )
            if member["available_routes"] is not None:
                check(
                    set(member["available_routes"])
                    <= {case["edge"] for case in action.gate["cases"]},
                    "authored_routes",
                )
            if kind in {"step_intent", "observation"}:
                check(data["capability"] == action.endpoint, "capability")
            if kind == "step_intent":
                check(
                    data["capability_bytes_sha256"]
                    == program.capabilities[action.endpoint].digest,
                    "endpoint.bytes",
                )
                content = value(data["request_ref"])
                if action.kind == "person":
                    check(
                        isinstance(content, dict)
                        and set(content) == {"invocation_request", "person_submission"},
                        "person.fields",
                    )
                request = invocation_request(content)
                token = (
                    request.get("invocation_token")
                    if isinstance(request, dict)
                    else None
                )
                try:
                    validate_request(request, token)
                except RecordError as exc:
                    raise RecordError(
                        "invalid_record_schema",
                        field="actions_v2.request",
                        citations=[SPEC],
                        transport_evidence=exc.evidence,
                    ) from exc
                if prior["pending_intent"] is not None:
                    original = history[prior["pending_intent"]]
                    check(action.kind in {"tool", "program", "model"}, "retry.kind")
                    check(
                        sum(e["kind"] == "step_intent" for e in history.values())
                        < program.max_steps,
                        "retry.budget",
                    )
                    check(
                        isinstance(content, dict) and "invocation_request" in content,
                        "retry.required",
                    )
                    check(
                        content["retry_of_intent_digest"] == original["digest"],
                        "retry.link",
                    )
                    check(
                        safe_repeat(program, node)
                        or content["operator_choice"] == "retry",
                        "retry.authority",
                    )
                    check(
                        prior["pending_observation"] is None
                        and prior["halt_reason"]
                        in (None, "invocation_unresolved", "step_response_incomplete"),
                        "retry.condition",
                    )
                    previous_request = invocation_request(
                        value(original["data"]["request_ref"])
                    )
                    if action.kind == "model":
                        check(
                            json_equal(
                                content["model_request"],
                                value(original["data"]["request_ref"])["model_request"],
                            ),
                            "retry.model_request",
                        )
                    check(
                        json_equal(
                            {
                                k: v
                                for k, v in request.items()
                                if k != "invocation_token"
                            },
                            {
                                k: v
                                for k, v in previous_request.items()
                                if k != "invocation_token"
                            },
                        ),
                        "retry.request",
                    )
                    check(
                        json_equal(member, original["extensions"][NAMESPACE]),
                        "retry.operands",
                    )
                else:
                    check(
                        content is request
                        or (action.kind == "person" and "person_submission" in content)
                        or (
                            action.kind == "model"
                            and set(content) == {"invocation_request", "model_request"}
                        ),
                        "retry.unexpected",
                    )
                check(token not in tokens, "invocation_token.reused")
                tokens.add(token)
                check(
                    request["action_id"] == node.id
                    and request["action_kind"] == action.kind,
                    "request.identity",
                )
                workspace = request["evidence_workspace_ref"]
                for name, expected in {
                    "run_id": start["run_id"],
                    "graph_sha256": binding["rail_bytes_sha256"],
                }.items():
                    if name in workspace:
                        check(workspace[name] == expected, "request.workspace_identity")
                check(
                    json_equal(
                        value(member["pre_state_ref"]), value(prior["state_ref"])
                    ),
                    "pre_state",
                )
                try:
                    expected_input = select_inputs(
                        action,
                        value(start["data"]["input_ref"]),
                        value(member["pre_state_ref"]),
                        recorded=recorded,
                    )
                except BindingError as exc:
                    raise RecordError(
                        "invalid_record_schema",
                        field="actions_v2.bound_input",
                        citations=[SPEC, "SPEC/SPEC-261003-run-record.md §§3,5,10"],
                        binding_evidence=exc.evidence,
                        input_ref=start["data"]["input_ref"],
                        pre_state_ref=member["pre_state_ref"],
                    ) from exc
                check(
                    json_equal(value(member["input_ref"]), expected_input),
                    "bound_input",
                )
                check(
                    json_equal(request["input"], expected_input)
                    and json_equal(
                        request["pre_state"],
                        selected_pre_state(action, value(member["pre_state_ref"])),
                    ),
                    "request.operands",
                )
                check(
                    json_equal(request["surface"], action.command_surface)
                    and request["environment"] == action.command_surface["environment"],
                    "request.surface",
                )
            if kind == "step_intent" and action.kind == "model":
                from .views import action_presentations

                expected = action_presentations(
                    program,
                    node,
                    prior,
                    value(start["data"]["input_ref"]),
                    value(member["pre_state_ref"]),
                    recorded=recorded,
                )["agent"]
                check(
                    "model_request" in content
                    and json_equal(content["model_request"], expected),
                    "model.agent_view",
                )
            if action.kind == "model" and (
                kind in {"observation", "transition"}
                or kind in {"refusal", "halt"}
                and (
                    data["reason_code"].startswith("model_")
                    or data["reason_code"] in MODEL_CALL_REASONS
                )
            ):
                check(
                    member["model_calls_ref"] is not None, "model.stop_calls_required"
                )
            if kind == "step_intent" and action.kind == "model":
                check(member["model_calls_ref"] is None, "model.intent_no_call")
            if action.kind == "model" and member["model_calls_ref"] is not None:
                from .model import validate_calls

                validate_calls(entry, history, member, action, value, check)
            if kind == "observation":
                intent = history[data["intent_digest"]]
                token = invocation_request(value(intent["data"]["request_ref"]))[
                    "invocation_token"
                ]
                response = value(data["response_ref"])
                try:
                    validate_response(response, token)
                    post = candidate_state(
                        program,
                        node,
                        value(member["pre_state_ref"]),
                        response,
                        published.tree,
                        token=token,
                    )
                except (RecordError, ValueError) as exc:
                    raise RecordError(
                        "invalid_record_schema",
                        field="actions_v2.response_state",
                        citations=[SPEC, "SPEC/SPEC-261003-run-record.md §§3,5,10"],
                        response_evidence=getattr(
                            exc, "evidence", getattr(exc, "detail", {})
                        ),
                        detail=str(exc),
                    ) from exc
                intent_content = value(intent["data"]["request_ref"])
                if action.kind == "person":
                    check(
                        json_equal(
                            response["result"],
                            intent_content["person_submission"]["value"],
                        )
                        and "state_patch" not in response,
                        "person.exact_result",
                    )
                check(
                    json_equal(response["result"], value(member["output_ref"])),
                    "output",
                )
                check(json_equal(post, value(member["post_state_ref"])), "post_state")
                evidence = value(member["runner_evidence_ref"])
                check(isinstance(evidence, dict), "runner_evidence")
                if action.discussion:
                    expected_evidence = observed_evidence(action, prior, recorded)
                    check(
                        json_equal(evidence, expected_evidence),
                        "discussion.counter_identity",
                    )
                if "return_counts" in evidence:
                    counts = dict(prior["returns"])
                    counts.setdefault(node.id, 0)
                    check(
                        json_equal(evidence["return_counts"], counts),
                        "runner_evidence.return_counts",
                    )
                check(
                    action.kind != "model" or member["model_calls_ref"] is not None,
                    "model_calls.required",
                )
            if kind in {"halt", "refusal"} and data["reason_code"].startswith("gate_"):
                observation = history.get(prior["pending_observation"])
                check(observation is not None, "gate_stop.observation")
                original = observation["extensions"][NAMESPACE]
                check(
                    all(
                        member[field] == original[field] for field in ("gate_id", *REFS)
                    ),
                    "gate_stop.retained_operands",
                )
            if kind == "transition":
                check(data["selected"] == (action.kind == "person"), "selected")
                cases = action.gate["cases"]
                edges = {case["edge"] for case in cases}
                outcomes = available_routes(node, route_position)
                available = {
                    case["edge"] for case in cases if case["outcome"] in outcomes
                }
                check(
                    set(member["available_routes"]) == available,
                    "available_routes.captured",
                )
                sources = {
                    "result": value(member["output_ref"]),
                    "person_input": value(member["output_ref"])
                    if action.kind == "person"
                    else None,
                    "input": value(member["input_ref"]),
                    "pre_state": value(member["pre_state_ref"]),
                    "post_state": value(member["post_state_ref"]),
                    "runner_evidence": value(member["runner_evidence_ref"]),
                }
                try:
                    selected = evaluate_gate(action, sources, available, edges)
                except GateError as exc:
                    raise RecordError(
                        "invalid_record_schema",
                        field="actions_v2.gate",
                        citations=[SPEC],
                        gate_evidence=exc.evidence,
                    ) from exc
                check(
                    all(
                        member[field] == getattr(selected, field) for field in SELECTION
                    ),
                    "selection.captured",
                )
                counts = dict(prior["returns"])
                if selected.route_outcome in node.returning:
                    counts[node.id] = counts.get(node.id, 0) + 1
                check(data["position"]["returns"] == counts, "transition.return_counts")
                check(data["to"] == node.routes[selected.route_outcome], "destination")
                check(
                    (data["position"]["phase"] == "terminal")
                    == program.nodes[data["to"]].is_terminal(),
                    "destination.phase",
                )
        history[entry["digest"]] = entry
        if "position" in data:
            prior = resolved_position(entry)


# AGENT developer SHALL IMPLEMENT FUNCTION selected_pre_state.
def selected_pre_state(action, state):
    """Project only explicitly bound state paths into the request (Actions §9).

    Preserve field/index paths; unselected array slots are null placeholders.
    Full original state remains private gate/merge evidence. An explicit root
    binding selects all fields; omission supplies the empty object.
    """
    from .json_codec import clone

    selected = {}
    for edge in action.bindings:
        binding = edge["properties"]
        if binding["source"] != "state":
            continue
        path = binding["path"]
        if not path:
            return clone(state)
        original, target = state, selected
        for index, part in enumerate(path):
            if isinstance(target, list):
                target.extend([None] * max(0, part + 1 - len(target)))
            if index == len(path) - 1:
                target[part] = clone(original[part])
            else:
                child = original[part]
                present = target.get(part) if isinstance(target, dict) else target[part]
                if present is None:
                    target[part] = [] if isinstance(child, list) else {}
                target = target[part]
                original = child
    return selected
