# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR4 v2 presentations and selected resources; no execution or confinement.

The cursor's later v2 protocol consumes this supply. Paths and control state
belong to driver/program presentations; a model receives the agent view only.
"""

from pathlib import Path

from .bindings import action_declaration, captured_text, select_inputs, supply_boundary
from .json_codec import clone, loads
from .program import available_routes


# AGENT developer SHALL IMPLEMENT FUNCTION inactive_fallbacks.
def inactive_fallbacks(program, action_id):
    """Read declaration metadata from this program's captured rail, without admission."""
    graph = loads(program.source_path.read_text(encoding="utf-8"))
    root = next(n["properties"] for n in graph["nodes"] if n["parent_id"] is None)
    action = next((n["properties"] for n in graph["nodes"] if n["id"] == action_id), {})
    return {
        "declared": clone(
            action.get("fallback_models", root.get("fallback_models", []))
        ),
        "status": "inactive",
    }


# AGENT developer SHALL IMPLEMENT FUNCTION retained_model_call_summary.
def retained_model_call_summary(view, program):
    """Project the call at this position, stopping at the preceding work boundary.

    A transition carries its sending action's evidence beside the receiving cursor.
    A new intent or a nonmodel transition ends that association. Read only call and
    execution metadata; raw tasks, answers and provider captures remain referenced.
    """
    from .actions_record import NAMESPACE
    from .person import retained_person_value

    if view.content_status != "available":
        return None
    for entry in reversed(view.entries):
        ref = entry["extensions"].get(NAMESPACE, {}).get("model_calls_ref")
        if ref is not None:
            break
        if entry["kind"] in {"start", "step_intent", "transition"}:
            return None
    else:
        return None
    evidence = retained_person_value(view.values, ref)
    diagnostics_ref = entry["data"].get(
        "detail_ref", entry["data"].get("diagnostics_ref")
    )
    if entry["kind"] == "transition":
        observation = next(
            e
            for e in reversed(view.entries)
            if e["digest"] == entry["data"]["observation_digest"]
        )
        diagnostics_ref = observation["data"]["diagnostics_ref"]
    calls = []
    for call in evidence["calls"]:
        execution = (
            retained_person_value(view.values, call["execution_ref"])
            if call.get("execution_ref") is not None
            else {}
        )
        usage = call["token_usage"]
        calls.append(
            {
                **{
                    field: clone(call.get(field))
                    for field in (
                        "action_id",
                        "intent_digest",
                        "provider_id",
                        "requested_model",
                        "attempted_model",
                        "reported_model",
                        "token_usage",
                        "status",
                        "provider_status",
                        "fallback_cause",
                        "request_ref",
                        "provider_request_ref",
                        "raw_response_ref",
                        "provider_capture_ref",
                        "transport",
                        "final_response_ref",
                        "execution_ref",
                    )
                },
                "attempt": call.get(
                    "attempt",
                    entry["data"]["position"]["invocations"].get(call["action_id"]),
                ),
                "reported_model_absent": call["reported_model"] is None,
                "provider_id_absent": call.get("provider_id") is None,
                "token_usage_absent": usage is None,
                "token_components_absent": [
                    name
                    for name in ("input", "output", "total")
                    if usage is None or name not in usage
                ],
                "provider_status_absent": call.get("provider_status") is None,
                "phase": execution.get("phase"),
                "invocation_may_have_begun": execution.get("invocation_may_have_begun"),
                "stop_reason": execution.get("reason_code"),
                "fallback_models": inactive_fallbacks(program, call["action_id"]),
            }
        )
    return {
        "entry_digest": entry["digest"],
        "provenance": evidence["provenance"],
        "gateway": clone(evidence["gateway"]),
        "model_calls_ref": clone(ref),
        "diagnostics_ref": clone(diagnostics_ref),
        "stop_reason": view.position["halt_reason"],
        "calls": calls,
    }


# AGENT developer SHALL IMPLEMENT FUNCTION surface_resources.
@supply_boundary(action_declaration)
def surface_resources(program, node, definition_root, artifact_root):
    """Resolve selected immutable definitions separately from writable outputs.

    This does not mount, create or isolate resources. Snapshot re-admission is
    the cursor's prerequisite, including a fresh check before later launches.
    """
    surface = node.action.command_surface
    definitions = {}
    for field in ("files", "skills", "instruction_files", "tools"):
        definitions[field] = {}
        for identity in surface[field]:
            if isinstance(identity, str):
                member = program.data.get(identity) or program.capabilities[identity]
                definitions[field][identity] = str(Path(definition_root) / member.path)
    harness = surface["harness"]
    definitions["harness"] = {}
    if harness is not None:
        member = program.data.get(harness) or program.capabilities[harness]
        definitions["harness"][harness] = str(Path(definition_root) / member.path)
    artifacts = {}
    root = Path(artifact_root).resolve()
    for item in surface["files"]:
        if isinstance(item, dict):
            path = (root / item["path"]).resolve()
            if not path.is_relative_to(root):
                raise ValueError("selected run-artifact escapes artifact root")
            artifacts[item["run_artifact"]] = str(path)
    return {"definitions": definitions, "run_artifacts": artifacts}


# AGENT developer SHALL IMPLEMENT FUNCTION action_presentations.
@supply_boundary(action_declaration)
def action_presentations(
    program, node, position, run_input, pre_state, *, driver=None, recorded=None
):
    """One input selection and route calculation for every v2 presentation.

    Driver details are explicitly retained on the driver side. Task instruction
    bytes and descriptor prompt/response_contract are captured definitions;
    neither the surface nor the descriptor envelope is forwarded to a model.
    """
    action = node.action
    selected = select_inputs(action, run_input, pre_state, recorded=recorded)
    from .discussion import context_position

    position = context_position(position, recorded)
    routes = sorted(available_routes(node, position))
    descriptor = (
        loads(captured_text(action, action.endpoint), reject_duplicates=True)
        if action.kind in {"model", "person"}
        else {}
    )
    instructions = {
        field: {
            identity: captured_text(action, identity)
            for identity in action.command_surface[field]
        }
        for field in ("skills", "instruction_files")
    }
    task = {
        "step": {"id": node.id, "operation": node.operation},
        "program": action.endpoint,
        "input": selected,
        "instructions": instructions,
        "prompt": clone(descriptor.get("prompt")),
        "response_contract": clone(descriptor.get("response_contract")),
    }
    controls = [
        {
            "control": {
                "environment": action.command_surface["environment"],
                "environment_requirement": action.command_surface[
                    "environment_requirement"
                ],
            },
            "actions": [node.id],
            "status": "not_enforced",
            "reason": "host supply does not enforce process confinement",
        }
    ]
    driver_view = clone({} if driver is None else driver) | {
        "step_protocol_version": program.step_protocol_version,
        "rail_id": program.rail_id,
        "cursor": node.id,
        "kind": node.kind,
        "operation": node.operation,
        "action_kind": action.kind,
        "gate_id": action.gate_id,
        "model": action.command_surface["model"],
        "fallback_models": inactive_fallbacks(program, node.id),
        "environment": action.command_surface["environment"],
        "environment_requirement": action.command_surface["environment_requirement"],
        "capability": {
            "id": action.endpoint,
            "path": program.capabilities[action.endpoint].path,
            "digest": program.capabilities[action.endpoint].digest,
        },
        "available_routes": {route: node.routes[route] for route in routes},
        "position": clone(position),
        "allowed_outcomes": routes,
        "word": clone(run_input),
        "programme_state": clone(pre_state),
        "unenforced_controls": controls,
        "pending_person": clone(task) if action.kind == "person" else None,
    }
    if action.discussion:
        driver_view["discussion"] = {
            "limit": action.discussion["limit"],
            "completed_rounds": position.get("discussion", {}).get(
                "completed_rounds", 0
            ),
            "loop_id": position.get("discussion", {}).get("loop_id"),
        }
    program_view = (
        clone(task)
        if action.kind == "model"
        else clone(task) | {"allowed_outcomes": routes}
    )
    person_view = (
        clone(task) | {"allowed_outcomes": routes} if action.kind == "person" else None
    )
    if person_view is not None:
        from .person import pause_contract

        person_view["input_contract"] = pause_contract(
            action, driver_view["available_routes"]
        )
        person_view["head"] = clone(driver_view.get("head"))
        driver_view["pending_person"] = clone(person_view)
    # Models produce content, never route choices (Actions §§4,8).
    return {
        "driver": driver_view,
        "program": program_view,
        "agent": clone(task) if action.kind != "person" else None,
        "person": person_view,
    }
